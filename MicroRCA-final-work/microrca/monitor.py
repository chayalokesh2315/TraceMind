"""Background monitor: polls a live source and raises a detection when the anomaly level crosses a threshold."""
import threading, time

from .features import anomaly_level


class Monitor(threading.Thread):
    def __init__(self, source, on_detect, interval=5.0, threshold=1.8, cooldown=60.0, confirm=2, on_error=None):
        super().__init__(daemon=True)
        self.source, self.on_detect = source, on_detect
        self.interval, self.threshold, self.cooldown, self.confirm, self.streak = interval, threshold, cooldown, confirm, 0
        self.stop_flag = threading.Event()
        self.last_alert, self.last_level, self.checks, self.last_error = 0.0, 0.0, 0, None
        self.on_error = on_error

    def check_once(self, force=False):
        inc = self.source.fetch()
        self.last_level, self.checks = anomaly_level(inc), self.checks + 1
        self.streak = self.streak + 1 if self.last_level >= self.threshold else 0  # a one-off spike must not alert
        if force or (self.streak >= self.confirm and time.time() - self.last_alert >= self.cooldown):
            self.last_alert, self.streak = time.time(), 0
            settle = getattr(self.source, "settle_s", 0)
            if settle and not force:  # let evidence from the faulty service accumulate before diagnosing
                self.stop_flag.wait(settle)
                # widen the recent window so the baseline still ends before the fault began
                inc = self.source.fetch(recent_s=self.source.recent_s + settle)
                self.last_level = max(self.last_level, anomaly_level(inc))
            return self.on_detect(inc, self.last_level)

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.check_once()
                self.last_error = None
            except Exception as e:  # keep monitoring; surface the problem in /api/status
                if str(e) != self.last_error and self.on_error:
                    self.on_error(str(e))
                self.last_error = str(e)
            self.stop_flag.wait(self.interval)

    def stop(self):
        self.stop_flag.set()

    def status(self):
        return {"running": self.is_alive() and not self.stop_flag.is_set(), "interval": self.interval,
                "threshold": self.threshold, "level": round(self.last_level, 2), "checks": self.checks,
                "error": self.last_error}
