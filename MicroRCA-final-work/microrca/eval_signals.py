"""Which signals matter? Top-1 accuracy for every non-empty subset of {metrics, logs, traces, api}, per ranker, and per fault type.

python -m microrca.eval_signals data/api_single data/api_multi data/api_mesh

Top-1 counts the top-ranked service being any one of the true roots. Data without an API signal is evaluated with api missing.
"""
import os, sys
from itertools import combinations

import numpy as np
import pandas as pd

from .eval_multi import multi_metrics
from .loaders import load_dir
from .models import load_or_train
from .rank import HeuristicRanker
from .simulator import ALL_MODALITIES


def subsets():
    for r in range(1, len(ALL_MODALITIES) + 1):
        yield from combinations(ALL_MODALITIES, r)


def top1(ranker, incidents, keep):
    drop = tuple(m for m in ALL_MODALITIES if m not in keep)
    return float(np.mean([multi_metrics(ranker.rank(i, drop), i.get("roots", [i["root"]]))["top1_any"] for i in incidents]))


def main(dirs):
    sets = {os.path.basename(os.path.normpath(d)): load_dir(d) for d in dirs}
    sets = {k: v for k, v in sets.items() if v}
    rankers = {"dependency heuristic": HeuristicRanker(), "learned GB": load_or_train()}
    rows = []
    for rn, rk in rankers.items():
        for keep in subsets():
            row = {"ranker": rn, "signals": "+".join(keep)}
            for name, data in sets.items():
                row[name] = round(top1(rk, data, keep), 2)
            rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv("results/signals_results.csv", index=False)
    pd.set_option("display.width", 200)
    for rn in rankers:
        print(f"\n== {rn}: top-1 by signal subset ==")
        print(df[df.ranker == rn].drop(columns="ranker").to_string(index=False))
    single = next((v for k, v in sets.items() if "single" in k), None)
    if single:
        print("\n== single-fault set, heuristic, top-1 by fault type ==")
        out = []
        for keep in [("metrics",), ("logs",), ("traces",), ("api",), tuple(ALL_MODALITIES)]:
            row = {"signals": "+".join(keep)}
            for f in ("cpu", "network", "error", "memory"):
                sub = [i for i in single if i["fault"] == f]
                row[f] = round(top1(rankers["dependency heuristic"], sub, keep), 2) if sub else None
            out.append(row)
        pf = pd.DataFrame(out)
        pf.to_csv("results/signals_by_fault.csv", index=False)
        print(pf.to_string(index=False))


if __name__ == "__main__":
    main(sys.argv[1:] or ["data/api_single", "data/api_multi", "data/api_mesh"])
