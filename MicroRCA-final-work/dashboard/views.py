"""Data for the web pages: overview, incident list/detail, signal series, settings checks, the tool's own event log.
Pure functions over the server state; no HTTP here."""
import time

import numpy as np

from microrca.features import ABS_FLOOR, LAT_CHANNEL, _graph_arg, channel_z, missing_of
from microrca.simulator import ALL_MODALITIES
from microrca.advice import recommendations
from microrca.symptoms import INFO, errors_observed, headline, impact, symptoms
from microrca.semantic_reranker import rerank_candidates

STATUSES = ("open", "acknowledged", "resolved")
VERDICTS = ("correct", "incorrect", "partial")


# ------------------------------------------------------------------ the tool's own event log
def note(state, level, source, message):
    """Record something the tool itself ran into (shown under 'Needs attention' and in the settings log)."""
    log = state.setdefault("log", [])
    if log and log[-1]["source"] == source and log[-1]["message"] == message:
        log[-1]["count"] += 1
        log[-1]["time"] = time.time()
        return
    log.append({"time": time.time(), "level": level, "source": source, "message": message, "count": 1})
    del log[:-200]


def kind_of(inc_id):
    return inc_id.split("-")[0]


def meta(state, inc_id):
    m = state.setdefault("meta", {}).get(inc_id, {})
    f = state.setdefault("feedback", {}).get(inc_id)
    inc = state["incidents"][inc_id]
    return {"kind": kind_of(inc_id), "status": m.get("status", "open"), "note": m.get("note", ""), "time": inc.get("time"),
            "feedback": f}


def set_status(state, inc_id, status, note_text=""):
    if inc_id not in state["incidents"]:
        raise KeyError("unknown incident")
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    state.setdefault("meta", {})[inc_id] = {"status": status, "note": str(note_text)[:500], "updated": time.time()}
    if state.get("store"):
        state["store"].set_meta(inc_id, status, str(note_text)[:500], time.time())


def set_feedback(state, inc_id, verdict, actual=None, comment=""):
    if inc_id not in state["incidents"]:
        raise KeyError("unknown incident")
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
    names = state["incidents"][inc_id]["names"]
    if actual and actual not in names:
        raise ValueError("the service you named is not part of this incident")
    fb = {"verdict": verdict, "actual": actual or None, "comment": str(comment)[:500], "updated": time.time()}
    state.setdefault("feedback", {})[inc_id] = fb
    if state.get("store"):
        state["store"].set_feedback(inc_id, verdict, fb["actual"], fb["comment"], fb["updated"])


# ------------------------------------------------------------------ incident lists and detail
def summary(state, inc_id):
    """Light summary of one incident (cached): top suspect, confidence, fault, status."""
    cache = state.setdefault("summary_cache", {})
    if inc_id not in cache:
        inc, model = state["incidents"][inc_id], state["model"]
        s, _ = model.score(inc)
        base_order = [int(i) for i in np.argsort(-s)]
        names = inc["names"]
        base = [{"service": names[i], "score": float(s[i])} for i in base_order]
        reranked = rerank_candidates(inc, base, s)
        top_name = reranked["ranking"][0]["service"] if reranked.get("ranking") else names[base_order[0]]
        cache[inc_id] = {"top": top_name, "confidence": model.confidence(s)}
    inc = state["incidents"][inc_id]
    return {"id": inc_id, **meta(state, inc_id), **cache[inc_id], "fault": inc["fault"],
            "truth": inc["names"][inc["root"]] if inc.get("root", -1) >= 0 else None,
            "level": next((e["level"] for e in state["events"] if e["incident"] == inc_id), None),
            "via": next((e["via"] for e in state["events"] if e["incident"] == inc_id), None)}


def incident_list(state, kind="auto"):
    ids = [i for i in state["incidents"] if (kind == "all" or (kind == "auto") == i.startswith("auto-"))]
    if kind == "auto":
        return [summary(state, i) for i in reversed(ids)]
    out = []  # recorded and simulated examples: no scoring here, so the list stays fast
    for i in ids:
        inc = state["incidents"][i]
        out.append({"id": i, **meta(state, i), "fault": inc["fault"], "top": None, "confidence": None,
                    "truth": inc["names"][inc["root"]], "level": None, "via": None})
    return out


def detail_extras(state, inc_id, d, drop=()):
    """Everything the investigation page needs beyond the ranking: plain-language summary, symptoms, observed errors."""
    inc, names = state["incidents"][inc_id], state["incidents"][inc_id]["names"]
    top = names.index(d["top"])
    syms = symptoms(inc, top, drop)
    d["symptoms"] = syms
    d["headline"] = headline(d["top"], syms)
    d["impact"] = impact(d["affected"])
    d["recommendations"] = recommendations(d["top"], syms, d["affected"], bool(d.get("code")))
    d["errors_observed"] = errors_observed(inc, names)
    d["meta"] = meta(state, inc_id)
    d["signals_missing"] = sorted(missing_of(inc, drop))
    d["recorded_missing"] = sorted(inc.get("missing", ()))  # signals this incident never had (cannot be turned on)
    d["telemetry_status"] = inc.get("telemetry_status")
    d["telemetry_window"] = inc.get("telemetry_window")
    d["fault_inferred"] = bool(inc.get("fault_inferred"))
    return d


def series(state, inc_id, service, drop=(), points=120):
    """Per-channel series of one service for the signal charts, with the baseline band."""
    inc = state["incidents"][inc_id]
    if service not in inc["names"]:
        raise KeyError("unknown service")
    i, gone, t0 = inc["names"].index(service), missing_of(inc, drop), inc["t0"]
    out = []
    for m in ALL_MODALITIES:
        if m in gone:
            continue
        for c in range(inc[m].shape[2]):
            label, unit, pct = INFO[(m, c)]
            k = 100.0 if pct else 1.0
            x = inc[m][:, i, c] * k
            base = x[:t0]
            step = max(1, len(x) // points)
            z = float(channel_z(inc[m], t0, _graph_arg(m, inc), LAT_CHANNEL.get(m, 0), ABS_FLOOR[m])[i][c])
            out.append({"signal": m, "channel": label, "unit": unit, "values": [round(float(v), 3) for v in x[::step]],
                        "t0": t0 // step, "baseline": [round(float(base.mean()), 3), round(float(base.std()), 3)],
                        "strength": round(z, 1), "unusual": z >= 3})
    return {"service": service, "bucket_s": inc.get("bucket_s"), "channels": out}


# ------------------------------------------------------------------ health: what needs attention, and the setup checklist
def settings_checks(state, host="127.0.0.1"):
    cfg, auth, src, mon, repo = state["cfg"], state["auth"], state["source"], state["monitor"], state["repo"]
    local = host in ("127.0.0.1", "localhost", "::1")
    from dashboard.server import issue_repo  # late import: server imports this module
    checks = []

    def add(key, title, st, detail, fix=""):
        checks.append({"key": key, "title": title, "state": st, "detail": detail, "fix": fix})
    if src is None:
        add("source", "Telemetry source", "off", "No live source is connected, so incidents are not detected automatically.",
            "Start the demo with `python -m testbed.up`, then run the dashboard with `python -m dashboard.server --source testbed --monitor` (or `--source prometheus`).")
    else:
        add("source", "Telemetry source", "ok", f"Reading from {src.kind}.")
    if src is not None and (mon is None or not mon.status()["running"]):
        add("monitor", "Monitoring", "warn", "The monitor is stopped. Faults will not be picked up.", "Press Start on the Home page.")
    elif mon is not None and mon.status()["error"]:
        add("monitor", "Monitoring", "error", f"The monitor cannot read telemetry: {mon.status()['error']}",
            "Check that the telemetry source is running and reachable, then press Start again.")
    elif mon is not None:
        s = mon.status()
        add("monitor", "Monitoring", "ok", f"Checking every {s['interval']:g} s. Current level {s['level']} (alerts at {s['threshold']:g}).")
    else:
        add("monitor", "Monitoring", "off", "Needs a telemetry source.")
    if auth.enabled:
        add("login", "Login", "ok", "A password is required to open the dashboard.")
    else:
        add("login", "Login", "off" if local else "warn", "Anyone who can open this address can read incidents."
            if not local else "Login is off. That is fine on your own machine.", "Set DASHBOARD_PASSWORD before sharing the address.")
    add("history", "Incident history", "ok" if state["store"] else "off",
        "Automatic incidents are saved and survive restarts." if state["store"] else "Automatic incidents are lost when the server restarts.",
        "" if state["store"] else "Set HISTORY_DB, or start the server with `--history data/history.db`.")
    add("webhook", "Alert webhook", "ok" if cfg.get("webhook_token") else "off",
        "POST /api/webhook/alert with 'Authorization: Bearer <token>' starts a diagnosis." if cfg.get("webhook_token") else
        "Other tools (Alertmanager, Grafana) cannot trigger a diagnosis yet.", "" if cfg.get("webhook_token") else "Set WEBHOOK_TOKEN.")
    add("alerts", "Chat alerts", "ok" if cfg.get("alert_url") else "off",
        "Each automatic diagnosis is posted to your chat webhook." if cfg.get("alert_url") else "Diagnoses are shown here only.",
        "" if cfg.get("alert_url") else "Set ALERT_WEBHOOK_URL to a Slack-compatible incoming webhook.")
    ok_issues = bool(cfg.get("github_token") and issue_repo(state))
    add("issues", "GitHub issues", "ok" if ok_issues else "off",
        f"Issues can be created in {issue_repo(state)}." if ok_issues else "Reports cannot be filed as GitHub issues.",
        "" if ok_issues else "Set GITHUB_TOKEN and GITHUB_ISSUE_REPO (owner/name).")
    ai_ready = bool(cfg.get("llm_api_key") or cfg.get("anthropic_key") or cfg.get("llm_provider") == "ollama")
    add("ai", "LLM investigation and recovery", "ok" if ai_ready else "off",
        f"Configured provider: {cfg.get('llm_provider', 'openai')}. Incident context and linked repository evidence are sent only when you request an investigation." if ai_ready
        else "AI recovery planning is disabled.", "" if ai_ready else "Set LLM_PROVIDER and LLM_API_KEY in .env.")
    add("repo", "Repository", "ok" if repo else "off", f"Scanned {repo['src']}." if repo else "No code is linked to incidents yet.",
        "" if repo else "Scan a GitHub repository on the Code page.")
    return checks


def attention(state, host="127.0.0.1"):
    """Things that need a person: failures the tool ran into and setup problems that stop it from doing its job."""
    items, now = [], time.time()
    for c in settings_checks(state, host):
        if c["state"] in ("error", "warn"):
            items.append({"level": c["state"], "title": c["title"], "detail": c["detail"], "fix": c["fix"], "route": "#/settings"})
    for e in reversed(state.get("log", [])[-30:]):
        if e["level"] in ("error", "warn") and now - e["time"] < 1800:
            items.append({"level": e["level"], "title": f"{e['source']} problem" + (f" (x{e['count']})" if e["count"] > 1 else ""),
                          "detail": e["message"], "fix": "", "route": "#/settings"})
    return items[:8]


def overview(state, host="127.0.0.1"):
    auto = incident_list(state, "auto")
    rated = [f for f in state.get("feedback", {}).values()]
    right = sum(f["verdict"] == "correct" for f in rated)
    mon = state["monitor"].status() if state["monitor"] else None
    telemetry = state["source"].status() if state["source"] and hasattr(state["source"], "status") else None
    return {"source": state["source"].kind if state["source"] else None, "telemetry": telemetry, "monitor": mon, "recent": auto[:6],
            "counts": {s: sum(i["status"] == s for i in auto) for s in STATUSES} | {"total": len(auto)},
            "attention": attention(state, host), "recorded": sum(not i.startswith("auto-") for i in state["incidents"]),
            "accuracy": {"rated": len(rated), "correct": right, "partial": sum(f["verdict"] == "partial" for f in rated)},
            "setup_open": sum(c["state"] == "off" for c in settings_checks(state, host))}
