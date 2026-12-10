"""Start the 9 demo services plus steady load and keep them running until Ctrl+C.
Then run the dashboard with  --source testbed --monitor  and inject faults with  python -m testbed.inject."""
import argparse, signal, time

from .cluster import Cluster, LoadGen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rps", type=float, default=8)
    a = ap.parse_args()
    cl, lg = Cluster(), LoadGen(a.rps)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))  # clean shutdown on kill / docker stop
    cl.start()
    lg.start()
    print(f"Testbed running (9 services on ports 18080-18088, {a.rps:g} requests/s). Ctrl+C to stop.", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        lg.stop()
        cl.stop()


if __name__ == "__main__":
    main()
