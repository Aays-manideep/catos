"""
Audit log: who changed what, and when. Append-only: nothing in the app updates or deletes these rows.

Every module's service has an `audit` attribute. It does nothing until the app starts; then
build_context points it at AuditLog.record, so a service just calls:

    self.audit(user, "table.badge", "table", table_id, "main.sales.orders", {"badge": "certified"})

The details are short JSON for people to read. Keys that look like secrets are dropped, and long
values are cut, so the log never becomes a place where a password or a whole document ends up.
"""

import json
import re
from typing import Any, Optional

from datetime import datetime

from app.core.database import Database, register_tables
from app.core.errors import BadRequest
from app.core.timeutil import utcnow

TABLES = [
    ("audit_log", """
    id          {PK},
    at          {TS} NOT NULL,
    actor       {NAME} NOT NULL,                -- email of the person, or "system" / "schedule"
    action      {CODE} NOT NULL,                -- e.g. table.badge, user.update, scan.verify
    target_type {CODE} NOT NULL,                -- table, column, user, source, schedule, scan, access, dq_rule
    target_id   {NAME},                         -- the id as text (ids of different kinds)
    target_name {FULL},                         -- what it was called then, e.g. catalog.schema.table
    details     {LONG}"""),                     # short JSON: what changed
]
INDEXES = [("ix_audit_at", "audit_log", "at"), ("ix_audit_actor", "audit_log", "actor")]
register_tables(TABLES, INDEXES)

SECRET = re.compile(r"secret|password|passwd|token|credential|private|api_?key", re.I)
MAX_VALUE = 500          # characters kept per value in details
MAX_DETAILS = 4000       # characters kept for the whole details JSON
PAGE_MAX = 500


def no_audit(*_args, **_kwargs) -> None:
    """The default before the app wires the real log in (e.g. a service built on its own in a test)."""


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items() if not SECRET.search(str(k))}
    if isinstance(value, (list, tuple, set)):
        return [_clean(v) for v in list(value)[:50]]
    if isinstance(value, str) and len(value) > MAX_VALUE:
        return value[:MAX_VALUE] + "…"
    return value


class AuditLog:
    def __init__(self, db: Database):
        self.db = db

    def record(self, user, action: str, target_type: str, target_id: Any = None,
               target_name: Optional[str] = None, details: Optional[dict] = None) -> None:
        actor = user if isinstance(user, str) else (getattr(user, "email", None) or "unknown")
        text = json.dumps(_clean(details), default=str, ensure_ascii=False) if details else None
        if text and len(text) > MAX_DETAILS:
            text = json.dumps({"note": "details too long, cut", "start": text[:MAX_DETAILS - 100]}, ensure_ascii=False)
        with self.db.connect() as c:
            c.insert("audit_log", {"at": utcnow(), "actor": actor, "action": action, "target_type": target_type,
                                   "target_id": None if target_id is None else str(target_id),
                                   "target_name": target_name, "details": text})

    def _where(self, actor: Optional[str], action: Optional[str], since: Optional[str],
               until: Optional[str], search: Optional[str]) -> tuple[str, list]:
        sql, params = " WHERE 1 = 1", []
        if actor:
            sql += " AND LOWER(actor) = ?"; params.append(actor.strip().lower())
        if action:   # "table" matches every table.* action
            sql += " AND (action = ? OR action LIKE ?)"; params += [action, action + ".%"]
        for name, value in (("From", since), ("To", until)):     # a typo filtered silently to nothing before
            if value:
                try:
                    datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    raise BadRequest(f"{name} must be a date like 2026-12-22.") from None
        if since:
            sql += " AND at >= ?"; params.append(since)
        if until:
            sql += " AND at < ?"; params.append(until)
        if search:
            like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += " AND (target_name LIKE ? ESCAPE '\\' OR details LIKE ? ESCAPE '\\')"; params += [like, like]
        return sql, params

    def entries(self, actor: Optional[str] = None, action: Optional[str] = None, since: Optional[str] = None,
             until: Optional[str] = None, search: Optional[str] = None,
             limit: int = 100, offset: int = 0) -> dict:
        where, params = self._where(actor, action, since, until, search)
        limit = max(1, min(int(limit), PAGE_MAX))
        with self.db.connect() as c:
            total = c.scalar("SELECT COUNT(*) FROM audit_log" + where, params)
            clause, page = c.page(limit, max(0, int(offset)))
            rows = c.rows("SELECT * FROM audit_log" + where + f" ORDER BY at DESC, id DESC {clause}", params + page)
        for r in rows:
            r["details"] = json.loads(r["details"]) if r["details"] else None
        return {"items": rows, "total": int(total or 0)}

    def actions(self) -> list[str]:
        with self.db.connect() as c:
            return [r["action"] for r in c.rows("SELECT DISTINCT action FROM audit_log ORDER BY action")]

    def actors(self) -> list[str]:
        with self.db.connect() as c:
            return [r["actor"] for r in c.rows("SELECT DISTINCT actor FROM audit_log ORDER BY actor")]
