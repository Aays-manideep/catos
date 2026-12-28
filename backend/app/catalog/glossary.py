"""
The business glossary: what the company's terms mean ("Net sales", "Weeks of cover"), written once and linked to
the columns that hold them. A column then shows two things side by side: its own description (what the field is)
and its glossary term (what the business means by it), as in Hardik's sketch.

  glossary_terms   one row per term: name, definition, optional domain and owner
  column_terms     a column -> the term it holds (one term per column)

Stewards and admins keep the terms (glossary.manage). Linking a column to a term is part of curating that table,
so the same people who may describe the table may link its columns.
"""

from typing import Optional

from app.core import events
from app.core.audit import no_audit
from app.core.auth import User, can, require
from app.core.database import Database, DuplicateError, atomic
from app.core.errors import BadRequest, Conflict, NotFound
from app.core.timeutil import utcnow

MAX_NAME, MAX_DEFINITION = 120, 2000

# the tables are in tables.py (GLOSSARY_TABLES), so they exist before the module starts


def _forget_source(c, source_id: int) -> None:
    c.execute("DELETE FROM column_terms WHERE source_system_id = ?", (source_id,))


events.on("source.deleting", _forget_source)


class GlossaryService:
    audit = staticmethod(no_audit)

    def __init__(self, db: Database, catalog, curation):
        self.db, self.catalog, self.curation = db, catalog, curation
        self.repo = self          # @atomic runs a method in one transaction on self.repo.db

    # ------------------------------------------------------------------ reads
    def terms(self, user: User) -> dict:
        require(user, "catalog.view")
        with self.db.connect() as c:
            rows = c.rows("SELECT t.*, (SELECT COUNT(*) FROM column_terms ct WHERE ct.term_id = t.id) AS column_count "
                          "FROM glossary_terms t ORDER BY t.name_key")
            names = {d["id"]: d["name"] for d in c.rows("SELECT id, name FROM domains")}
        for r in rows:
            r["domain_name"] = names.get(r["domain_id"])
            r.pop("name_key", None)
        return {"terms": rows, "can_edit": can(user, "glossary.manage")}

    def columns_of(self, user: User, term_id: int) -> list[dict]:
        """The columns that hold a term, with their table's id when it's in the catalog."""
        require(user, "catalog.view")
        with self.db.connect() as c:
            if not c.row("SELECT id FROM glossary_terms WHERE id = ?", (term_id,)):
                raise NotFound("There's no such glossary term.")
            rows = c.rows("SELECT source_system_id, table_full_name, column_name FROM column_terms WHERE term_id = ? "
                          "ORDER BY table_full_name, column_name", (term_id,))
        current = self.catalog.repo.current_tables_by_name()
        return [{**r, "table_id": (current.get(r["table_full_name"]) or {}).get("id")} for r in rows]

    def detail(self, user: User, table: dict) -> None:
        """Table page: each column gets its glossary term (or None)."""
        from app.catalog.curation import table_key
        key = table_key((table["source_system_id"], table["full_name"]))
        with self.db.connect() as c:
            rows = c.rows("SELECT ct.column_name, t.id, t.name, t.definition FROM column_terms ct "
                          "JOIN glossary_terms t ON t.id = ct.term_id WHERE ct.table_key = ?", (key,))
        by_col = {r["column_name"]: {"id": r["id"], "name": r["name"], "definition": r["definition"]} for r in rows}
        for col in table.get("columns", []):
            col["term"] = by_col.get(col["column_name"])

    # ------------------------------------------------------------------ terms
    def _clean(self, body: dict, partial: bool) -> dict:
        out = {}
        if "name" in body or not partial:
            name = (body.get("name") or "").strip()
            if not name:
                raise BadRequest("Give the term a name.")
            if len(name) > MAX_NAME:
                raise BadRequest(f"Keep the name under {MAX_NAME} characters.")
            out["name"], out["name_key"] = name, name.lower()
        if "definition" in body or not partial:
            text = (body.get("definition") or "").strip()
            if not text:
                raise BadRequest("Write what the term means.")
            if len(text) > MAX_DEFINITION:
                raise BadRequest(f"Keep the definition under {MAX_DEFINITION} characters.")
            out["definition"] = text
        if "domain_id" in body:
            did = body.get("domain_id")
            if did is not None:
                with self.db.connect() as c:
                    if not c.row("SELECT id FROM domains WHERE id = ?", (did,)):
                        raise BadRequest("That domain doesn't exist.")
            out["domain_id"] = did
        if "owner" in body:
            out["owner"] = (body.get("owner") or "").strip() or None
        return out

    @atomic
    def create(self, user: User, body: dict) -> dict:
        require(user, "glossary.manage")
        fields = self._clean(body, partial=False)
        now = utcnow()
        try:
            with self.db.connect() as c:
                tid = c.insert("glossary_terms", {**fields, "created_by": user.email, "created_at": now})
        except DuplicateError:
            raise Conflict(f"The glossary already has a term called {fields['name']}.") from None
        self.audit(user, "glossary.create", "glossary_term", tid, fields["name"], {"definition": fields["definition"]})
        return self._one(tid)

    @atomic
    def update(self, user: User, term_id: int, body: dict) -> dict:
        require(user, "glossary.manage")
        before = self._one(term_id)
        fields = self._clean(body, partial=True)
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            try:
                with self.db.connect() as c:
                    c.execute(f"UPDATE glossary_terms SET {sets}, updated_by = ?, updated_at = ? WHERE id = ?",
                              (*fields.values(), user.email, utcnow(), term_id))
            except DuplicateError:
                raise Conflict(f"The glossary already has a term called {fields.get('name')}.") from None
            self.audit(user, "glossary.update", "glossary_term", term_id, before["name"],
                       {k: v for k, v in fields.items() if k != "name_key"})
        return self._one(term_id)

    @atomic
    def delete(self, user: User, term_id: int) -> None:
        require(user, "glossary.manage")
        term = self._one(term_id)
        with self.db.connect() as c:
            c.execute("DELETE FROM column_terms WHERE term_id = ?", (term_id,))
            c.execute("DELETE FROM glossary_terms WHERE id = ?", (term_id,))
        self.audit(user, "glossary.delete", "glossary_term", term_id, term["name"], {})

    def _one(self, term_id: int) -> dict:
        with self.db.connect() as c:
            row = c.row("SELECT * FROM glossary_terms WHERE id = ?", (term_id,))
        if not row:
            raise NotFound("There's no such glossary term.")
        row.pop("name_key", None)
        return row

    # ------------------------------------------------------------------ links
    @atomic
    def link(self, user: User, table_id: int, column: str, term_id: Optional[int]) -> dict:
        """Link a column to a term, or unlink it (term_id None). Same people as describing the table."""
        from app.catalog.curation import table_key
        table = self.curation._editable(user, table_id)
        if column not in {c["column_name"] for c in table.get("columns", [])}:
            raise NotFound(f"{table['full_name']} has no column called {column}.")
        key = table_key((table["source_system_id"], table["full_name"]))
        with self.db.connect() as c:
            if term_id is not None and not c.row("SELECT id FROM glossary_terms WHERE id = ?", (term_id,)):
                raise BadRequest("Pick a term from the glossary.")
            c.execute("DELETE FROM column_terms WHERE table_key = ? AND column_name = ?", (key, column))
            if term_id is not None:
                c.insert("column_terms", {"source_system_id": table["source_system_id"], "table_full_name": table["full_name"],
                                          "table_key": key, "column_name": column, "term_id": term_id,
                                          "linked_by": user.email, "linked_at": utcnow()})
        self.audit(user, "column.term", "column", table_id, f"{table['full_name']}.{column}", {"term_id": term_id})
        return self.catalog.get_table(user, table_id)
