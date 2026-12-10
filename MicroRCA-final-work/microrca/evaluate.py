import numpy as np
import pandas as pd
from .simulator import ALL_MODALITIES, make_dataset
from .features import ABS_FLOOR, first_deviation_time, incident_scores, missing_of
from .rank import Ranker, build_features, fuse, random_walk, rank_by, dependency_heuristic, pagerank_reverse


def metrics_from_ranks(ranks_of_truth):
    r = np.asarray(ranks_of_truth)
    return {"top1": float((r == 1).mean()), "top3": float((r <= 3).mean()), "mrr": float((1 / r).mean())}


def true_rank(order, root):
    return int(np.where(order == root)[0][0]) + 1


def evaluate(methods, incidents, drop=(), seed=0):
    rng = np.random.default_rng(seed)
    rows = {}
    for name, fn in methods.items():
        ranks = [true_rank(fn(inc, drop, rng), inc["root"]) for inc in incidents]
        rows[name] = metrics_from_ranks(ranks)
    return rows


def single_modality(m):
    def fn(inc, drop, rng):
        s = incident_scores(inc, drop)[m]
        return rank_by(np.zeros(len(inc["A"])) if s is None else s, rng)
    return fn


def fusion_mean(inc, drop, rng):
    f = fuse(incident_scores(inc, drop))
    return rank_by(np.zeros(len(inc["A"])) if f is None else f, rng)


def graph_walk(inc, drop, rng):
    f = fuse(incident_scores(inc, drop))
    f = np.zeros(len(inc["A"])) if f is None else f / (f.max() + 1e-9)
    return rank_by(random_walk(inc["A"], f), rng)


def _fused_norm(inc, drop):
    f = fuse(incident_scores(inc, drop))
    return np.zeros(len(inc["A"])) if f is None else f / (f.max() + 1e-9)


def dep_heuristic(inc, drop, rng):
    return rank_by(dependency_heuristic(inc["A"], _fused_norm(inc, drop)), rng)


def pagerank_baseline(inc, drop, rng):
    return rank_by(pagerank_reverse(inc["A"], _fused_norm(inc, drop)), rng)


def earliest_onset(inc, drop, rng):
    """Temporal baseline: the service whose anomaly started first is the root cause (ties: stronger anomaly)."""
    gone, n = missing_of(inc, drop), len(inc["A"])
    onset = np.full(n, np.inf)
    for m in ("metrics", "logs", "traces", "api"):
        if m in gone:
            continue
        for i in range(n):
            t = first_deviation_time(inc[m], inc["t0"], i, ABS_FLOOR[m])
            if t is not None:
                onset[i] = min(onset[i], t)
    return rank_by(-np.where(np.isinf(onset), 1e6, onset) + 1e-3 * _fused_norm(inc, drop), rng)


def corr_entry(inc, drop, rng):
    """Correlation baseline: services whose series move most like the entry service's latency are the suspects."""
    n = len(inc["A"])
    entry = int(np.argmax(inc["A"].sum(0) == 0))
    if "metrics" in missing_of(inc, drop):
        return rank_by(np.zeros(n), rng)
    y = inc["metrics"][:, entry, 1]
    score = np.zeros(n)
    for i in range(n):
        for m in ("metrics", "logs", "traces", "api"):
            if m in missing_of(inc, drop):
                continue
            for c in range(inc[m].shape[2]):
                x = inc[m][:, i, c]
                if x.std() > 1e-9 and y.std() > 1e-9:
                    score[i] = max(score[i], abs(float(np.corrcoef(x, y)[0, 1])))
    return rank_by(score, rng)


def baseline_methods():
    return {"metrics only": single_modality("metrics"), "logs only": single_modality("logs"),
            "traces only": single_modality("traces"), "fusion (no graph)": fusion_mean,
            "PageRank (simple)": pagerank_baseline, "earliest onset": earliest_onset,
            "correlation with entry latency": corr_entry, "dependency heuristic": dep_heuristic,
            "graph walk (weak)": graph_walk}


def run_all(seed=0, n_train_topologies=8, per_topology=40):
    train = make_dataset(12, n_train_topologies, per_topology, seed=1 + 100 * seed)
    lr = Ranker(dropout=0.35, seed=seed, model="lr").fit(train)
    plain = Ranker(dropout=0.0, seed=seed).fit(train)
    robust = Ranker(dropout=0.35, seed=seed).fit(train)
    methods = baseline_methods()
    methods["learned LR + dropout"] = lambda inc, d, rng: lr.rank(inc, d)
    methods["learned GB, no dropout"] = lambda inc, d, rng: plain.rank(inc, d)
    methods["learned GB + dropout (ours)"] = lambda inc, d, rng: robust.rank(inc, d)
    same = make_dataset(12, 5, 40, seed=2 + 100 * seed)                       # new topologies, same size
    shifted = make_dataset(24, 4, 50, seed=3 + 100 * seed, noise_scale=1.6)   # bigger system, noisier
    scenarios = [("all signals", same, ()), ("missing metrics", same, ("metrics",)),
                 ("missing logs", same, ("logs",)), ("missing traces", same, ("traces",)),
                 ("metrics only", same, ("logs", "traces")),
                 ("shifted system (24 svc, noisy)", shifted, ()),
                 ("shifted + missing traces", shifted, ("traces",))]
    rows = []
    for label, data, drop in scenarios:
        for name, res in evaluate(methods, data, drop, seed).items():
            rows.append({"scenario": label, "method": name, **res})
    return pd.DataFrame(rows), robust


def run_multi_seed(seeds=(0, 1, 2, 3, 4)):
    """Mean and std over seeds (new training data, new test topologies each time)."""
    frames = [run_all(seed=s)[0].assign(seed=s) for s in seeds]
    df = pd.concat(frames)
    g = df.groupby(["scenario", "method"], sort=False)[["top1", "top3", "mrr"]].agg(["mean", "std"])
    g.columns = [f"{a}_{b}" for a, b in g.columns]
    return g.reset_index()
