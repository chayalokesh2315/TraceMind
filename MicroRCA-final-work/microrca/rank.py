"""Graph-based fusion and root cause ranking, with an interpretable learned ranker."""
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from .simulator import ALL_MODALITIES
from .features import ABS_FLOOR, incident_scores, first_deviation_time

FEATURES = list(ALL_MODALITIES) + [f"has_{m}" for m in ALL_MODALITIES] + [
            "fused", "callee_mean", "callee_max", "caller_mean", "walk", "fused_minus_callee_max",
            "peak", "peak_minus_callee_peak"]


def fuse(scores):
    avail = [s for s in scores.values() if s is not None]
    return np.mean(avail, axis=0) if avail else None


def random_walk(A, score, alpha=0.15, iters=60):
    """Personalised walk from anomalous callers toward callees; mass accumulates on the culprit."""
    n = len(A)
    W = A * (score[None, :] + 0.05)
    W = W + np.diag(0.4 * score + 0.02)  # a node keeps some mass, but less than flows to anomalous callees
    P = W / W.sum(1, keepdims=True)
    r = (score + 1e-6) / (score + 1e-6).sum()
    p = r.copy()
    for _ in range(iters):
        p = alpha * r + (1 - alpha) * (p @ P)
    return p / (p.max() + 1e-9)


def build_features(A, scores):
    n = len(A)
    fused = fuse(scores)
    if fused is None:
        fused = np.zeros(n)
    fused = fused / (fused.max() + 1e-9)
    outdeg, indeg = np.maximum(A.sum(1), 1), np.maximum(A.sum(0), 1)
    callee_mean = (A @ fused) / outdeg
    callee_max = np.max(A * fused[None, :], axis=1)
    caller_mean = (A.T @ fused) / indeg
    walk = random_walk(A, fused)
    cols = []
    for m in ALL_MODALITIES:
        s = scores[m]
        cols.append(np.zeros(n) if s is None else s)
    cols += [np.full(n, float(scores[m] is not None)) for m in ALL_MODALITIES]
    avail = [v for v in scores.values() if v is not None]
    peak = np.max(avail, axis=0) if avail else np.zeros(n)  # strongest single-signal evidence per service
    peak = peak / (peak.max() + 1e-9)
    callee_peak = np.max(A * peak[None, :], axis=1)
    cols += [fused, callee_mean, callee_max, caller_mean, walk, fused - callee_max, peak, peak - callee_peak]
    return np.stack(cols, axis=1)


def _tiebreak(x, rng):
    return x + 1e-9 * rng.standard_normal(len(x))


class Ranker:
    """Learned ranker. dropout>0 trains with randomly missing modalities."""

    def __init__(self, dropout=0.0, seed=0, model="gb"):
        self.dropout, self.rng, self.kind = dropout, np.random.default_rng(seed), model
        self.model = (LogisticRegression(C=2.0, max_iter=2000, class_weight="balanced") if model == "lr" else
                      HistGradientBoostingClassifier(max_iter=150, learning_rate=0.1, max_depth=3, random_state=seed))
        self.importances_ = None

    def fit(self, incidents, copies=3):
        X, y = [], []
        for _ in range(copies if self.dropout > 0 else 1):
            for inc in incidents:
                drop = ()
                if self.dropout > 0:
                    drop = [m for m in ALL_MODALITIES if self.rng.random() < self.dropout]
                    if len(drop) == len(ALL_MODALITIES):
                        drop = drop[:-1]
                F = build_features(inc["A"], incident_scores(inc, drop))
                X.append(F)
                y.append(np.clip(sum(np.eye(len(F))[r] for r in inc.get("roots", [inc["root"]])), 0, 1))
        X, y = np.vstack(X), np.concatenate(y)
        self.model.fit(X, y)
        if self.kind != "lr":  # global feature importance, used to word the explanation
            sub = self.rng.choice(len(X), size=min(3000, len(X)), replace=False)
            imp = permutation_importance(self.model, X[sub], y[sub], n_repeats=3, random_state=0, scoring="roc_auc")
            self.importances_ = np.clip(imp.importances_mean, 0, None)
        return self

    def score(self, inc, drop=()):
        drop = tuple(set(drop) | set(inc.get("missing", ())))
        F = build_features(inc["A"], incident_scores(inc, drop))
        if self.kind == "lr":
            return self.model.decision_function(F), F
        p = np.clip(self.model.predict_proba(F)[:, 1], 1e-4, 1 - 1e-4)
        return np.log(p / (1 - p)), F

    margins = (3.0, 1.0)  # logit margin between the top two services for high / medium confidence

    def confidence(self, scores):
        s = np.sort(scores)[::-1]
        m = float(s[0] - s[1]) if len(s) > 1 else float(s[0])
        return "high" if m >= self.margins[0] else "medium" if m >= self.margins[1] else "low"

    def _evidence(self, inc, drop, F, top):
        if self.kind == "lr":
            contrib = self.model.coef_[0] * F[top]
        else:  # importance x how much this service stands out from the others on that feature
            contrib = self.importances_ * (F[top] - F.mean(0))
        best = sorted(zip(FEATURES, contrib), key=lambda kv: -kv[1])[:3]
        return "Evidence: " + "; ".join(f"{k} (+{v:.2f})" for k, v in best if v > 0)

    def suspects(self, scores):
        """Indices judged to be root causes: the top service plus any other with p >= 0.5 (multi-fault)."""
        top = int(np.argmax(scores))
        return [top] + [int(i) for i in np.argsort(-scores) if i != top and scores[i] >= 0]

    def rank(self, inc, drop=()):
        s, _ = self.score(inc, drop)
        return np.argsort(-_tiebreak(s, self.rng))

    def explain(self, inc, drop=(), names=None):
        drop = tuple(set(drop) | set(inc.get("missing", ())))
        s, F = self.score(inc, drop)
        order = np.argsort(-s)
        top = int(order[0])
        n = len(s)
        names = names or [f"svc-{i}" for i in range(n)]
        lines = [f"Top suspect: {names[top]}  (next: {', '.join(names[i] for i in order[1:3])})",
                 self._evidence(inc, drop, F, top), f"Confidence: {self.confidence(s)} (rule of thumb from the score margin)"]
        times = {m: first_deviation_time(inc[m], inc["t0"], top, ABS_FLOOR[m]) for m in ALL_MODALITIES if m not in drop}
        times = {m: t for m, t in times.items() if t is not None}
        if times:
            m = min(times, key=times.get)
            lines.append(f"First deviation: {m} at t={times[m]} (fault window starts t={inc['t0']})")
        fused = fuse(incident_scores(inc, drop))
        if "api" not in drop:  # what the request/response bodies say about this service
            a, t0 = inc["api"], inc["t0"]
            votes, deg = float(a[t0:, top, 0].sum()), float(a[t0:, top, 2].mean())
            b0, b1 = float(a[:t0, top, 1].mean()), float(a[t0:, top, 1].mean())
            parts = []
            if votes > 0:
                parts.append(f"{int(votes)} error responses name {names[top]} as where the failure started")
            if deg >= 0.1:
                parts.append(f"{deg:.0%} of its responses are degraded fallbacks")
            if b0 > 0 and b1 / b0 < 0.8:
                parts.append(f"its response size fell {1 - b1 / b0:.0%}")
            if parts:
                lines.append("API evidence: " + "; ".join(parts))
        affected = [names[u] for u in np.where(inc["A"][:, top] > 0)[0] if fused[u] > 0.3 * fused.max()]
        if affected:
            lines.append(f"Likely impacted callers: {', '.join(affected)}")
        if drop:
            lines.append(f"Missing signals handled: {', '.join(drop)}")
        return "\n".join(lines)


def rank_by(scores_vec, rng):
    return np.argsort(-_tiebreak(scores_vec, rng))


def dependency_heuristic(A, fused):
    """Simple rule: a service is suspicious if it is anomalous while the services it calls look healthy."""
    return fused - np.max(A * fused[None, :], axis=1)


def pagerank_reverse(A, fused, d=0.85, iters=60):
    """Classic PageRank on the call graph with anomaly-weighted edges and teleport (simple baseline)."""
    n = len(A)
    W = A * (fused[None, :] + 0.05)
    rows = W.sum(1, keepdims=True)
    tele = (fused + 1e-6) / (fused + 1e-6).sum()
    P = np.where(rows > 0, W / np.maximum(rows, 1e-9), tele[None, :])
    p = tele.copy()
    for _ in range(iters):
        p = (1 - d) * tele + d * (p @ P)
    return p


class HeuristicRanker(Ranker):
    """No training: a service is suspicious when it is anomalous but the services it calls look healthy.
    Strongest method on the live testbed incidents (see README); the learned Ranker is kept for comparison."""

    margins = (0.30, 0.10)

    def __init__(self, seed=0, use_api=False):
        # API analysis is mostly silent (it only reacts to error and degraded-response faults); mean fusion would give it the
        # same weight as the always-informative signals and dilute them, so by default it only feeds the explanation.
        self.rng, self.use_api = np.random.default_rng(seed), use_api

    def _gone(self, inc, drop):
        gone = set(drop) | set(inc.get("missing", ()))
        return tuple(gone if self.use_api else gone | {"api"})

    def fit(self, incidents, copies=3):
        return self

    def suspects(self, scores):
        top = int(np.argmax(scores))
        return [top] + [int(i) for i in np.argsort(-scores) if i != top and scores[i] >= max(0.3, 0.6 * scores[top])]

    def score(self, inc, drop=()):
        fused = fuse(incident_scores(inc, self._gone(inc, drop)))
        fused = np.zeros(len(inc["A"])) if fused is None else fused / (fused.max() + 1e-9)
        return dependency_heuristic(inc["A"], fused), None

    def _evidence(self, inc, drop, F, top):
        scores = incident_scores(inc, self._gone(inc, drop))
        fused = fuse(scores)
        fused = fused / (fused.max() + 1e-9)
        callee = float(np.max(inc["A"][top] * fused)) if inc["A"][top].any() else 0.0
        per = ", ".join(f"{m} {v[top]:.2f}" for m, v in scores.items() if v is not None)
        return f"Evidence: anomaly {fused[top]:.2f} ({per}) while the services it calls peak at only {callee:.2f}"
