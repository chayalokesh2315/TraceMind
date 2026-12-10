"""Turn raw per-service telemetry into the arrays the ranker uses: (T, services, channels)."""
import numpy as np
from .topology import NAMES


def _ffill(x):
    for j in range(x.shape[1]):
        col = x[:, j]
        valid = ~np.isnan(col)
        fill = np.nanmean(col) if valid.any() else 0.0
        last = fill
        for t in range(len(col)):
            if np.isnan(col[t]):
                col[t] = last
            else:
                last = col[t]
    return x


def build_incident(tele, t_start, t_end, t_fault, root, fault):
    bucket = next(iter(tele.values()))["bucket"]
    i0, i1, if_ = int(t_start / bucket), int(t_end / bucket), int(t_fault / bucket)
    T, n = i1 - i0, len(NAMES)
    idx = {m: k for k, m in enumerate(NAMES)}
    metrics = np.full((T, n, 3), np.nan)
    logs = np.zeros((T, n, 2))
    lat_sum, lat_n, err_n = np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n))
    bytes_sum, deg_n, votes = np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n))
    A = np.zeros((n, n))
    per_recorder, paths = {}, {}  # error samples: how often each service recorded (origin, message), and the longest path seen
    for name, t in tele.items():
        i = idx[name]
        for key, b in t["buckets"].items():
            k = int(key) - i0
            if not 0 <= k < T:
                continue
            if b["n"]:
                metrics[k, i, 1] = b["lat"] / b["n"]
                metrics[k, i, 2] = b["err"] / b["n"]
            metrics[k, i, 0] = b["cpu"]
            logs[k, i] = [b["elog"], b["wlog"]]
            for key, cnt in b.get("errs", {}).items():
                chain_s, msg = key.split("|", 1)
                chain = chain_s.split(">")
                g = (chain[0], msg)
                per_recorder[g + (name,)] = per_recorder.get(g + (name,), 0) + cnt
                if len(chain) > len(paths.get(g, [])):
                    paths[g] = chain
            for origin, cnt in b.get("origins", {}).items():
                if origin in idx:
                    votes[k, idx[origin]] += cnt  # error bodies that name this service as where the failure started
            for callee, v in b["client"].items():
                cn, cl, ce = v[0], v[1], v[2]
                j = idx[callee]
                lat_sum[k, j] += cl
                lat_n[k, j] += cn
                err_n[k, j] += ce
                A[i, j] = 1
                if len(v) >= 5:
                    bytes_sum[k, j] += v[3]
                    deg_n[k, j] += v[4]
    for i in range(n):
        for c in (0, 1, 2):
            metrics[:, i, c] = _ffill(metrics[:, i:i + 1, c])[:, 0] if c else np.nan_to_num(metrics[:, i, c])
    tl = np.where(lat_n > 0, lat_sum / np.maximum(lat_n, 1), np.nan)
    te = np.where(lat_n > 0, err_n / np.maximum(lat_n, 1), np.nan)
    traces = _ffill(np.stack([tl, te], axis=2).reshape(T, n * 2)).reshape(T, n, 2)
    roots = [idx[r] for r in ([root] if isinstance(root, str) else root)]
    fault = fault if isinstance(fault, str) else "+".join(fault)
    seen = lat_n > 0
    resp_bytes = _ffill(np.where(seen, bytes_sum / np.maximum(lat_n, 1), np.nan))
    degraded = np.where(seen, deg_n / np.maximum(lat_n, 1), 0.0)
    api = np.stack([votes, resp_bytes, degraded], axis=2)
    # each failed request is recorded once per hop; the largest per-service count is the number of failed requests
    errors = [{"origin": g[0], "error": g[1], "path": paths[g],
               "count": max(c for (o, m, _), c in per_recorder.items() if (o, m) == g)} for g in paths]
    errors = sorted(errors, key=lambda e: -e["count"])[:10]
    return {"metrics": metrics, "logs": logs, "traces": traces, "api": api, "errors": errors, "t0": if_ - i0, "root": roots[0], "roots": roots,
            "fault": fault, "A": A, "names": list(NAMES), "bucket_s": bucket}
