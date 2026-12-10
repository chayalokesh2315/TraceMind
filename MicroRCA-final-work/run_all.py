"""One entry point.  python run_all.py [quick|full|ci|dashboard]

quick     tests, simulated benchmark, evaluation on the included live incidents, report, then the dashboard
full      everything in quick, plus generating live incidents (~20 min) and the 5-seed benchmark (~5 min)
ci        tests, simulated benchmark, live evaluation, report (no dashboard)
dashboard just the dashboard
scan      python run_all.py scan <GitHub URL>: bug scan + dashboard with the repo linked
"""
import argparse, glob, os, subprocess, sys, time

PY = sys.executable


def sh(args, label):
    t = time.time()
    print(f"\n=== {label} ===", flush=True)
    if subprocess.run([PY] + args).returncode:
        sys.exit(f"Step failed: {label}")
    print(f"[{label}: {time.time() - t:.0f}s]", flush=True)


def count(d):
    return len(glob.glob(os.path.join(d, "*.npz")))


def ensure_live(d, target, seed, extra=(), topology=None):
    have = count(d)
    if have < target:
        if topology:
            os.environ["TESTBED_TOPOLOGY"] = topology
        sh(["-m", "testbed.run_incidents", "--n", str(target - have), "--start", str(have), "--seed", str(seed + have),
            "--out", d, *extra], f"generate live incidents -> {d} ({have} -> {target})")
        os.environ.pop("TESTBED_TOPOLOGY", None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", default="quick", choices=["quick", "full", "ci", "dashboard", "scan"])
    ap.add_argument("target", nargs="?", help="GitHub URL or local folder (scan mode)")
    ap.add_argument("--no-dashboard", action="store_true")
    ap.add_argument("--port", default="8000")
    ap.add_argument("--source", choices=["none", "testbed", "prometheus", "unified"], default=None,
                    help="live telemetry source for dashboard mode")
    ap.add_argument("--prometheus-config", default=None)
    ap.add_argument("--telemetry-config", default=None)
    ap.add_argument("--monitor", action="store_true", help="start live telemetry monitoring")
    a = ap.parse_args()
    os.makedirs("results", exist_ok=True)
    if a.mode == "scan":
        if not a.target:
            sys.exit("usage: python run_all.py scan <https://github.com/owner/repo>")
        sh(["-m", "microrca.repo_scan", a.target], f"scan {a.target}")
        print(f"\nDashboard with repo linked: http://127.0.0.1:{a.port}   (Ctrl+C to stop)", flush=True)
        try:
            subprocess.run([PY, "-m", "dashboard.server", "--port", a.port, "--repo", a.target])
        except KeyboardInterrupt:
            pass
        return
    if a.mode != "dashboard":
        sh(["-m", "unittest", "discover", "-s", "tests"], "unit tests")
        if a.mode == "full":
            ensure_live("data/incidents", 24, 7)
            ensure_live("data/holdout", 16, 99)
            ensure_live("data/holdout2", 24, 2024)
            ensure_live("data/mesh_single", 20, 31, ["--rps", "5", "--subtle-every", "4"], "mesh")
            ensure_live("data/multi_shop", 16, 41, ["--faults", "2"])
            ensure_live("data/multi_adjacent", 12, 51, ["--faults", "2", "--pair", "adjacent"])
            ensure_live("data/multi_mesh", 12, 61, ["--faults", "2", "--rps", "5"], "mesh")
        sh(["run_multi_seed.py"] if a.mode == "full" else ["run_experiments.py"],
           "simulated benchmark" + (" (5 seeds)" if a.mode == "full" else ""))
        if count("data/incidents") >= 8:
            sh(["-m", "microrca.eval_live", "data/incidents"], "evaluate on live dev incidents")
        if count("data/holdout2") >= 8:
            sh(["-m", "microrca.eval_live", "data/holdout2", "--train-live", "data/incidents", "data/holdout"],
               "evaluate on the fresh held-out live set (data/holdout2)")
        if a.mode == "full":
            multi = [d for d in ("data/mesh_single", "data/multi_shop", "data/multi_adjacent", "data/multi_mesh") if count(d)]
            if multi:
                sh(["-m", "microrca.eval_multi", *multi], "evaluate multi-fault and second-topology incidents")
                sh(["-m", "microrca.calibration", "data/incidents", "data/holdout", "data/holdout2", *multi], "confidence calibration check")
        sh(["-m", "microrca.report"], "build results/REPORT.md")
    if a.mode in ("quick", "full", "dashboard") and not a.no_dashboard:
        print(f"\nDashboard: http://127.0.0.1:{a.port}   (Ctrl+C to stop)", flush=True)
        try:
            dashboard_args = [PY, "-m", "dashboard.server", "--port", a.port]
            if a.source:
                dashboard_args += ["--source", a.source]
            if a.prometheus_config:
                dashboard_args += ["--prometheus-config", a.prometheus_config]
            if a.telemetry_config:
                dashboard_args += ["--telemetry-config", a.telemetry_config]
            if a.monitor:
                dashboard_args.append("--monitor")
            subprocess.run(dashboard_args)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
