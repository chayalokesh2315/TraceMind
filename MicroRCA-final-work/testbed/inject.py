"""Inject or clear a fault on a running testbed service.  python -m testbed.inject cpu payment | python -m testbed.inject clear payment"""
import argparse

from .cluster import _http
from .run_incidents import PARAMS
from .topology import NAMES, PORTS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("fault", choices=list(PARAMS) + ["clear"])
    ap.add_argument("service", choices=NAMES)
    a = ap.parse_args()
    if a.fault == "clear":
        _http(PORTS[a.service], "/fault", {"type": None})
        print(f"cleared {a.service}")
    else:
        v = sum(PARAMS[a.fault]) / 2
        _http(PORTS[a.service], "/fault", {"type": a.fault, "intensity": v})
        print(f"injected {a.fault} (intensity {v:g}) into {a.service}")


if __name__ == "__main__":
    main()
