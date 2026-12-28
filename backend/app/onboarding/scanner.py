"""
The scanning module.

scan(cadence) does, for ONE schema of ONE source:
  1. open a scan_run (status 'running')
  2. use the connector: list tables -> read each table's columns  (+ lineage if supported)
  3. drop any older un-reviewed scan of the same schema
  4. save everything as PENDING (nothing users see changes yet)
  5. compare with the current verified metadata -> count changes
  6. close the run (success / failed) and schedule the next run from its cadence

Verify / reject happen later, from the admin page.
"""

import threading
from datetime import datetime, timezone
from typing import Callable

from app.core.connectors.base import BaseConnector, ConnectorError, UnsupportedAssetError
from app.core.connectors.registry import get_connector
from app.onboarding.diff import diff_snapshots
from app.onboarding.scheduler import next_run


class ScanError(Exception):
    pass


class Scanner:
    def __init__(self, repo, connector_factory: Callable[[str], BaseConnector] = get_connector):
        self.repo = repo
        self.connector_factory = connector_factory
        self._running: set[int] = set()
        self._lock = threading.Lock()

    def is_running(self, cadence_id: int) -> bool:
        return cadence_id in self._running

    def scan(self, cadence_id: int, trigger_type: str = "manual") -> dict:
        cadence = self.repo.get_cadence(cadence_id)
        if cadence is None:
            raise ScanError(f"Schedule {cadence_id} not found")

        with self._lock:  # never scan the same schema twice at the same time
            if cadence_id in self._running:
                raise ScanError("A scan of this schema is already running")
            self._running.add(cadence_id)

        run = self.repo.create_run(cadence_id, trigger_type)
        started = datetime.now(timezone.utc)
        try:
            connector = self.connector_factory(cadence["source_type"])
            tables, notes = self._collect_tables(connector, cadence)
            lineage, lineage_note = self._collect_lineage(connector, cadence)
            lineage, guess_note = self._resolve_guesses(lineage)
            lineage_note = "; ".join(n for n in (lineage_note, guess_note) if n) or None
            if lineage_note:
                notes.append(lineage_note)

            self.repo.supersede_pending(cadence_id)
            self.repo.save_scan_results(cadence, run["id"], tables, lineage)

            changes = diff_snapshots(
                current=self.repo.snapshot(cadence_source_id=cadence_id, status="current"),
                pending=self.repo.snapshot(run_id=run["id"]),
            )
            result = self.repo.finish_run(
                run["id"], "success", review_status="pending",
                tables_found=len(tables), columns_found=sum(len(t["columns"]) for t in tables),
                lineage_found=len(lineage), changes_found=changes["change_count"],
                notes="; ".join(notes) or None,
            )
        except Exception as exc:  # record WHY it failed, readable in the admin page
            result = self.repo.finish_run(run["id"], "failed", error=str(exc)[:1000])
        finally:
            self.repo.mark_cadence_ran(cadence_id, started.isoformat(timespec="seconds"),
                                       next_run(cadence["cadence"], started))
            with self._lock:
                self._running.discard(cadence_id)
        return result

    @staticmethod
    def _collect_tables(connector: BaseConnector, cadence: dict) -> tuple[list[dict], list[str]]:
        tables, unreadable, tag_note = [], [], None
        for asset in connector.list_assets(cadence["container"], cadence["schema_name"]):
            try:
                columns = [c.model_dump() for c in connector.get_columns(asset.id)]
            except UnsupportedAssetError:
                columns = []
                unreadable.append(asset.name)
            tags = {}
            if tag_note is None:         # tags are a bonus: after the first failure, stop asking
                try:
                    tags = connector.get_tags(asset.id)
                except ConnectorError as exc:
                    tag_note = f"Tags skipped: {exc}"
            tables.append({
                "table_name": asset.name, "full_name": asset.id, "asset_type": asset.asset_type.value,
                "format": asset.format, "description": asset.description, "location": asset.location,
                "columns": columns, "tags": tags,
            })
        notes = [f"Columns unavailable for {len(unreadable)} asset(s): {', '.join(unreadable[:5])}"] if unreadable else []
        if tag_note:
            notes.append(tag_note)
        return tables, notes

    def _resolve_guesses(self, edges: list[dict]) -> tuple[list[dict], str | None]:
        """
        A source like "metadata-catalog.*.table_metadata" means "that table in some schema of that database"
        (Power BI can't always say which). Keep it only when exactly one scanned table matches, so lineage
        never points at a guess.
        """
        kept, dropped = [], 0
        for edge in edges:
            parts = edge["source"].split(".")
            if len(parts) != 3 or parts[1] != "*":
                kept.append(edge)
                continue
            matches = self.repo.find_current_tables(container=parts[0], table_name=parts[2])
            if len(matches) == 1:
                kept.append({**edge, "source": matches[0]})
            else:
                dropped += 1
        note = (f"{dropped} source table(s) not linked: no single scanned table matched by name. Scan the source "
                "database too, or use Power BI admin scanning for exact lineage.") if dropped else None
        return kept, note

    @staticmethod
    def _collect_lineage(connector: BaseConnector, cadence: dict) -> tuple[list[dict], str | None]:
        """Lineage is a bonus: if it fails (e.g. no access to system.access) the scan still succeeds."""
        try:
            edges = connector.get_lineage(cadence["container"], cadence["schema_name"])
        except ConnectorError as exc:
            return [], f"Lineage skipped: {exc}"
        return [e.model_dump() for e in edges], None
