"""End-to-end demo of automatic diagnosis on the live testbed.

Starts the 9 services and load, runs the dashboard logic with the background monitor, injects a fault, and shows the
automatic diagnosis, the alert message and the GitHub issue (both sent to local mock receivers, not to Slack/GitHub).
Usage: python -m testbed.e2e_demo [--fault cpu|network|error|memory] [--service NAME]
"""
import argparse, random, threading, time

from dashboard.server import make_server, make_state, report_md, start_monitor, stop_monitor
from microrca.sources import TestbedSource
from tests.mocks import Recorder
from testbed.cluster import Cluster, LoadGen
from testbed.run_incidents import PARAMS
from testbed.topology import NAMES


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fault", default="cpu", choices=list(PARAMS))
    ap.add_argument("--service", default=None, choices=NAMES)
    ap.add_argument("--threshold", type=float, default=1.8)
    a = ap.parse_args()
    service = a.service or random.choice(NAMES)
    slack, gh = Recorder(), Recorder({"html_url": "https://github.com/demo/repo/issues/1"})
    cfg = {"alert_url": slack.url + "/hook", "github_repo": "demo/repo", "github_token": "demo-token", "auto_issue": True,
           "github_api": gh.url}
    cluster, lg = Cluster(), LoadGen(8)
    cluster.start()
    try:
        state = make_state("data/does-not-exist", source=TestbedSource(), cfg=cfg)
        srv = make_server(state, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        lg.start()
        print("Warming up for 50 s (normal traffic)...", flush=True)
        time.sleep(50)
        start_monitor(state, threshold=a.threshold)
        for _ in range(4):
            time.sleep(2.5)
            m = state["monitor"].status()
            print(f"  monitor level {m['level']} (alerts at >= {m['threshold']}), alerts so far: {len(state['events'])}", flush=True)
        print(f"\nInjecting {a.fault} fault into '{service}'", flush=True)
        t0 = time.time()
        cluster.inject(service, a.fault, sum(PARAMS[a.fault]) / 2)
        while not state["events"] and time.time() - t0 < 60:
            time.sleep(1)
        stop_monitor(state)
        if not state["events"]:
            print("No automatic diagnosis within 60 s.")
            return
        ev = state["events"][0]
        print(f"\nAUTO DIAGNOSIS after {time.time() - t0:.0f} s: {ev}")
        print(f"Correct service: {ev['top'] == service}")
        print("\nAlert message sent:", slack.calls[0]["body"]["text"] if slack.calls else "none")
        print("Issue created:", ev["issue"])
        print("\n" + report_md(state, ev["incident"]))
    finally:
        lg.stop()
        cluster.stop()
        slack.close()
        gh.close()


if __name__ == "__main__":
    main()
