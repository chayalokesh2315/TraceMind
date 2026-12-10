"""Evaluate on LIVE testbed incidents (data/incidents/*.npz).

Methods: simple baselines, a ranker trained only on simulated incidents (sim -> live transfer),
and a ranker trained on simulated + live data with k-fold cross-validation on the live incidents.
"""
import argparse, os, sys
import numpy as np
import pandas as pd
from .evaluate import baseline_methods, evaluate, metrics_from_ranks, true_rank
from .loaders import load_dir
from .rank import Ranker
from .simulator import make_dataset


def cv_ranks(live, sim, drop, folds=4, seed=0):
    ranks = []
    order = np.random.default_rng(seed).permutation(len(live))
    for f in range(folds):
        test = [live[i] for i in order[f::folds]]
        train = [live[i] for i in order if i not in set(order[f::folds])]
        model = Ranker(dropout=0.35, seed=seed).fit(sim + train * 3)
        ranks += [true_rank(model.rank(inc, drop), inc["root"]) for inc in test]
    return ranks


def main(path="data/incidents", train_live=None):
    train_live = [train_live] if isinstance(train_live, str) else train_live
    live = load_dir(path)
    if len(live) < 8:
        sys.exit(f"Need at least 8 incidents in {path}; found {len(live)}. Run: python -m testbed.run_incidents")
    sim = make_dataset(12, 8, 40, seed=1)
    robust = Ranker(dropout=0.35).fit(sim)
    methods = baseline_methods()
    methods["sim-trained GB ranker"] = lambda inc, d, rng: robust.rank(inc, d)
    if train_live:  # held-out evaluation: train on simulated + a different live set, test on `path`
        dev = [inc for d in train_live for inc in load_dir(d)]
        mixed = Ranker(dropout=0.35).fit(sim + dev * 3)
        methods["sim+dev-live GB ranker"] = lambda inc, d, rng: mixed.rank(inc, d)
    rows = []
    for label, drop in [("all signals", ()), ("missing metrics", ("metrics",)),
                        ("missing logs", ("logs",)), ("missing traces", ("traces",)),
                        ("metrics only", ("logs", "traces"))]:
        for name, res in evaluate(methods, live, drop).items():
            rows.append({"scenario": label, "method": name, **res})
        if not train_live:
            rows.append({"scenario": label, "method": "sim+live GB ranker (CV)",
                         **metrics_from_ranks(cv_ranks(live, sim, drop))})
    df = pd.DataFrame(rows)
    name = os.path.basename(os.path.normpath(path))
    df.to_csv("results/live_results.csv" if name == "incidents" else f"results/{name}_results.csv", index=False)
    pd.set_option("display.width", 200)
    print(f"{len(live)} live incidents, {live[0]['A'].shape[0]} services")
    for sc, g in df.groupby("scenario", sort=False):
        print(f"\n== {sc} ==\n" + g.drop(columns="scenario").round(3).to_string(index=False))
    from .rank import HeuristicRanker
    heur = HeuristicRanker()
    for name, rk in (("dependency heuristic", heur), ("sim-trained GB ranker", robust)):
        rows2 = [(rk.confidence(rk.score(inc)[0]), true_rank(rk.rank(inc), inc["root"]) == 1) for inc in live]
        print(f"\nConfidence label vs correctness, {name}:")
        for lvl in ("high", "medium", "low"):
            sel = [ok for c, ok in rows2 if c == lvl]
            print(f"  {lvl:6} n={len(sel):2d}  correct={np.mean(sel):.2f}" if sel else f"  {lvl:6} n= 0")
    by_fault = pd.DataFrame([{"fault": inc["fault"], "rank": true_rank(robust.rank(inc), inc["root"])} for inc in live])
    print("\nSim-trained ranker, Top-1 by fault type:")
    print(by_fault.assign(top1=by_fault["rank"] == 1).groupby("fault")["top1"].mean().round(3).to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", default="data/incidents")
    ap.add_argument("--train-live", nargs="+", default=None, help="extra live set to train on (for held-out evaluation)")
    a = ap.parse_args()
    main(a.path, a.train_live)
