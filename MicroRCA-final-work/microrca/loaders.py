"""Load incidents into the array format the ranker uses.

Incident dict: metrics (T, n, 3), logs (T, n, 2), traces (T, n, 2), A (n, n) with A[i, j] = i calls j,
t0 (first fault step), root (index, if known), fault (str), names (list of service names).
"""
import glob
import json
import numpy as np
import pandas as pd

CHANNELS = {"metrics": ["cpu", "latency", "error_rate"], "logs": ["error_logs", "warn_logs"],
            "traces": ["inbound_latency", "inbound_errors"], "api": ["error_origin_votes", "response_bytes", "degraded_rate"]}
AGG = {"metrics": "mean", "logs": "sum", "traces": "mean", "api": "mean"}


def load_incident(path):
    d = np.load(path, allow_pickle=True)
    inc = {k: d[k] for k in ("metrics", "logs", "traces", "A")}
    inc.update(t0=int(d["t0"]), root=int(d["root"]), fault=str(d["fault"]), names=[str(x) for x in d["names"]])
    inc["roots"] = [int(x) for x in d["roots"]] if "roots" in d.files else [inc["root"]]
    if "errors" in d.files:
        inc["errors"] = json.loads(str(d["errors"]))
    if "api" in d.files:
        inc["api"] = d["api"]
    else:  # incidents recorded before API analysis existed: no API signal
        inc["api"], inc["missing"] = np.zeros(inc["traces"].shape[:2] + (3,)), ["api"]
    inc["bucket_s"] = float(d["bucket_s"]) if "bucket_s" in d.files else 0.5  # all stored live data comes from the testbed
    return inc


def load_dir(path):
    return [load_incident(p) for p in sorted(glob.glob(f"{path}/*.npz"))]  # empty list if the folder is missing


def from_long_tables(tables, edges, t_fault, root=None, fault="unknown", bin_seconds=1.0):
    """Adapter for real data. tables: {"metrics"|"logs"|"traces": DataFrame[time, service, channel, value]}.

    Channel names must match CHANNELS (rename columns of your dataset to these before calling).
    edges: iterable of (caller, callee). t_fault: time the fault started (same unit as `time`, seconds).
    """
    services = sorted({s for df in tables.values() for s in df["service"].unique()} | {x for e in edges for x in e})
    idx = {s: i for i, s in enumerate(services)}
    tmin = min(df["time"].min() for df in tables.values())
    tmax = max(df["time"].max() for df in tables.values())
    T = int((tmax - tmin) // bin_seconds) + 1
    inc = {"names": services, "fault": fault, "t0": int((t_fault - tmin) // bin_seconds),
           "root": idx[root] if root is not None else -1}
    for mod, chans in CHANNELS.items():
        arr = np.full((T, len(services), len(chans)), np.nan)
        df = tables.get(mod)
        if df is not None and len(df):
            df = df.assign(bin=((df["time"] - tmin) // bin_seconds).astype(int))
            g = df.groupby(["bin", "service", "channel"])["value"].agg(AGG[mod]).reset_index()
            for r in g.itertuples():
                if r.channel in chans:
                    arr[r.bin, idx[r.service], chans.index(r.channel)] = r.value
        for i in range(arr.shape[1]):
            for c in range(arr.shape[2]):
                col = arr[:, i, c]
                fill = 0.0 if np.isnan(col).all() else float(np.nanmean(col))
                last = fill
                for t in range(T):
                    if np.isnan(col[t]):
                        col[t] = 0.0 if (mod == "logs" or (mod == "api" and c == 0)) else last
                    else:
                        last = col[t]
        inc[mod] = arr
    inc["missing"] = [m for m in CHANNELS if tables.get(m) is None or not len(tables[m])]
    A = np.zeros((len(services), len(services)))
    for a, b in edges:
        A[idx[a], idx[b]] = 1
    inc["A"] = A
    return inc
