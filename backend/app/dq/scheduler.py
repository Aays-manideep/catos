"""
Runs data quality checks on their schedule, and finishes runs nobody is watching.

Like the scan scheduler, it sleeps until something is due instead of polling, so an App Service on the
free plan can pause between runs. While a DQX run is going it wakes every minute to ask Databricks
whether it's done (scheduled runs have no page open to do that).
"""

import logging
import threading
from datetime import datetime, timezone
from typing import Optional

log = logging.getLogger("dq.scheduler")


class DqScheduler:
    def __init__(self, service, poll_seconds: int = 60, max_sleep_seconds: int = 6 * 3600):
        self.service = service
        self.poll = poll_seconds
        self.max_sleep = max_sleep_seconds
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def tick(self, now: Optional[datetime] = None) -> float:
        """Start what's due, check what's running; returns how long to sleep."""
        now = now or datetime.now(timezone.utc)
        self.service.run_due(now)
        if self.service.finish_running():
            return float(self.poll)
        nxt = self.service.repo.next_schedule_at()
        if not nxt:
            return float(self.max_sleep)
        wait = (datetime.fromisoformat(nxt) - now).total_seconds()
        return float(min(max(wait, self.poll), self.max_sleep))

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                wait = self.tick()
            except Exception:
                log.exception("Data quality scheduler check failed")
                wait = float(self.poll)
            self._wake.wait(wait)
            self._wake.clear()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="dq-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
