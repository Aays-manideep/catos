"""
Cadence = how often a schema is scanned. The scheduler is a small background
thread inside the backend that runs due scans.

It does NOT poll the database every few seconds. It asks once "when is the next
scan due?", sleeps until then, runs what is due, and repeats. When someone adds
or changes a schedule in the admin page, the controller calls wake() so the new
timing is picked up straight away.

Why: Azure SQL serverless pauses after an hour without queries and costs nothing
while paused. Polling every 30 seconds would keep it awake (and use up the free
allowance); sleeping until the next due scan lets it pause between scans.

No extra library needed. In production this could become a Databricks job or
an Azure Function timer; the cadence data in the database stays the same.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

log = logging.getLogger("scheduler")

CADENCES: dict[str, Optional[timedelta]] = {
    "manual": None,                     # only when someone clicks "Scan now"
    "hourly": timedelta(hours=1),
    "every_6_hours": timedelta(hours=6),
    "daily": timedelta(days=1),
    "weekly": timedelta(weeks=1),
}


def next_run(cadence: str, after: datetime) -> Optional[str]:
    step = CADENCES[cadence]
    return None if step is None else (after + step).isoformat(timespec="seconds")


class CadenceScheduler:
    def __init__(self, repo, scanner, min_wait_seconds: int = 30, max_sleep_seconds: int = 6 * 3600):
        self.repo = repo
        self.scanner = scanner
        self.min_wait = min_wait_seconds    # never check more often than this
        self.max_sleep = max_sleep_seconds  # never sleep longer than this (a safety net)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def tick(self, now: Optional[datetime] = None) -> list[int]:
        """Run every due scan once. Returns the scanned cadence ids (handy for tests)."""
        now = now or datetime.now(timezone.utc)
        ran = []
        for cadence in self.repo.due_cadences(now.isoformat(timespec="seconds")):
            try:
                self.scanner.scan(cadence["id"], trigger_type="schedule")
                ran.append(cadence["id"])
            except Exception:  # one broken schema must not stop the others
                log.exception("Scheduled scan failed for cadence %s", cadence["id"])
        return ran

    def seconds_until_next(self, now: Optional[datetime] = None) -> float:
        """How long to sleep: until the next due scan, kept between min_wait and max_sleep."""
        now = now or datetime.now(timezone.utc)
        due = self.repo.next_due_at()
        if due is None:
            return float(self.max_sleep)
        wait = (datetime.fromisoformat(due) - now).total_seconds()
        # min_wait also stops a tight loop if a due scan can't start (e.g. it's already running)
        return float(min(max(wait, self.min_wait), self.max_sleep))

    def wake(self) -> None:
        """A schedule changed: re-check now instead of finishing the current sleep."""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
                wait = self.seconds_until_next()
            except Exception:  # e.g. database briefly unreachable: try again later
                log.exception("Scheduler check failed")
                wait = float(self.min_wait)
            log.info("Next scheduler check in %.0f seconds", wait)
            self._wake.wait(wait)
            self._wake.clear()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="cadence-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
