"""
Access requests: someone asks for read or write access to a table or a data product, and says why.
The data product's owners (or an admin) approve or decline it.

CatOS records the decision; it does not change permissions in the source. When a request is
approved, the page shows the GRANT statement to run in the source (Unity Catalog, Snowflake,
SQL Server) so whoever manages that platform can apply it. Granting automatically would need
CatOS to hold admin rights on every platform, which it deliberately doesn't.

Who decides:
  a table          the owners of the data products its schema is in (or an admin)
  a data product   its owners (or an admin)
  a table in no data product: only an admin
"""

from typing import Optional

from app.core.audit import no_audit
from app.core.auth import User, can, require
from app.core.database import Database, atomic
from app.core.errors import Conflict, NotFound
from app.core.timeutil import utcnow

ACCESS = ("read", "write")


class AccessRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, row: dict) -> int:
        with self.db.connect() as c:
            return c.insert("access_requests", {**row, "status": "pending", "created_at": utcnow()})

    def get(self, request_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row("SELECT * FROM access_requests WHERE id = ?", (request_id,))

    def list(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows("SELECT * FROM access_requests ORDER BY created_at DESC, id DESC")

    def pending_for(self, requester: str, target_type: str, key: str) -> Optional[dict]:
        column = "full_name" if target_type == "table" else "data_product_id"
        with self.db.connect() as c:
            return c.row(f"SELECT * FROM access_requests WHERE requester = ? AND target_type = ? AND {column} = ? "
                         "AND status = 'pending'", (requester, target_type, key))

    def decide(self, request_id: int, status: str, by: Optional[str], note: Optional[str]) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE access_requests SET status = ?, decided_by = ?, decision_note = ?, decided_at = ? "
                      "WHERE id = ?", (status, by, note, utcnow(), request_id))


class AccessService:
    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: AccessRepository, catalog):
        self.repo = repo
        self.catalog = catalog          # CatalogService: tables, products and who owns them

    # ---- asking ----
    def request_table(self, user: User, table_id: int, access: str, reason: str) -> dict:
        table = self.catalog.get_table(user, table_id)          # also checks catalog.view
        return self._create(user, {"target_type": "table", "full_name": table["full_name"],
                                   "source_type": table["source_type"], "target_name": table["full_name"]},
                            table["full_name"], access, reason)

    def request_product(self, user: User, product_id: int, access: str, reason: str) -> dict:
        require(user, "catalog.view")
        product = self.catalog.repo.get_product(product_id)
        if not product:
            raise NotFound(f"Data product {product_id} not found")
        return self._create(user, {"target_type": "product", "data_product_id": product_id,
                                   "target_name": product["name"]}, product_id, access, reason)

    def _create(self, user: User, target: dict, key, access: str, reason: str) -> dict:
        if access not in ACCESS:
            raise Conflict("Access must be read or write")
        if not reason or not reason.strip():
            raise Conflict("Say why you need access, so the owner can decide")
        if self.repo.pending_for(user.email, target["target_type"], key):
            raise Conflict("You already asked for this. The request is waiting for a decision.")
        request_id = self.repo.create({**target, "requester": user.email, "access": access, "reason": reason.strip()})
        return self._shape(user, self.repo.get(request_id))

    def withdraw(self, user: User, request_id: int) -> dict:
        row = self._get(request_id)
        if row["requester"] != user.email:
            raise Conflict("Only the person who asked can withdraw a request")
        if row["status"] != "pending":
            raise Conflict(f"This request is already {row['status']}")
        self.repo.decide(request_id, "withdrawn", None, None)
        return self._shape(user, self.repo.get(request_id))

    # ---- deciding ----
    @atomic
    def decide(self, user: User, request_id: int, approve: bool, note: Optional[str] = None) -> dict:
        row = self._get(request_id)
        require(user, "access.decide", self._products(row))
        if row["status"] != "pending":
            raise Conflict(f"This request is already {row['status']}")
        if row["requester"] == user.email and "admin" not in user.roles:
            raise Conflict("You can't approve your own request. Another owner or an admin has to.")
        self.repo.decide(request_id, "approved" if approve else "declined", user.email, (note or "").strip() or None)
        self.audit(user, "access.approve" if approve else "access.decline", "access", request_id, row["target_name"],
                   {"requester": row["requester"], "access": row["access"], "note": (note or "").strip() or None})
        return self._shape(user, self.repo.get(request_id))

    # ---- reading ----
    def list(self, user: User) -> dict:
        """What this person asked for, and what's waiting for their decision (everything, for an admin)."""
        require(user, "catalog.view")
        rows = self.repo.list()
        look = self._lookups()          # three queries for the whole list, not several per request
        mine = [self._shape(user, r, look) for r in rows if r["requester"] == user.email]
        decide = [self._shape(user, r, look) for r in rows
                  if r["requester"] != user.email and can(user, "access.decide", self._products(r, look))]
        return {"mine": mine, "to_decide": decide}

    def pending_count(self, user: User) -> int:
        return sum(1 for r in self.list(user)["to_decide"] if r["status"] == "pending")

    # ---- helpers ----
    def _get(self, request_id: int) -> dict:
        row = self.repo.get(request_id)
        if not row:
            raise NotFound(f"Access request {request_id} not found")
        return row

    def _lookups(self) -> dict:
        """Verified tables by name, and which products each schema is in: what deciding needs to know."""
        return {"tables": self.catalog.repo.current_tables_by_name(), "products": self.catalog.repo.memberships()}

    def _products(self, row: dict, look: Optional[dict] = None) -> set:
        """The data products whose owners decide this request."""
        if row["target_type"] == "product":
            return {row["data_product_id"]}
        look = look or self._lookups()
        table = look["tables"].get(row["full_name"])
        return set(look["products"].ids(table["cadence_source_id"], table["source_system_id"], table["full_name"])) \
            if table else set()

    def _shape(self, user: User, row: dict, look: Optional[dict] = None) -> dict:
        look = look or self._lookups()
        out = {k: row[k] for k in ("id", "requester", "target_type", "target_name", "full_name", "data_product_id",
                                   "access", "reason", "status", "decided_by", "decision_note", "created_at", "decided_at")}
        table = look["tables"].get(row["full_name"]) if row["full_name"] else None
        out["table_id"] = table["id"] if table else None
        out["can_decide"] = row["status"] == "pending" and row["requester"] != user.email \
            and can(user, "access.decide", self._products(row, look))
        out["grant"] = grant_sql(row) if row["status"] == "approved" else None
        return out


def grant_sql(row: dict) -> Optional[str]:
    """The statement to run in the source, for an approved table request. None when we can't say."""
    if row["target_type"] != "table" or not row["full_name"]:
        return None
    who, name, write = row["requester"], row["full_name"], row["access"] == "write"
    parts = name.split(".")
    if row["source_type"] == "unity":
        quoted = ".".join(f"`{p}`" for p in parts)
        return f"GRANT {'SELECT, MODIFY' if write else 'SELECT'} ON TABLE {quoted} TO `{who}`;"
    if row["source_type"] == "snowflake":
        quoted = ".".join(f'"{p}"' for p in parts)
        return f"GRANT {'SELECT, INSERT, UPDATE, DELETE' if write else 'SELECT'} ON TABLE {quoted} TO ROLE <role of {who}>;"
    if row["source_type"] == "sqlserver" and len(parts) == 3:
        return (f"-- in database [{parts[0]}]\nGRANT {'SELECT, INSERT, UPDATE, DELETE' if write else 'SELECT'} "
                f"ON [{parts[1]}].[{parts[2]}] TO [{who}];")
    return None
