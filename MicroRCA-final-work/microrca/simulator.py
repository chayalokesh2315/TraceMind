"""Synthetic microservice incident generator (metrics, logs, traces).

Mechanistic model that mirrors the live testbed: a service's server-side latency is its own time plus the latency its
callees show to it (calls are sequential); a network delay on a service is added to what its callers see but not to its
own metrics; a call fails if the service or any callee fails; slow requests produce warn logs. Faults therefore
propagate to callers by the same rules as in the live system.
Results on simulated data validate the pipeline; the live incidents are the evidence for the research claims.
"""
import numpy as np

CHANNELS = {"metrics": ["cpu", "latency", "error_rate"],
            "logs": ["error_logs", "warn_logs"],
            "traces": ["inbound_latency", "inbound_errors"]}
FAULTS = ("cpu", "network", "error", "memory")
ALL_MODALITIES = ["metrics", "logs", "traces", "api"]


def make_topology(n, seed):
    """Layered call graph. A[i, j] = 1 means service i calls service j."""
    rng = np.random.default_rng(seed)
    layers = np.array_split(rng.permutation(n), max(3, n // 4))
    A = np.zeros((n, n))
    for l in range(len(layers) - 1):
        for u in layers[l]:
            for v in rng.choice(layers[l + 1], size=min(len(layers[l + 1]), rng.integers(1, 3)), replace=False):
                A[u, v] = 1
        for v in layers[l + 1]:
            if A[:, v].sum() == 0:
                A[rng.choice(layers[l]), v] = 1
    return A



def _callees_first(A):
    order, seen = [], set()

    def visit(i):
        if i in seen:
            return
        seen.add(i)
        for j in np.where(A[i] > 0)[0]:
            visit(j)
        order.append(i)
    for i in range(len(A)):
        visit(i)
    return order


def _apply_fault(fault, root, k, ramp, base_lat, base_cpu, base_warn, rng, own_lat, cpu, warn_extra, net, e_own, degraded):
    if fault == "cpu":
        own_lat[:, root] += ramp * k * rng.uniform(3, 8) * base_lat[root]
        cpu[:, root] += ramp * k * rng.uniform(3, 8) * base_cpu[root]
    elif fault == "network":
        net[:, root] += ramp * k * rng.uniform(3, 8) * base_lat.mean()
    elif fault == "error":
        e_own[:, root] = 1 - (1 - e_own[:, root]) * (1 - ramp * min(0.9, k * rng.uniform(0.4, 0.8)))
    else:  # memory
        warn_extra[:, root] += ramp * k * rng.uniform(4, 8) * (base_warn[root] + 1)
        own_lat[:, root] += ramp * k * rng.uniform(0.2, 0.6) * base_lat[root]
        cpu[:, root] += ramp * k * rng.uniform(0.5, 1.5) * base_cpu[root]
        degraded[:, root] = np.maximum(degraded[:, root], ramp * min(1.0, k))  # fallback (smaller) responses under memory pressure


def simulate_incident(A, rng, T=48, t0=24, noise_scale=1.0, n_distractors=3, fault=None, intensity=1.0, n_faults=1, adjacent=False):
    n = len(A)
    ramp = np.clip((np.arange(T) - t0 + 1) / 3.0, 0, 1)
    base_lat, base_cpu, base_warn = rng.uniform(2, 20, n), rng.uniform(5, 40, n), rng.uniform(0.2, 1.0, n)
    rate, sig = rng.uniform(3, 10, n), rng.uniform(0.05, 0.12, n) * noise_scale
    own_lat = base_lat * (1 + sig * rng.standard_normal((T, n)))
    cpu = base_cpu * (1 + sig * rng.standard_normal((T, n)))
    warn_extra, net, e_own, degraded = np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n))
    roots = [int(rng.integers(n))]
    while len(roots) < n_faults:
        near = [j for j in range(n) if j not in roots and (A[roots[0], j] or A[j, roots[0]])]
        pool = near if (adjacent and near) else [j for j in range(n) if j not in roots]
        roots.append(int(rng.choice(pool)))
    types = [str(fault or rng.choice(FAULTS)) if i == 0 else str(rng.choice(FAULTS)) for i in range(n_faults)]
    for r, f in zip(roots, types):
        _apply_fault(f, r, intensity * rng.uniform(0.7, 1.3), ramp, base_lat, base_cpu, base_warn, rng, own_lat, cpu, warn_extra, net, e_own, degraded)
    for d in rng.choice([i for i in range(n) if i not in roots], size=min(n_distractors, n - len(roots)), replace=False):
        if rng.random() < 0.5:  # unrelated sustained shift that does not propagate
            cpu[:, d] += ramp * rng.uniform(2.5, 5.0) * sig[d] * base_cpu[d]
        else:
            warn_extra[:, d] += ramp * rng.uniform(1.0, 3.0) * (base_warn[d] + 1)
    M, Tin, E = np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n))
    for i in _callees_first(A):
        callees = np.where(A[i] > 0)[0]
        M[:, i] = own_lat[:, i] + sum((Tin[:, j] for j in callees), np.zeros(T))
        surv = 1 - e_own[:, i]
        for j in callees:
            surv = surv * (1 - E[:, j])
        E[:, i] = 1 - surv
        Tin[:, i] = M[:, i] + net[:, i]
    slow = np.clip(M / M[:t0].mean(0) - 1.5, 0, 1)
    err_rate = np.clip(E + 0.01 * rng.standard_normal((T, n)) + np.sqrt(E * (1 - E) / rate) * rng.standard_normal((T, n)), 0, 1)
    logs = np.stack([rng.poisson(rate * E), rng.poisson(base_warn + rate * slow + warn_extra)], axis=2).astype(float)
    has_caller = A.sum(0) > 0
    tin_lat = np.where(has_caller, Tin, Tin[:t0].mean(0))        # services nobody calls have no inbound spans
    tin_err = np.where(has_caller, np.clip(E + 0.01 * rng.standard_normal((T, n)), 0, 1), 0.0)
    # API analysis: error bodies name the service where the failure STARTED (votes land on it, not on its callers);
    # response size drops when a service falls back to a smaller body; only services that have callers are observed.
    votes = np.where(has_caller, rng.poisson(rate * e_own), 0).astype(float)
    size = 200 + rng.integers(0, 7, n) * 60.0
    resp_bytes = np.where(has_caller, size * (1 + 0.05 * rng.standard_normal((T, n))) * (1 - 0.75 * degraded), size)
    deg_rate = np.where(has_caller, np.clip(degraded + 0.01 * np.abs(rng.standard_normal((T, n))), 0, 1), 0.0)
    return {"metrics": np.stack([cpu, M, err_rate], axis=2), "logs": logs, "traces": np.stack([tin_lat, tin_err], axis=2),
            "api": np.stack([votes, resp_bytes, deg_rate], axis=2),
            "t0": t0, "root": roots[0], "roots": roots, "fault": "+".join(types), "A": A}


def make_dataset(n_services, n_topologies, per_topology, seed, noise_scale=1.0, intensity=1.0, n_faults=1, adjacent=False):
    rng = np.random.default_rng(seed)
    out = []
    for k in range(n_topologies):
        A = make_topology(n_services, seed * 1000 + k)
        out += [simulate_incident(A, rng, noise_scale=noise_scale, intensity=intensity, n_faults=n_faults, adjacent=adjacent)
                for _ in range(per_topology)]
    return out
