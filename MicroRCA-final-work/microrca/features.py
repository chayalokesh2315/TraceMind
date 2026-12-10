"""Per-signal anomaly scoring: how far each service drifts from its own pre-fault baseline."""
import numpy as np
from .simulator import ALL_MODALITIES

SELF_TIME = True          # trace latency -> "self time": a service's inbound latency minus the latency of the services it calls
SELF_TIME_METRICS = False # same idea for the server-side latency metric (helps when traces are missing)
LAT_CHANNEL = {"traces": 0, "metrics": 1}
# Noise floor: a baseline with (almost) no variance, e.g. an error-log count that is always 0, must not turn one stray
# event into an enormous z-score. Spread is at least 10% of the baseline level and an absolute floor per channel.
REL_FLOOR = 0.10
ABS_FLOOR = {"metrics": [0.0, 0.0, 0.02], "logs": [1.0, 1.0], "traces": [0.0, 0.02], "api": [1.0, 0.0, 0.02]}
# The API signal is silent for most fault types. Per-incident max-normalisation would turn its noise into a full-strength
# signal, so it is scaled against at least a 3-sigma deviation instead.
ANCHOR = {"api": float(np.log1p(3.0))}


def self_time(sig, A, ch=0):
    out = sig.copy()
    out[:, :, ch] = sig[:, :, ch] - np.einsum("ij,tj->ti", A, sig[:, :, ch])
    return out


def channel_z(sig, t0, A=None, ch=0, floor=None):
    """(n, channels) deviation of the fault window from the baseline, in baseline standard deviations.

    With A given (traces), latency is converted to self time and only increases count, so a slow callee
    is not blamed on every service above it.
    """
    positive = A is not None
    scale = np.abs(sig[:t0]).mean(0)  # level of the original signal, before any self-time conversion
    if positive:
        sig = self_time(sig, A, ch)
    base, win = sig[:t0], sig[t0:]
    d = np.abs(win.mean(0) - base.mean(0))
    if positive:  # only a latency increase counts as evidence
        d[:, ch] = np.maximum(win.mean(0)[:, ch] - base.mean(0)[:, ch], 0)
    spread = np.sqrt(base.std(0) ** 2 + (REL_FLOOR * scale) ** 2 + (np.asarray(floor if floor is not None else 0.0)) ** 2)
    return d / (spread + 1e-9)


def modality_scores(sig, t0, A=None, normalize=True, ch=0, floor=None, anchor=None):
    """(n,) anomaly score: max over channels, log-squashed; scaled to [0, 1] when normalize."""
    s = np.log1p(channel_z(sig, t0, A, ch, floor).max(axis=1))
    return s / (max(s.max(), anchor or 0.0) + 1e-9) if normalize else s


def missing_of(inc, drop=()):
    return set(drop) | set(inc.get("missing", ()))


def _graph_arg(m, inc):
    """The call graph is passed (to enable self time) for traces and, optionally, for the latency metric."""
    return inc["A"] if (m == "traces" and SELF_TIME) or (m == "metrics" and SELF_TIME_METRICS) else None


def incident_scores(inc, drop=(), normalize=True):
    """Dict modality -> (n,) scores, or None when that modality is missing."""
    gone = missing_of(inc, drop)
    return {m: (None if m in gone else modality_scores(inc[m], inc["t0"], _graph_arg(m, inc), normalize, LAT_CHANNEL.get(m, 0), ABS_FLOOR[m], ANCHOR.get(m)))
            for m in ALL_MODALITIES}


def anomaly_level(inc, drop=()):
    """Absolute strength of the strongest deviation (log1p of z); used to decide whether to raise an alert."""
    vals = [s.max() for s in incident_scores(inc, drop, normalize=False).values() if s is not None]
    return float(max(vals)) if vals else 0.0


def infer_fault(inc, service, drop=(), min_z=3.0):
    """Guess the fault type from which signal moved most on `service` (heuristic, used when no label exists)."""
    gone = missing_of(inc, drop)
    z = {m: channel_z(inc[m], inc["t0"], _graph_arg(m, inc), LAT_CHANNEL.get(m, 0), ABS_FLOOR[m])[service] for m in ALL_MODALITIES if m not in gone}
    g = {"cpu": z["metrics"][0] if "metrics" in z else 0,
         "error": max([z["metrics"][2] if "metrics" in z else 0, z["logs"][0] if "logs" in z else 0,
                       z["traces"][1] if "traces" in z else 0]),
         "network": z["traces"][0] if "traces" in z else 0,
         "memory": z["logs"][1] if "logs" in z else 0}
    best = max(g, key=g.get)
    return best if g[best] >= min_z else "unknown"


def first_deviation_time(sig, t0, service, floor=None):
    """First step (after baseline) where the service's worst channel exceeds 3 spreads for 3 steps (same noise floor as scoring)."""
    base = sig[:t0, service, :]
    spread = np.sqrt(base.std(0) ** 2 + (REL_FLOOR * np.abs(base).mean(0)) ** 2 + np.asarray(floor if floor is not None else 0.0) ** 2)
    z = np.abs(sig[:, service, :] - base.mean(0)) / (spread + 1e-9)
    hit = z.max(axis=1) > 3
    for t in range(t0, len(hit) - 2):
        if hit[t] and hit[t + 1] and hit[t + 2]:
            return t
    return None
