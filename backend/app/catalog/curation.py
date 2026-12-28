"""
Curation: what people write in CatOS about a table, on top of what the scan found.

  description     shown instead of the source's description (which is kept and shown as "from the source")
  column notes    the same, per column
  badge           certified (the right table to use) or deprecated (don't; use replaced_by instead)
  tags            simple labels, e.g. "finance", "gold", "pii"
  owners          people named on the table itself (shown before the data product's owners)

Who may edit: admins, the product owners and data stewards of the table's data products
(permission catalog.curate), and anyone named as an owner of the table itself.

Everything is saved by source + full name, so a re-scan never wipes it. Every change goes to the audit log.
"""

import hashlib
import re
from typing import Iterable, Optional

from app.core import events
from app.core.audit import no_audit
from app.core.auth import User, can
from app.core.database import Database, DuplicateError, atomic
from app.core.errors import BadRequest, Conflict, Forbidden, NotFound
from app.core.timeutil import utcnow

BADGES = ("certified", "deprecated")
KINDS = ("tag", "owner")
MAX_DESCRIPTION = 4000
MAX_NOTE = 500
MAX_TAGS = 20
TAG = re.compile(r"^[\w][\w \-./&]{0,49}$", re.UNICODE)
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _forget_source(c, source_id: int) -> None:
    for table in ("table_notes", "column_notes", "table_labels"):
        c.execute(f"DELETE FROM {table} WHERE source_system_id = ?", (source_id,))


events.on("source.deleting", _forget_source)


Key = tuple[int, str]   # (source_system_id, full_name)


def table_key(key: Key) -> str:
    """A short, fixed-length id for (source, full name). Full names can be 1,000 characters, too long for SQL Server
    to index; this hash can be indexed and made unique, so the database itself keeps one row per table."""
    return hashlib.sha256(f"{key[0]}\x1f{key[1]}".encode("utf-8")).hexdigest()


UNIQUE_INDEXES = [
    ("ux_table_notes_key", "table_notes", "table_key"),
    ("ux_column_notes_key", "column_notes", "table_key, column_name"),
    ("ux_table_labels_key", "table_labels", "table_key, kind, value_key"),
]


class CurationRepository:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------ start-up
    def prepare(self) -> None:
        """Fill the keys of rows saved before the keys existed, drop exact duplicates (keeping the newest), then
        make the unique indexes. Safe to run on every start: once done, each step finds nothing to do."""
        with self.db.connect() as c:
            for table in ("table_notes", "column_notes", "table_labels"):
                extra = ", value" if table == "table_labels" else ""
                for r in c.rows(f"SELECT id, source_system_id, table_full_name{extra} FROM {table} "
                                "WHERE table_key IS NULL" + (" OR value_key IS NULL" if extra else "")):
                    sets, params = "table_key = ?", [table_key((r["source_system_id"], r["table_full_name"]))]
                    if extra:
                        sets += ", value_key = ?"; params.append(r["value"].lower())
                    c.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*params, r["id"]))
            for name, table, cols in UNIQUE_INDEXES:
                exists = c.scalar("SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND name = ?" if c.dialect == "sqlite"
                                  else "SELECT COUNT(*) FROM sys.indexes WHERE name = ?", (name,))
                if exists:
                    continue
                c.execute(f"DELETE FROM {table} WHERE id NOT IN (SELECT MAX(id) FROM {table} GROUP BY {cols})")
                c.execute(f"CREATE UNIQUE INDEX {name} ON {table if c.dialect == 'sqlite' else 'dbo.' + table} ({cols})")

    # ---------------------------------------------------------------- reads
    def for_tables(self, keys: Iterable[Key]) -> dict[Key, dict]:
        """{(source, full name): {"note": row or None, "tags": [...], "owners": [...]}} for these tables.
        Looked up by the indexed key, 500 at a time (SQL Server allows about 2,100 parameters per statement)."""
        by_hash = {table_key(k): k for k in set(keys)}
        hashes = sorted(by_hash)
        out: dict[Key, dict] = {}

        def slot(h: str) -> dict:
            return out.setdefault(by_hash[h], {"note": None, "tags": [], "owners": []})

        with self.db.connect() as c:
            for i in range(0, len(hashes), 500):
                batch = hashes[i:i + 500]
                marks = ", ".join("?" for _ in batch)
                for r in c.rows(f"SELECT * FROM table_notes WHERE table_key IN ({marks})", batch):
                    slot(r["table_key"])["note"] = r
                for r in c.rows(f"SELECT table_key, kind, value FROM table_labels WHERE table_key IN ({marks}) "
                                "ORDER BY added_at, id", batch):
                    slot(r["table_key"])["tags" if r["kind"] == "tag" else "owners"].append(r["value"])
        return out

    def note(self, key: Key) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row("SELECT * FROM table_notes WHERE table_key = ?", (table_key(key),))

    def column_notes(self, key: Key) -> dict[str, dict]:
        with self.db.connect() as c:
            rows = c.rows("SELECT column_name, description, updated_by, updated_at FROM column_notes "
                          "WHERE table_key = ?", (table_key(key),))
        return {r["column_name"]: r for r in rows}

    def labels(self, key: Key, kind: str) -> list[str]:
        with self.db.connect() as c:
            return [r["value"] for r in c.rows(
                "SELECT value FROM table_labels WHERE table_key = ? AND kind = ? ORDER BY added_at, id",
                (table_key(key), kind))]

    # --------------------------------------------------------------- writes
    def claim(self, key: Key, expected: Optional[int], by: str) -> int:
        """
        Start a change to this table's details: bump its version and return the new one.
        `expected` = the version the person's page showed. If someone saved in between, the versions differ
        and this raises Conflict, so nobody silently overwrites someone else. Two saves at the very same moment:
        the database lets one through and makes the other wait, then that one finds the new version (UPDATE)
        or the row it was about to create (unique index), and gets the same Conflict.
        """
        h, now = table_key(key), utcnow()
        with self.db.connect() as c:
            row = c.row("SELECT id, version, updated_by, updated_at FROM table_notes WHERE table_key = ?", (h,))
            current = row["version"] if row else 0
            if expected is not None and expected != current:
                raise _changed(row)
            if row:
                cur = c.execute("UPDATE table_notes SET version = version + 1, updated_by = ?, updated_at = ? "
                                "WHERE id = ? AND version = ?", (by, now, row["id"], current))
                if cur.rowcount == 0:
                    raise _changed(c.row("SELECT updated_by, updated_at FROM table_notes WHERE id = ?", (row["id"],)))
            else:
                try:
                    c.insert("table_notes", {"source_system_id": key[0], "table_full_name": key[1], "table_key": h,
                                             "version": 1, "updated_by": by, "updated_at": now})
                except DuplicateError:
                    raise _changed(None) from None
            return current + 1

    def save_note(self, key: Key, fields: dict) -> None:
        """Change fields of the table's note row. Call claim() first in the same transaction: it makes the row."""
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.db.connect() as c:
            c.execute(f"UPDATE table_notes SET {sets} WHERE table_key = ?", (*fields.values(), table_key(key)))

    def save_column(self, key: Key, column: str, description: Optional[str], by: str,
                    expected: Optional[str] = None, check: bool = False) -> None:
        """Set (or clear) a column's description. With check=True, only if it still says `expected`
        (what the person's page showed); otherwise someone else changed it and this raises Conflict."""
        h, now = table_key(key), utcnow()
        with self.db.connect() as c:
            row = c.row("SELECT id, description, updated_by, updated_at FROM column_notes "
                        "WHERE table_key = ? AND column_name = ?", (h, column))
            if check and (row["description"] if row else None) != expected:
                raise _changed(row)
            if row:
                cur = (c.execute("UPDATE column_notes SET description = ?, updated_by = ?, updated_at = ? "
                                 "WHERE id = ? AND description = ?", (description, by, now, row["id"], row["description"]))
                       if description else
                       c.execute("DELETE FROM column_notes WHERE id = ? AND description = ?", (row["id"], row["description"])))
                if cur.rowcount == 0:
                    raise _changed(None)
            elif description:
                try:
                    c.insert("column_notes", {"source_system_id": key[0], "table_full_name": key[1], "table_key": h,
                                              "column_name": column, "description": description,
                                              "updated_by": by, "updated_at": now})
                except DuplicateError:
                    raise _changed(None) from None

    def set_labels(self, key: Key, kind: str, values: list[str], by: str) -> tuple[list[str], list[str]]:
        """Make the table's tags (or owners) exactly `values`. Returns (added, removed)."""
        h = table_key(key)
        with self.db.connect() as c:
            rows = c.rows("SELECT id, value, value_key FROM table_labels WHERE table_key = ? AND kind = ?", (h, kind))
            have = {r["value_key"]: r for r in rows}
            want = {v.lower(): v for v in values}
            removed = [r["value"] for k, r in have.items() if k not in want]
            added = [v for k, v in want.items() if k not in have]
            for k, r in have.items():
                if k not in want:
                    c.execute("DELETE FROM table_labels WHERE id = ?", (r["id"],))
            now = utcnow()
            for v in added:
                c.insert("table_labels", {"source_system_id": key[0], "table_full_name": key[1], "table_key": h,
                                          "kind": kind, "value": v, "value_key": v.lower(), "added_by": by, "added_at": now})
        return added, removed


def _changed(row: Optional[dict]) -> Conflict:
    who = (row or {}).get("updated_by")
    when = (row or {}).get("updated_at")
    by = f" by {who.split('@')[0]}" if who else ""
    at = f" at {when[11:16]} UTC" if when and len(when) >= 16 else ""
    return Conflict(f"Someone else changed this{by}{at} while you were editing, so your change wasn't saved. "
                    "The page now shows their version. Save again to replace it with yours.")


def shape_summary(t: dict, cur: Optional[dict]) -> None:
    """Add a table's curation to a catalog row (cards, search): badge, CatOS description, tags, owners."""
    note = (cur or {}).get("note") or {}
    t["source_description"] = t.get("description")
    if note.get("description"):
        t["description"], t["description_from"] = note["description"], "catos"
    else:
        t["description_from"] = "source" if t.get("description") else None
    t["badge"] = note.get("badge")
    t["badge_note"] = note.get("badge_note")
    t["replaced_by"] = note.get("replaced_by") if note.get("badge") == "deprecated" else None
    t["labels"] = list((cur or {}).get("tags", []))
    t["table_owners"] = list((cur or {}).get("owners", []))


class CurationService:
    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: CurationRepository, catalog):
        self.repo = repo
        self.catalog = catalog          # CatalogService: the table, its products, who may see it

    # ----------------------------------------------------------- who may edit
    def can_curate(self, user: User, table: dict) -> bool:
        if can(user, "catalog.curate", [p["id"] for p in table.get("data_products", [])]):
            return True
        email = (user.email or "").lower() if user and user.roles else ""
        return bool(email) and email in {o.lower() for o in table.get("table_owners", [])}

    def _editable(self, user: User, table_id: int) -> dict:
        table = self.catalog.get_table(user, table_id)       # also checks catalog.view and that it exists
        if not self.can_curate(user, table):
            raise Forbidden("Only this table's owners, its data products' owners and stewards, or an admin can "
                            "edit it.")
        return table

    @staticmethod
    def _key(table: dict) -> Key:
        return table["source_system_id"], table["full_name"]

    # ------------------------------------------------------------------ edits
    @atomic
    def update(self, user: User, table_id: int, changes: dict) -> dict:
        """
        Change any of: description, badge (+ badge_note, replaced_by), tags, owners. Only the keys given.
        `version` (optional) = the version the person's page showed; if someone saved since, nothing is saved
        and they get a Conflict. The changes and their audit entries are saved together, or not at all.
        """
        table = self._editable(user, table_id)
        key, name, now = self._key(table), table["full_name"], utcnow()
        current = self.repo.note(key) or {}

        # 1. work out what actually changes (and check it all) before writing anything
        plan: list[tuple[str, object]] = []
        if "description" in changes:
            text = _text(changes["description"], MAX_DESCRIPTION, "The description")
            if text != current.get("description"):
                plan.append(("description", text))
        if any(k in changes for k in ("badge", "badge_note", "replaced_by")):
            badge = self._badge(table, changes, current)
            if badge:
                plan.append(("badge", badge))
        for kind, field in (("tag", "tags"), ("owner", "owners")):
            if field in changes and changes[field] is not None:
                values = _tags(changes[field]) if kind == "tag" else _emails(changes[field])
                if [v.lower() for v in values] != [v.lower() for v in self.repo.labels(key, kind)]:
                    plan.append((field, values))
        if not plan:
            return self.catalog.get_table(user, table_id)

        # 2. claim the next version (Conflict if someone else saved since the person's page loaded), then write
        self.repo.claim(key, changes.get("version"), user.email)
        for what, value in plan:
            if what == "description":
                self.repo.save_note(key, {"description": value, "description_by": user.email, "description_at": now})
                self.audit(user, "table.describe", "table", table_id, name,
                           {"description": value or "(cleared)", "before": current.get("description")})
            elif what == "badge":
                self.repo.save_note(key, {**value, "badge_by": user.email, "badge_at": now})
                self.audit(user, "table.badge", "table", table_id, name,
                           {"badge": value["badge"] or "(none)", "note": value["badge_note"],
                            "replaced_by": value["replaced_by"], "before": current.get("badge")})
            else:
                added, removed = self.repo.set_labels(key, "tag" if what == "tags" else "owner", value, user.email)
                if added or removed:
                    self.audit(user, f"table.{what}", "table", table_id, name, {"added": added, "removed": removed})
        return self.catalog.get_table(user, table_id)

    def _badge(self, table: dict, changes: dict, current: dict) -> Optional[dict]:
        """The new badge fields, checked; None when they don't change anything."""
        name = table["full_name"]
        badge = changes.get("badge", current.get("badge")) or None
        if badge is not None and badge not in BADGES:
            raise BadRequest("The badge must be certified, deprecated, or none.")
        note = _text(changes.get("badge_note", current.get("badge_note")), MAX_NOTE, "The badge note")
        replaced = (changes.get("replaced_by", current.get("replaced_by")) or "").strip() or None
        if badge != "deprecated":
            replaced = None
        if badge is None:
            note = None
        if replaced:
            if replaced.lower() == name.lower():
                raise BadRequest("A table can't replace itself. Pick a different table.")
            if replaced not in self.catalog.repo.current_tables_by_name():
                raise NotFound(f"There's no table called {replaced} in the catalog.")
        fields = {"badge": badge, "badge_note": note, "replaced_by": replaced}
        return None if all(fields[k] == current.get(k) for k in fields) else fields

    @atomic
    def describe_column(self, user: User, table_id: int, column: str, description: Optional[str],
                        expected: Optional[str] = None, check: bool = False) -> dict:
        """Set a column's description. With check=True, only if it still says `expected` (what the page showed)."""
        table = self._editable(user, table_id)
        if column not in {c["column_name"] for c in table.get("columns", [])}:
            raise NotFound(f"{table['full_name']} has no column called {column}.")
        text = _text(description, MAX_DESCRIPTION, "The description")
        key = self._key(table)
        before = (self.repo.column_notes(key).get(column) or {}).get("description")
        if text != before or check:
            if text != before:
                self.repo.save_column(key, column, text, user.email, expected=(expected or None), check=check)
                self.audit(user, "column.describe", "column", table_id, f"{table['full_name']}.{column}",
                           {"description": text or "(cleared)", "before": before})
            elif check and (expected or None) != before:
                raise _changed(None)
        return self.catalog.get_table(user, table_id)

    # ------------------------------------------------------------------ reads
    def detail(self, user: User, table: dict) -> None:
        """Add who wrote what, column notes and can_curate to a single table (the table page)."""
        key = self._key(table)
        note = self.repo.note(key) or {}
        table["curation"] = {k: note.get(k) for k in ("description_by", "description_at", "badge_by", "badge_at",
                                                      "updated_by", "updated_at")}
        table["curation"]["version"] = note.get("version") or 0
        notes = self.repo.column_notes(key)
        for col in table.get("columns", []):
            col["source_description"] = col.get("description")
            n = notes.get(col["column_name"])
            if n:
                col.update(description=n["description"], description_from="catos",
                           description_by=n["updated_by"], description_at=n["updated_at"])
            else:
                col["description_from"] = "source" if col.get("description") else None
        replaced = table.get("replaced_by")
        if replaced:
            found = self.catalog.repo.current_tables_by_name().get(replaced)
            table["replaced_by_id"] = found["id"] if found else None
        table["can_curate"] = self.can_curate(user, table)


# -------------------------------------------------------------------- checks
def _text(value, limit: int, what: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise BadRequest(f"{what} must be text.")
    value = value.strip()
    if len(value) > limit:
        raise BadRequest(f"{what} is too long ({len(value)} characters). Keep it under {limit}.")
    return value or None


def _tags(values) -> list[str]:
    if not isinstance(values, list):
        raise BadRequest("Tags must be a list.")
    out: dict[str, str] = {}
    for v in values:
        v = " ".join(str(v).split())
        if not v:
            continue
        if not TAG.match(v):
            raise BadRequest(f"'{v[:60]}' isn't a valid tag. Use letters, numbers, spaces, - _ . / & "
                             "and at most 50 characters.")
        out.setdefault(v.lower(), v)
    if len(out) > MAX_TAGS:
        raise BadRequest(f"A table can have at most {MAX_TAGS} tags.")
    return list(out.values())


def _emails(values) -> list[str]:
    if not isinstance(values, list):
        raise BadRequest("Owners must be a list of email addresses.")
    out: dict[str, str] = {}
    for v in values:
        v = str(v).strip().lower()
        if not v:
            continue
        if not EMAIL.match(v) or len(v) > 255:
            raise BadRequest(f"'{v[:60]}' doesn't look like an email address.")
        out.setdefault(v, v)
    if len(out) > MAX_TAGS:
        raise BadRequest(f"A table can have at most {MAX_TAGS} named owners.")
    return list(out.values())
