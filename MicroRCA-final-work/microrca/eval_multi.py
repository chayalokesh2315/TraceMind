"""Evaluation that handles several simultaneous faults and several topologies.

python -m microrca.eval_multi data/mesh_single data/multi_shop data/multi_adjacent data/multi_mesh [--train-live DIR ...]

Metrics per incident with root set R (k = |R|):
  top1_any     the top-ranked service is one of the true roots
  recall_at_k  fraction of the true roots found in the top k
  all_in_top3  every true root is within the top 3
  mrr_any      1 / rank of the best-ranked true root
"""
import argparse, os
import numpy as np
import pandas as pd

from .evaluate import baseline_methods
from .loaders import load_dir
from .rank import HeuristicRanker, Ranker
from .simulator import make_dataset


def multi_metrics(order, roots):
    pos = {int(s): r + 1 for r, s in enumerate(order)}
    ranks = sorted(pos[r] for r in roots)
    k = len(roots)
    return {"top1_any": float(ranks[0] == 1), "recall_at_k": float(np.mean([r <= k for r in ranks])),
            "all_in_top3": float(ranks[-1] <= 3), "mrr_any": 1.0 / ranks[0]}


def suspects_f1(suspects, roots):
    tp = len(set(suspects) & set(roots))
    prec, rec = tp / max(len(suspects), 1), tp / len(roots)
    return 0.0 if tp == 0 else 2 * prec * rec / (prec + rec)


def evaluate_multi(methods, incidents, drop=(), seed=0):
    rng = np.random.default_rng(seed)
    out = {}
    for name, fn in methods.items():
        rows = [multi_metrics(fn(inc, drop, rng), inc.get("roots", [inc["root"]])) for inc in incidents]
        out[name] = {k: float(np.mean([r[k] for r in rows])) for k in rows[0]}
    return out


def sim_training_sets():
    single = make_dataset(12, 8, 40, seed=1)
    multi = (make_dataset(12, 6, 40, seed=5, n_faults=2) + make_dataset(12, 6, 40, seed=6, n_faults=2, adjacent=True)
             + make_dataset(14, 4, 30, seed=7) + make_dataset(14, 4, 30, seed=8, n_faults=2))
    return single, single + multi


def methods_for(extra_train=()):
    single, mixed = sim_training_sets()
    gb_single = Ranker(dropout=0.35).fit(single)
    gb_multi = Ranker(dropout=0.35).fit(mixed + list(extra_train))
    heur = HeuristicRanker()
    m = baseline_methods()
    m.pop("graph walk (weak)", None)
    m["dependency heuristic"] = lambda i, d, r: heur.rank(i, d)
    m["GB trained on single faults"] = lambda i, d, r: gb_single.rank(i, d)
    m["GB trained on single+multi faults"] = lambda i, d, r: gb_multi.rank(i, d)
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--out", default="results/multi_results.csv")
    ap.add_argument("--train-live", nargs="*", default=[], help="live dirs added to the multi-fault GB training set")
    a = ap.parse_args()
    extra = [inc for d in a.train_live for inc in load_dir(d)]
    methods = methods_for(extra)
    rows = []
    for d in a.dirs:
        data = load_dir(d)
        if not data:
            continue
        for label, drop in (("all signals", ()), ("missing traces", ("traces",)), ("metrics only", ("logs", "traces"))):
            for name, res in evaluate_multi(methods, data, drop).items():
                rows.append({"dataset": os.path.basename(os.path.normpath(d)), "n": len(data), "services": len(data[0]["names"]),
                             "faults": len(data[0].get("roots", [1])), "scenario": label, "method": name, **res})
    df = pd.DataFrame(rows)
    df.to_csv(a.out, index=False)
    pd.set_option("display.width", 220)
    for (ds, sc), g in df.groupby(["dataset", "scenario"], sort=False):
        print(f"\n== {ds} (n={g['n'].iloc[0]}, {g['services'].iloc[0]} services, {g['faults'].iloc[0]} fault(s)), {sc} ==")
        print(g[["method", "top1_any", "recall_at_k", "all_in_top3", "mrr_any"]].round(2).to_string(index=False))


if __name__ == "__main__":
    main()
