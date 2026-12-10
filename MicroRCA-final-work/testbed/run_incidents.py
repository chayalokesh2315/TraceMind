"""Run live fault-injection incidents against the local testbed and save them to data/incidents/."""
import argparse, json, os, random, time
import numpy as np
from .cluster import Cluster, LoadGen
from .collect import build_incident
from .topology import NAMES, TOPOLOGY

PARAMS = {"cpu": (6, 14), "network": (40, 100), "error": (0.4, 0.8), "memory": (300, 900)}


def save(inc, path):
    np.savez_compressed(path, **{k: np.array(json.dumps(v) if k == "errors" else v) for k, v in inc.items()})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--out", default="data/incidents")
    ap.add_argument("--baseline", type=float, default=12)
    ap.add_argument("--fault", type=float, default=12)
    ap.add_argument("--rps", type=float, default=8)
    ap.add_argument("--bucket", type=float, default=0.5)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--subtle-every", type=int, default=0, help="every Nth incident uses a weak fault (0.4x intensity)")
    ap.add_argument("--faults", type=int, default=1, help="simultaneous faults per incident")
    ap.add_argument("--pair", choices=["random", "adjacent"], default="random", help="with --faults 2: second fault on a caller/callee of the first")
    ap.add_argument("--start", type=int, default=0, help="index offset for file names (to run in batches)")
    a = ap.parse_args()
    random.seed(a.seed)
    os.makedirs(a.out, exist_ok=True)
    cl = Cluster(bucket=a.bucket)
    cl.start()
    try:
        faults = ["cpu", "network", "error", "memory"]
        for k in range(a.n):
            root, ftype = random.choice(NAMES), faults[(a.start + k) % 4]
            roots, ftypes = [root], [ftype]
            for _ in range(a.faults - 1):
                nbrs = set(TOPOLOGY[roots[0]]) | {n for n in NAMES if roots[0] in TOPOLOGY[n]}  # callees and callers
                near = [n for n in sorted(nbrs) if n not in roots]
                pool = near if (a.pair == "adjacent" and near) else [n for n in NAMES if n not in roots]
                roots.append(random.choice(pool))
                ftypes.append(random.choice(faults))
            cl.reset()
            lg = LoadGen(a.rps)
            t_start = time.time()
            lg.start()
            time.sleep(a.baseline)
            t_fault = time.time()
            subtle = a.subtle_every and (a.start + k) % a.subtle_every == a.subtle_every - 1
            for r_, f_ in zip(roots, ftypes):
                cl.inject(r_, f_, random.uniform(*PARAMS[f_]) * (0.4 if subtle else 1.0))
            time.sleep(a.fault)
            t_end = time.time()
            lg.stop()
            time.sleep(1.0)
            tele = cl.telemetry()
            for r_ in roots:
                cl.clear(r_)
            inc = build_incident(tele, t_start, t_end, t_fault, roots, ftypes)
            save(inc, os.path.join(a.out, f"incident_{a.start + k:03d}_{'-'.join(roots)}_{'+'.join(ftypes)}{'_subtle' if subtle else ''}.npz"))
            print(f"[{k + 1}/{a.n}] roots={roots} faults={ftypes}", flush=True)
    finally:
        cl.stop()


if __name__ == "__main__":
    main()
