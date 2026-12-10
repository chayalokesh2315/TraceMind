"""Does the confidence (score margin between the top two services) tell us when the top suspect is right?

python -m microrca.calibration [live dirs ...]

For each ranker we collect (margin, top-1 correct) per incident, then measure: accuracy by label, AUROC of the margin as a
predictor of correctness, and a cross-validated isotonic calibration (Brier score against always predicting the overall
accuracy, and a reliability table). 'Correct' means the top-ranked service is one of the true root causes.
"""
import sys
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import roc_auc_score

from .eval_multi import sim_training_sets
from .loaders import load_dir
from .rank import HeuristicRanker, Ranker
from .simulator import make_dataset


def collect(ranker, incidents, drop=()):
    m, ok, lab = [], [], []
    for inc in incidents:
        s, _ = ranker.score(inc, drop)
        o = np.argsort(-s)
        m.append(float(s[o[0]] - s[o[1]]))
        ok.append(int(o[0] in inc.get("roots", [inc["root"]])))
        lab.append(ranker.confidence(s))
    return np.array(m), np.array(ok), np.array(lab)


def cv_calibrated(m, ok, folds=5, seed=0):
    p, idx = np.zeros(len(m)), np.random.default_rng(seed).permutation(len(m))
    for f in range(folds):
        test = idx[f::folds]
        train = np.setdiff1d(idx, test)
        iso = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(m[train], ok[train])
        p[test] = iso.predict(m[test])
    return p


def summarize(name, m, ok, lab):
    n, acc = len(ok), ok.mean()
    row = {"set": name, "n": n, "accuracy": round(float(acc), 3)}
    for l in ("high", "medium", "low"):
        sel = ok[lab == l]
        row[f"{l}_n"], row[f"{l}_acc"] = len(sel), (round(float(sel.mean()), 2) if len(sel) else None)
    if 0 < ok.sum() < n:
        p = cv_calibrated(m, ok)
        row["auroc"] = round(float(roc_auc_score(ok, m)), 3)
        row["brier_calibrated"] = round(float(np.mean((p - ok) ** 2)), 4)
        row["brier_constant"] = round(float(np.mean((acc - ok) ** 2)), 4)
    else:
        row["auroc"] = row["brier_calibrated"] = row["brier_constant"] = None  # no errors (or no successes): cannot assess
    return row


def reliability(m, ok, bins=4):
    q = np.quantile(m, np.linspace(0, 1, bins + 1))
    out = []
    for i in range(bins):
        sel = (m >= q[i]) & ((m <= q[i + 1]) if i == bins - 1 else (m < q[i + 1]))
        if sel.any():
            out.append({"margin_range": f"{q[i]:.2f}..{q[i + 1]:.2f}", "n": int(sel.sum()), "observed_accuracy": round(float(ok[sel].mean()), 2)})
    return pd.DataFrame(out)


def hard_sim():
    sets = [make_dataset(12, 4, 40, seed=101, intensity=0.35), make_dataset(12, 4, 40, seed=102, intensity=0.6),
            make_dataset(14, 4, 30, seed=103, noise_scale=1.5), make_dataset(12, 4, 30, seed=104, n_faults=2, intensity=0.6),
            make_dataset(12, 4, 30, seed=105, n_faults=2, adjacent=True, intensity=0.6), make_dataset(20, 3, 30, seed=106, noise_scale=1.3)]
    return [inc for s in sets for inc in s]


def main(dirs):
    _, mixed = sim_training_sets()
    rankers = {"dependency heuristic": HeuristicRanker(), "GB (single+multi trained)": Ranker(dropout=0.35).fit(mixed)}
    datasets = {"simulated, hard mix": hard_sim()}
    live = {d: load_dir(d) for d in dirs}
    live = {d: v for d, v in live.items() if v}
    if live:
        datasets["live, all sets pooled"] = [inc for v in live.values() for inc in v]
    rows = []
    for rn, rk in rankers.items():
        for dn, data in datasets.items():
            m, ok, lab = collect(rk, data)
            rows.append({"ranker": rn, **summarize(dn, m, ok, lab)})
            print(f"\n{rn} on {dn}: reliability by margin quartile")
            print(reliability(m, ok).to_string(index=False))
    df = pd.DataFrame(rows)
    df.to_csv("results/calibration.csv", index=False)
    pd.set_option("display.width", 250)
    print("\n" + df.to_string(index=False))


if __name__ == "__main__":
    main(sys.argv[1:] or ["data/incidents", "data/holdout", "data/holdout2"])
