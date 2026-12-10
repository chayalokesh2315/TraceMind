"""Suggested first checks, chosen from the symptoms. These are suggestions, not findings."""


def recommendations(name, syms, affected, has_code=False):
    keys = {s["key"] for s in syms}
    out = []
    if keys & {"metrics.2", "traces.1", "api.0", "logs.0"}:
        out += [("Read the error log lines of %s around the first sign." % name, "Its error rate or error responses rose."),
                ("Check that the services %s calls are healthy and that nothing it depends on changed." % name, "Failures can start in a dependency; the ranking found none that look worse than %s." % name),
                ("Look at recent deploys or config changes to %s." % name, "Failures that start suddenly often follow a change.")]
    elif keys & {"api.2", "api.1"}:
        out += [("Check memory use, garbage collection and restarts of %s." % name, "It switched to smaller fallback responses, a common sign of memory pressure or a failing cache."),
                ("Look for a leak: does memory keep growing under constant load?", "Degraded responses appeared after the problem began.")]
    elif "metrics.0" in keys or "metrics.1" in keys:
        out += [("Profile %s for expensive loops, queries or serialisation." % name, "Its CPU time and response time rose together."),
                ("Check CPU limits and throttling, and whether another process shares the machine.", "A saturated CPU slows every request."),
                ("Compare with recent deploys of %s." % name, "A new code path can change CPU use overnight.")]
    elif "traces.0" in keys:
        out += [("Check the network path between the callers and %s: DNS, load balancer, retries and timeouts." % name, "Callers wait much longer than %s reports for itself." % name),
                ("Look for queueing before the request reaches %s (connection pool, thread pool, rate limiter)." % name, "The delay is outside the service's own processing time.")]
    else:
        out += [("Compare the recent metrics of %s with its usual range." % name, "No single measurement moved clearly, so the ranking rests on its neighbours.")]
    if affected:
        out.append(("Do not restart %s before checking %s." % (", ".join(affected[:2]), name), "They only show the effect; fixing %s should clear them." % name))
    out.append(("See the recent changes and findings under Code to check." if has_code else "Scan the service's repository (Code page) to see recent commits and suspicious code.", "Code changes close to the incident are leads, not proof."))
    return [{"step": s, "why": w} for s, w in out]
