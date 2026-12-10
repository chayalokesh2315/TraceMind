"""Post-remediation verification from before/after telemetry summaries."""


def verify_recovery(before, after, thresholds=None):
    thresholds = thresholds or {"latency": 0.20, "error_rate": 0.20, "cpu": 0.15}
    comparisons = []
    improved = 0
    for key, max_remaining_ratio in thresholds.items():
        if key not in before or key not in after:
            comparisons.append({"signal": key, "status": "not_available"})
            continue
        b, a = before[key], after[key]
        if not isinstance(b, (int, float)) or not isinstance(a, (int, float)) or b <= 0:
            comparisons.append({"signal": key, "status": "not_comparable"})
            continue
        ratio = a / b
        ok = ratio <= 1 - max_remaining_ratio
        improved += int(ok)
        comparisons.append({"signal": key, "before": b, "after": a, "ratio": round(ratio, 3),
                            "status": "improved" if ok else "not_yet_recovered"})
    available = sum(x["status"] != "not_available" and x["status"] != "not_comparable" for x in comparisons)
    return {"status": "recovered" if available and improved == available else "inconclusive" if not available else "not_recovered",
            "checks": comparisons, "note": "Compare equivalent traffic windows; this heuristic is not a causal proof."}
