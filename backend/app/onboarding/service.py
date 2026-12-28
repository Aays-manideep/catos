"""
Onboarding service: connecting data.
Sources -> schedules (which schema, how often) -> scans -> review (verify / reject).

Every public method takes the signed-in `user` first and checks permissions before doing anything.
It raises app.core.errors (never HTTP errors), so it can be tested without a web server.
"""

import threading
from datetime import datetime, timezone
from typing import Callable, Optional

from app.core.audit import no_audit
from app.core.auth import User, can, require
from app.core.connectors.base import ConnectorError, NotConfiguredError, NotFoundError, UnsupportedAssetError
from app.core.connectors.registry import UnknownSourceError, available_sources, get_connector
from app.core.database import DuplicateError, atomic
from app.core.errors import BadRequest, Conflict, NotFound, Unavailable, Unprocessable, UpstreamError
from app.onboarding.diff import diff_snapshots
from app.onboarding.repository import OnboardingRepository
from app.onboarding.scanner import ScanError, Scanner
from app.onboarding.scheduler import next_run


def connector_for(source_type: str):
    try:
        return get_connector(source_type)
    except UnknownSourceError as exc:
        raise NotFound(str(exc)) from exc
    except NotConfiguredError as exc:
        raise Unavailable(str(exc)) from exc
    except ImportError as exc:
        raise Unavailable(f"Required package not installed: {exc.name}") from exc


def live(call):
    """Run a call against a real source and turn its errors into app errors."""
    try:
        return call()
    except NotFoundError as exc:
        raise NotFound(str(exc)) from exc
    except UnsupportedAssetError as exc:
        raise Unprocessable(str(exc)) from exc
    except NotConfiguredError as exc:
        raise Unavailable(str(exc)) from exc
    except ConnectorError as exc:
        raise UpstreamError(str(exc)) from exc
    except ImportError as exc:
        raise Unavailable(f"Required package not installed: {exc.name}") from exc


class OnboardingService:
    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: OnboardingRepository, scanner: Scanner):
        self.repo = repo
        self.scanner = scanner
        self.scheduler = None   # set on start-up when SCHEDULER_ENABLED
        # Which data products a schedule belongs to. The catalog module fills this in;
        # without it, stewards (who work per product) simply have no scans to review.
        self.products_for_schedule: Callable[[int], set] = lambda schedule_id: set()

    def _wake(self) -> None:
        if self.scheduler is not None:
            self.scheduler.wake()

    # ------------------------------------------------------------------ sources
    def list_sources(self, user: User) -> list[dict]:
        require(user, "catalog.view")
        return self.repo.list_sources()

    def _source(self, source_id: int) -> dict:
        source = self.repo.get_source(source_id)
        if not source:
            raise NotFound(f"Source {source_id} not found")
        return source

    @atomic
    def create_source(self, user: User, name: str, source_type: str, description: Optional[str] = None,
                      connection_notes: Optional[str] = None) -> dict:
        require(user, "sources.manage")
        if source_type not in available_sources():
            raise BadRequest(f"Unknown source type '{source_type}'. Available: {', '.join(available_sources())}")
        try:
            created = self.repo.create_source(name.strip(), source_type, description, connection_notes)
        except DuplicateError as exc:
            raise Conflict(f"A source named '{name}' already exists") from exc
        self.audit(user, "source.create", "source", created["id"], created["name"], {"type": source_type})
        return created

    @atomic
    def update_source(self, user: User, source_id: int, **fields) -> dict:
        require(user, "sources.manage")
        self._source(source_id)
        if fields.get("name") is not None:
            fields["name"] = fields["name"].strip()
        try:
            updated = self.repo.update_source(source_id, **fields)
        except DuplicateError as exc:
            raise Conflict(f"A source named '{fields.get('name')}' already exists") from exc
        self._wake()   # pausing / resuming a source changes what is due
        self.audit(user, "source.update", "source", source_id, updated.get("name"),
                   {k: v for k, v in fields.items() if v is not None and k != "connection_notes"})
        return updated

    @atomic
    def delete_source(self, user: User, source_id: int) -> None:
        require(user, "sources.manage")
        source = self.repo.get_source(source_id)
        if not self.repo.delete_source(source_id):
            raise NotFound(f"Source {source_id} not found")
        self._wake()
        self.audit(user, "source.delete", "source", source_id, (source or {}).get("name"),
                   {"type": (source or {}).get("source_type")})

    def test_source(self, user: User, source_id: int) -> dict:
        require(user, "sources.manage")
        connector = connector_for(self._source(source_id)["source_type"])
        return live(connector.test_connection)

    def source_containers(self, user: User, source_id: int):
        require(user, "sources.manage")
        connector = connector_for(self._source(source_id)["source_type"])
        return live(connector.list_containers)

    def source_schemas(self, user: User, source_id: int, container: str):
        require(user, "sources.manage")
        connector = connector_for(self._source(source_id)["source_type"])
        return live(lambda: connector.list_schemas(container))

    # ---------------------------------------------------- connector explorer
    def explore(self, user: User, source_type: str, call: Callable):
        """Browse a source type directly (/sources/{type}/...). call(connector) -> result."""
        require(user, "sources.manage")
        connector = connector_for(source_type)
        return live(lambda: call(connector))

    # ---------------------------------------------------------------- schedules
    def list_schedules(self, user: User) -> list[dict]:
        require(user, "catalog.view")
        return [{**c, "is_running": self.scanner.is_running(c["id"])} for c in self.repo.list_cadences()]

    def _schedule(self, schedule_id: int) -> dict:
        schedule = self.repo.get_cadence(schedule_id)
        if not schedule:
            raise NotFound(f"Schedule {schedule_id} not found")
        return schedule

    @atomic
    def create_schedule(self, user: User, source_system_id: int, container: str, schema_name: str,
                        cadence: str = "daily") -> dict:
        require(user, "sources.manage")
        self._source(source_system_id)
        first_run = None if cadence == "manual" else datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            created = self.repo.create_cadence(source_system_id, container, schema_name, cadence, first_run)
        except DuplicateError as exc:
            raise Conflict(f"{container}.{schema_name} is already scheduled for this source") from exc
        self._wake()   # a new automatic schedule runs right away
        self.audit(user, "schedule.create", "schedule", created["id"], f"{container}.{schema_name}",
                   {"source_id": source_system_id, "cadence": cadence})
        return created

    @atomic
    def update_schedule(self, user: User, schedule_id: int, cadence: Optional[str] = None,
                        is_active: Optional[bool] = None) -> dict:
        require(user, "sources.manage")
        current = self._schedule(schedule_id)
        nxt, clear = None, False
        if cadence is not None and cadence != current["cadence"]:
            nxt = next_run(cadence, datetime.now(timezone.utc))
            clear = nxt is None
        updated = self.repo.update_cadence(schedule_id, cadence=cadence, is_active=is_active,
                                           next_run_at=nxt, clear_next_run=clear)
        self._wake()
        self.audit(user, "schedule.update", "schedule", schedule_id,
                   f"{current['container']}.{current['schema_name']}",
                   {k: v for k, v in {"cadence": cadence, "active": is_active}.items() if v is not None})
        return updated

    @atomic
    def delete_schedule(self, user: User, schedule_id: int) -> None:
        require(user, "sources.manage")
        schedule = self.repo.get_cadence(schedule_id)
        if not self.repo.delete_cadence(schedule_id):
            raise NotFound(f"Schedule {schedule_id} not found")
        self._wake()
        self.audit(user, "schedule.delete", "schedule", schedule_id,
                   f"{schedule['container']}.{schedule['schema_name']}" if schedule else None)

    def start_scan(self, user: User, schedule_id: int) -> Callable[[], None]:
        """Checks everything, then returns the job to run in the background."""
        require(user, "sources.manage")
        schedule = self._schedule(schedule_id)
        if self.scanner.is_running(schedule_id):
            raise Conflict("A scan of this schema is already running")
        self.audit(user, "scan.start", "schedule", schedule_id, f"{schedule['container']}.{schedule['schema_name']}")

        def job():
            try:
                self.scanner.scan(schedule_id, trigger_type="manual")
            except ScanError:
                pass   # e.g. started twice; the scan history shows what happened
        return job

    def scan_in_background(self, user: User, schedule_id: int) -> threading.Thread:
        thread = threading.Thread(target=self.start_scan(user, schedule_id), daemon=True)
        thread.start()
        return thread

    # -------------------------------------------------------------------- scans
    def _can_review(self, user: User, run: dict) -> bool:
        return can(user, "scans.verify", self.products_for_schedule(run["cadence_source_id"]))

    def list_scans(self, user: User, limit: int = 50) -> list[dict]:
        require(user, "catalog.view")
        return [{**r, "can_review": self._can_review(user, r)} for r in self.repo.list_runs(limit)]

    def _run(self, run_id: int) -> dict:
        run = self.repo.get_run(run_id)
        if not run:
            raise NotFound(f"Scan {run_id} not found")
        return run

    def scan_changes(self, user: User, run_id: int) -> dict:
        require(user, "catalog.view")
        run = self._run(run_id)
        return {
            "scan": {**run, "can_review": self._can_review(user, run)},
            **diff_snapshots(
                current=self.repo.snapshot(cadence_source_id=run["cadence_source_id"], status="current"),
                pending=self.repo.snapshot(run_id=run_id),
            ),
        }

    @atomic
    def _decide(self, user: User, run_id: int, verb: str, action: Callable[[dict], bool]) -> dict:
        run = self._run(run_id)
        require(user, "scans.verify", self.products_for_schedule(run["cadence_source_id"]))
        if run["review_status"] != "pending":
            raise Conflict(f"Only scans waiting for review can be {verb} (this one is {run['review_status']})")
        if not action(run):   # e.g. a second click arrived first
            raise Conflict(f"This scan was already {self.repo.get_run(run_id)['review_status']}")
        self.audit(user, "scan.verify" if verb == "verified" else "scan.reject", "scan", run_id,
                   f"{run['source_name']}: {run['container']}.{run['schema_name']}",
                   {"schedule_id": run["cadence_source_id"]})
        return self.repo.get_run(run_id)

    def verify_scan(self, user: User, run_id: int) -> dict:
        return self._decide(user, run_id, "verified", lambda run: self.repo.promote_run(run_id, run["cadence_source_id"]))

    def reject_scan(self, user: User, run_id: int) -> dict:
        return self._decide(user, run_id, "rejected", lambda run: self.repo.reject_run(run_id))
