"""Plain-language description of what a service is doing wrong: symptoms with before/after numbers, a headline,
and the errors that were observed (from API response bodies)."""
import numpy as np

from .features import ABS_FLOOR, LAT_CHANNEL, _graph_arg, channel_z, missing_of
from .simulator import ALL_MODALITIES

# (signal, channel index) -> (label, unit, percent?)
INFO = {
    ("metrics", 0): ("CPU time per interval", "ms", False), ("metrics", 1): ("Response time", "ms", False),
    ("metrics", 2): ("Error rate", "%", True),
    ("logs", 0): ("Error log lines per interval", "", False), ("logs", 1): ("Warning log lines per interval", "", False),
    ("traces", 0): ("Time its callers wait for it", "ms", False), ("traces", 1): ("Calls to it that fail", "%", True),
    ("api", 0): ("Error responses that name it as the origin", "", False), ("api", 1): ("Response size", "bytes", False),
    ("api", 2): ("Degraded (fallback) responses", "%", True),
}


def _fmt(v, unit):
    if unit == "%":
        return f"{v:.0f}%"
    txt = f"{v:.0f}" if abs(v) >= 10 else f"{v:.1f}"
    return f"{txt} {unit}".strip()


def _change(before, after, unit):
    if before <= 1e-9 or (unit == "%" and before < 0.5):
        return f"from none to {_fmt(after, unit)}"
    r = after / before
    if r >= 1.5:
        return f"{_fmt(before, unit)} to {_fmt(after, unit)} ({r:.1f}x higher)"
    if r <= 0.67:
        return f"{_fmt(before, unit)} to {_fmt(after, unit)} ({(1 - r) * 100:.0f}% lower)"
    return f"{_fmt(before, unit)} to {_fmt(after, unit)}"


def symptoms(inc, service, drop=(), limit=6):
    """Channels of `service` that moved clearly (3+ spreads) in the fault window, strongest first."""
    gone, t0, out = missing_of(inc, drop), inc["t0"], []
    for m in ALL_MODALITIES:
        if m in gone:
            continue
        z = channel_z(inc[m], t0, _graph_arg(m, inc), LAT_CHANNEL.get(m, 0), ABS_FLOOR[m])[service]
        for c in range(inc[m].shape[2]):
            if z[c] < 3:
                continue
            label, unit, pct = INFO[(m, c)]
            k = 100.0 if pct else 1.0
            before, after = float(inc[m][:t0, service, c].mean()) * k, float(inc[m][t0:, service, c].mean()) * k
            out.append({"signal": m, "channel": label, "before": round(before, 2), "after": round(after, 2),
                        "change": _change(before, after, unit), "strength": round(float(z[c]), 1), "key": f"{m}.{c}"})
    return sorted(out, key=lambda s: -s["strength"])[:limit]


def headline(name, syms, affected=None):
    """One plain sentence about the suspect itself (no numbers beyond the most telling one)."""
    keys = {s["key"]: s for s in syms}
    by_key = lambda *ks: next((keys[k] for k in ks if k in keys), None)
    if by_key("metrics.2", "traces.1", "api.0", "logs.0"):
        s = by_key("metrics.2")
        if s:
            return f"{name} is returning errors: its error rate went {s['change']}."
        s = by_key("traces.1")
        if s:
            return f"{name} is returning errors: the share of calls to it that fail went {s['change']}."
        s = by_key("api.0")
        if s:
            return f"{name} is returning errors: {s['after']:.0f} error responses per interval name it as where the failure started."
        return f"{name} is writing far more error log lines than usual."
    if by_key("api.2", "api.1"):
        return f"{name} is serving reduced fallback responses instead of full ones."
    if by_key("metrics.0"):
        s = by_key("metrics.1")
        return f"{name} is using much more CPU than usual and responding slowly" + (f" (response time {s['change']})." if s else ".")
    if by_key("metrics.1"):
        return f"{name} is responding much more slowly than usual (response time {by_key('metrics.1')['change']})."
    if by_key("traces.0"):
        return f"Calls to {name} take much longer than {name} itself reports: look for network delay or queueing in front of it."
    if by_key("logs.1"):
        return f"{name} is logging many more warnings than usual."
    return f"{name} behaves differently from its normal baseline."


def impact(affected):
    if not affected:
        return ""
    n = len(affected)
    return f"{n} service{'s' if n != 1 else ''} that depend on it {'are' if n != 1 else 'is'} affected: {', '.join(affected[:4])}{'...' if n > 4 else ''}."


def errors_observed(inc, names):
    """Errors seen in API response bodies. Uses recorded samples when present, otherwise the per-service origin counts."""
    if inc.get("errors"):
        return [{"origin": e["origin"], "error": e["error"], "path": e["path"], "count": int(e["count"])} for e in inc["errors"]]
    if "api" in missing_of(inc):
        return []
    votes = inc["api"][inc["t0"]:, :, 0].sum(0)
    return [{"origin": names[i], "error": "failure started in this service (no message recorded)", "path": [names[i]], "count": int(votes[i])}
            for i in np.argsort(-votes) if votes[i] > 0][:5]
