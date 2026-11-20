"""Opt-in latest-window review worker; no automatic dashboard activation."""
import copy
import math
import threading
import time


class ReviewScheduler:
    """One active job, one replaceable pending job; expired evidence is skipped.

    The callback must enforce its own backend timeout. A running callback cannot
    be forcibly cancelled; close() reports whether it actually stopped.
    """

    def __init__(self, review, max_age_s=15, clock=time.monotonic):
        if not math.isfinite(max_age_s) or max_age_s <= 0:
            raise ValueError("max_age_s must be finite and positive")
        self.review, self.max_age_s, self.clock = review, max_age_s, clock
        self.condition = threading.Condition()
        self.pending = None
        self.closed = False
        self.metrics = dict(submitted=0, replaced=0, expired=0, completed=0,
                            failed=0, active=False, service_s=None, result=None,
                            error=None)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, window, evidence_age_s=0):
        if not math.isfinite(evidence_age_s) or evidence_age_s < 0:
            raise ValueError("Evidence age must be finite and nonnegative")
        payload = copy.deepcopy(window)
        with self.condition:
            if self.closed:
                raise RuntimeError("Scheduler is closed")
            self.metrics['submitted'] += 1
            if self.pending is not None:
                self.metrics['replaced'] += 1
            self.pending = (payload, self.clock(), evidence_age_s)
            self.condition.notify()

    def snapshot(self):
        with self.condition:
            return dict(copy.deepcopy(self.metrics), pending=int(self.pending is not None))

    def close(self, timeout=1):
        with self.condition:
            self.closed = True
            self.pending = None
            self.condition.notify_all()
        self.thread.join(timeout)
        return not self.thread.is_alive()

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.pending is not None)
                if self.closed:
                    return
                window, arrived, age = self.pending
                self.pending = None
                if age + self.clock() - arrived >= self.max_age_s:
                    self.metrics['expired'] += 1
                    continue
                self.metrics.update(active=True, error=None)
            started = self.clock()
            try:
                result = self.review(window)
                with self.condition:
                    # Result remains historical; never label it a current reading.
                    self.metrics.update(result=dict(window=window, output=result,
                        evidence_age_s=age + self.clock() - arrived))
                    self.metrics['completed'] += 1
            except Exception as error:
                with self.condition:
                    self.metrics.update(error=str(error), result=None)
                    self.metrics['failed'] += 1
            finally:
                with self.condition:
                    self.metrics.update(active=False, service_s=self.clock() - started)
