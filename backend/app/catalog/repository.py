"""
Catalog repository: the verified catalog (read side of what onboarding scanned) and data products.

Reads onboarding's tables (catalog depends on onboarding), owns data_products, data_product_schemas,
data_product_assets, markets, domains and domain_products.

Which data products a table is in: those that include its whole schema, plus those that include the table
itself. Every page asks the same question through memberships(), so the answer never differs between pages.
"""

from typing import Any, Optional

import app.catalog.tables  # noqa: F401  (registers this module's tables)
from app.core import events
from app.core.database import Database
from app.core.timeutil import utcnow


def _forget_cadence(c, cadence_id: int) -> None:
    """A schedule is being deleted (onboarding): take it out of every data product."""
    c.execute("DELETE FROM data_product_schemas WHERE cadence_source_id = ?", (cadence_id,))


def _forget_source(c, source_id: int) -> None:
    """A source is being deleted: its tables and reports leave every data product."""
    c.execute("DELETE FROM data_product_assets WHERE source_system_id = ?", (source_id,))


events.on("cadence.deleting", _forget_cadence)
events.on("source.deleting", _forget_source)

REFRESH = ("realtime", "hourly", "daily", "weekly", "monthly", "on_demand")


class Membership:
    """Which data products each table is in. Built once per page from two queries; then of() is a lookup."""

    def __init__(self, by_schema: dict[int, list[dict]], by_table: dict[tuple, list[dict]]):
        self.by_schema, self.by_table = by_schema, by_table

    def of(self, cadence_source_id: Optional[int], source_system_id: Optional[int], full_name: Optional[str]) -> list[dict]:
        out = list(self.by_schema.get(cadence_source_id, []))
        seen = {p["id"] for p in out}
        for p in self.by_table.get((source_system_id, full_name), []):
            if p["id"] not in seen:
                seen.add(p["id"]); out.append(p)
        return out

    def ids(self, cadence_source_id, source_system_id, full_name) -> list[int]:
        return [p["id"] for p in self.of(cadence_source_id, source_system_id, full_name)]


class CatalogRepository:
    def __init__(self, db: Database):
        self.db = db

    def list_tables(self, status: str = "current", cadence_source_id: int | None = None,
                    search: str | None = None, limit: int = 1000, offset: int = 0) -> list[dict]:
        sql = ("SELECT t.*, s.name AS source_name, s.source_type FROM table_metadata t "
               "JOIN source_systems s ON s.id = t.source_system_id WHERE t.status = ?")
        params: list[Any] = [status]
        if cadence_source_id is not None:
            sql += " AND t.cadence_source_id = ?"; params.append(cadence_source_id)
        if search:   # the name, the source's description, and what people wrote in CatOS (description, tags)
            like = f"%{search}%"
            sql += (" AND (t.full_name LIKE ? OR t.description LIKE ?"
                    " OR EXISTS (SELECT 1 FROM table_notes n WHERE n.source_system_id = t.source_system_id"
                    " AND n.table_full_name = t.full_name AND (n.description LIKE ? OR n.badge_note LIKE ?))"
                    " OR EXISTS (SELECT 1 FROM table_labels l WHERE l.source_system_id = t.source_system_id"
                    " AND l.table_full_name = t.full_name AND l.kind = 'tag' AND l.value LIKE ?))")
            params += [like] * 5
        with self.db.connect() as c:
            clause, page = c.page(limit, offset)
            return c.rows(sql + f" ORDER BY t.full_name, t.id {clause}", params + page)

    def tags_for(self, table_ids: list[int]) -> dict[int, dict[str, str]]:
        """{table_id: {tag_key: tag_value}} for exactly these tables, in batches of 500 ids per query
        (SQL Server allows about 2,100 parameters per statement)."""
        ids = list(dict.fromkeys(table_ids))
        out: dict[int, dict[str, str]] = {}
        with self.db.connect() as c:
            for i in range(0, len(ids), 500):
                batch = ids[i:i + 500]
                rows = c.rows("SELECT table_id, tag_key, tag_value FROM tag_metadata WHERE table_id IN "
                              f"({', '.join('?' for _ in batch)})", tuple(batch))
                for r in rows:
                    out.setdefault(r["table_id"], {})[r["tag_key"]] = r["tag_value"] or ""
        return out

    def current_tables_by_name(self) -> dict[str, dict]:
        """full_name -> {id, cadence_source_id} of every verified table. One query, for pages that
        need to look many names up (access requests)."""
        with self.db.connect() as c:
            rows = c.rows("SELECT id, full_name, cadence_source_id, source_system_id FROM table_metadata "
                          "WHERE status = 'current'")
        return {r["full_name"]: r for r in rows}

    def current_schema_of(self) -> dict[int, int]:
        """table id -> its schedule (schema) id, for every verified table. One query."""
        with self.db.connect() as c:
            return {r["id"]: r["cadence_source_id"] for r in
                    c.rows("SELECT id, cadence_source_id FROM table_metadata WHERE status = 'current'")}

    def domain_inputs(self) -> list[dict]:
        """Every verified table's schema and 'domain' tag (if any): enough to work out its domain."""
        with self.db.connect() as c:
            return c.rows("SELECT t.id, t.cadence_source_id, t.source_system_id, t.full_name, t.table_name, "
                          "g.tag_value AS domain_tag FROM table_metadata t "
                          "LEFT JOIN tag_metadata g ON g.table_id = t.id AND LOWER(g.tag_key) = 'domain' "
                          "WHERE t.status = 'current' ORDER BY t.id, g.id")

    def get_table(self, table_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            table = c.row(
                "SELECT t.*, s.name AS source_name, s.source_type FROM table_metadata t "
                "JOIN source_systems s ON s.id = t.source_system_id WHERE t.id = ?", (table_id,))
            if not table:
                return None
            table["columns"] = c.rows(
                "SELECT column_name, data_type, nullable, position, description FROM column_metadata "
                "WHERE table_id = ? ORDER BY position", (table_id,))
            table["lineage"] = c.rows(
                "SELECT source_full_name, target_full_name, source_type, target_type, last_seen FROM lineage_metadata "
                "WHERE status = ? AND (source_full_name = ? OR target_full_name = ?)",
                (table["status"], table["full_name"], table["full_name"]))
            return table

    def list_lineage(self, status: str = "current", limit: int = 1000, offset: int = 0) -> list[dict]:
        with self.db.connect() as c:
            clause, page = c.page(limit, offset)
            return c.rows(
                "SELECT source_full_name, target_full_name, source_type, target_type, last_seen "
                f"FROM lineage_metadata WHERE status = ? ORDER BY target_full_name, source_full_name {clause}",
                [status] + page)

    # ---------------------------------------------------------- data products
    PRODUCT_FIELDS = ("name", "description", "owner", "purpose", "used_by", "refresh", "product_type")
    LIFECYCLE_FIELDS = ("status", "published_at", "published_by", "certified_at", "certified_by",
                        "review_note", "reviewed_by", "reviewed_at")

    def create_product(self, name: str, description: str | None, owner: str | None,
                       cadence_source_ids: list[int], assets: list[dict] | None = None,
                       market_ids: list[int] | None = None, purpose: str | None = None,
                       used_by: str | None = None, refresh: str | None = None, by: str | None = None,
                       product_type: str | None = None, domain_id: int | None = None,
                       status: str = "draft") -> dict:
        now = utcnow()
        with self.db.connect() as c:
            product_id = c.insert("data_products", {"name": name, "description": description, "owner": owner,
                                                    "purpose": purpose, "used_by": used_by, "refresh": refresh,
                                                    "product_type": product_type, "status": status,
                                                    "created_at": now, "updated_at": now})
            if domain_id is not None:
                c.insert("domain_products", {"domain_id": domain_id, "data_product_id": product_id})
            c.insert_many("data_product_schemas", ("data_product_id", "cadence_source_id"),
                          [(product_id, cid) for cid in cadence_source_ids])
            self._set_assets(c, product_id, assets or [], by)
            self._set_markets(c, product_id, market_ids or [])
        return self.get_product(product_id)

    @staticmethod
    def _set_assets(c, product_id: int, assets: list[dict], by: Optional[str]) -> None:
        """Make the product's single tables/reports exactly `assets` ({source_system_id, full_name, table_key})."""
        have = {r["table_key"]: r["id"] for r in
                c.rows("SELECT id, table_key FROM data_product_assets WHERE data_product_id = ?", (product_id,))}
        want = {a["table_key"]: a for a in assets}
        for key, row_id in have.items():
            if key not in want:
                c.execute("DELETE FROM data_product_assets WHERE id = ?", (row_id,))
        now = utcnow()
        c.insert_many("data_product_assets", ("data_product_id", "source_system_id", "table_full_name", "table_key",
                                              "added_by", "added_at"),
                      [(product_id, a["source_system_id"], a["full_name"], k, by, now)
                       for k, a in want.items() if k not in have])

    @staticmethod
    def _set_markets(c, product_id: int, market_ids: list[int]) -> None:
        c.execute("DELETE FROM data_product_markets WHERE data_product_id = ?", (product_id,))
        c.insert_many("data_product_markets", ("data_product_id", "market_id"),
                      [(product_id, m) for m in dict.fromkeys(market_ids)])

    def get_product(self, product_id: int) -> Optional[dict]:
        found = self._load_products([product_id])
        return found[0] if found else None

    def list_products(self) -> list[dict]:
        return self._load_products(None)

    def _load_products(self, ids: Optional[list[int]]) -> list[dict]:
        """Products with their schemas, single tables/reports, regions, markets and domain: five queries
        however many products (one product at a time would be five queries *each*, slow on a far database)."""
        def where(col: str) -> tuple[str, list]:
            if ids is None:
                return "", []
            return f" WHERE {col} IN ({', '.join('?' for _ in ids)})", list(ids)

        with self.db.connect() as c:
            w, p = where("id")
            products = c.rows(f"SELECT * FROM data_products{w} ORDER BY name", p)
            if not products:
                return []
            w, p = where("dps.data_product_id")
            schemas = c.rows(
                "SELECT dps.data_product_id, cs.id AS cadence_source_id, cs.container, cs.schema_name, "
                "s.name AS source_name, s.source_type, "
                "(SELECT COUNT(*) FROM table_metadata t WHERE t.cadence_source_id = cs.id AND t.status = 'current') AS table_count "
                "FROM data_product_schemas dps JOIN cadence_sources cs ON cs.id = dps.cadence_source_id "
                f"JOIN source_systems s ON s.id = cs.source_system_id{w} ORDER BY dps.id", p)
            w, p = where("a.data_product_id")
            assets = c.rows(
                "SELECT a.data_product_id, a.source_system_id, a.table_full_name AS full_name, s.name AS source_name, "
                "s.source_type, t.id AS table_id, t.table_name, t.asset_type, t.cadence_source_id "
                "FROM data_product_assets a JOIN source_systems s ON s.id = a.source_system_id "
                "LEFT JOIN table_metadata t ON t.source_system_id = a.source_system_id "
                f"AND t.full_name = a.table_full_name AND t.status = 'current'{w} ORDER BY a.table_full_name", p)
            w, p = where("pm.data_product_id")
            places = c.rows("SELECT pm.data_product_id, m.id, m.kind, m.name, m.region_id FROM data_product_markets pm "
                            f"JOIN markets m ON m.id = pm.market_id{w} ORDER BY m.name", p)
            w, p = where("dp.data_product_id")
            domains = c.rows("SELECT dp.data_product_id, d.id, d.name FROM domain_products dp "
                             f"JOIN domains d ON d.id = dp.domain_id{w}", p)

        def of(rows: list[dict], pid: int) -> list[dict]:
            return [r for r in rows if r["data_product_id"] == pid]

        for product in products:
            pid = product["id"]
            product["schemas"] = [{k: v for k, v in r.items() if k != "data_product_id"} for r in of(schemas, pid)]
            mine = [{k: v for k, v in r.items() if k != "data_product_id"} for r in of(assets, pid)]
            for a in mine:
                a["table_name"] = a["table_name"] or a["full_name"].split(".")[-1]
                a["missing"] = a["table_id"] is None
            product["assets"] = mine
            in_schemas = {sch["cadence_source_id"] for sch in product["schemas"]}
            extra = sum(1 for a in mine if not a["missing"] and a["cadence_source_id"] not in in_schemas)
            product["table_count"] = sum(sch["table_count"] for sch in product["schemas"]) + extra
            here = of(places, pid)
            product["regions"] = [{"id": m["id"], "name": m["name"]} for m in here if m["kind"] == "region"]
            product["markets"] = [{"id": m["id"], "name": m["name"], "region_id": m["region_id"]}
                                  for m in here if m["kind"] == "market"]
            dom = of(domains, pid)
            product["domain"] = {"id": dom[0]["id"], "name": dom[0]["name"]} if dom else None
        return products

    def update_product(self, product_id: int, fields: dict, cadence_source_ids: list[int] | None = None,
                       assets: list[dict] | None = None, market_ids: list[int] | None = None,
                       by: Optional[str] = None, domain: Optional[tuple] = None) -> Optional[dict]:
        """`fields`: any of PRODUCT_FIELDS (a value of None clears it). The lists, when given, replace what's there.
        `domain`: (domain_id or None,) to move the product to a domain (None = no domain); leave out to keep it."""
        fields = {k: v for k, v in fields.items() if k in self.PRODUCT_FIELDS}
        with self.db.connect() as c:
            if domain is not None:
                c.execute("DELETE FROM domain_products WHERE data_product_id = ?", (product_id,))
                if domain[0] is not None:
                    c.insert("domain_products", {"domain_id": domain[0], "data_product_id": product_id})
            c.execute(f"UPDATE data_products SET {''.join(f'{k} = ?, ' for k in fields)}updated_at = ? WHERE id = ?",
                      (*fields.values(), utcnow(), product_id))
            if cadence_source_ids is not None:
                c.execute("DELETE FROM data_product_schemas WHERE data_product_id = ?", (product_id,))
                c.insert_many("data_product_schemas", ("data_product_id", "cadence_source_id"),
                              [(product_id, cid) for cid in cadence_source_ids])
            if assets is not None:
                self._set_assets(c, product_id, assets, by)
            if market_ids is not None:
                self._set_markets(c, product_id, market_ids)
        return self.get_product(product_id)

    def set_lifecycle(self, product_id: int, fields: dict, expect_status: Optional[str] = None) -> bool:
        """Move a product along draft -> published -> certified. With `expect_status`, only if it's still in that
        status (two people pressing at once: one wins, the other gets False)."""
        fields = {k: v for k, v in fields.items() if k in self.LIFECYCLE_FIELDS}
        sets = ", ".join(f"{k} = ?" for k in fields)
        where, params = "id = ?", [product_id]
        if expect_status is not None:
            where += " AND COALESCE(status, 'published') = ?"
            params.append(expect_status)
        with self.db.connect() as c:
            return c.execute(f"UPDATE data_products SET {sets} WHERE {where}", (*fields.values(), *params)).rowcount > 0

    def mark_existing_published(self) -> int:
        """Products made before the life cycle existed were already in use: they count as published."""
        with self.db.connect() as c:
            return c.execute("UPDATE data_products SET status = 'published' WHERE status IS NULL").rowcount

    def product_tables(self, cadence_source_ids: list[int], table_ids: list[int]) -> list[dict]:
        """Today's tables of a product: every current table of its whole schemas, plus its single tables."""
        conds, params = [], []
        if cadence_source_ids:
            conds.append(f"t.cadence_source_id IN ({', '.join('?' for _ in cadence_source_ids)})")
            params += list(cadence_source_ids)
        if table_ids:
            conds.append(f"t.id IN ({', '.join('?' for _ in table_ids)})")
            params += list(table_ids)
        if not conds:
            return []
        with self.db.connect() as c:
            return c.rows(
                "SELECT t.id, t.source_system_id, t.full_name, t.table_name, t.asset_type, t.description, "
                "t.column_count, s.name AS source_name, s.source_type FROM table_metadata t "
                "JOIN source_systems s ON s.id = t.source_system_id "
                f"WHERE t.status = 'current' AND ({' OR '.join(conds)}) ORDER BY t.full_name", params)

    def delete_product(self, product_id: int) -> bool:
        with self.db.connect() as c:
            events.emit("product.deleting", c, product_id)   # e.g. admin removes owner/steward assignments
            c.execute("DELETE FROM data_product_schemas WHERE data_product_id = ?", (product_id,))
            c.execute("DELETE FROM data_product_assets WHERE data_product_id = ?", (product_id,))
            c.execute("DELETE FROM data_product_markets WHERE data_product_id = ?", (product_id,))
            c.execute("DELETE FROM domain_products WHERE data_product_id = ?", (product_id,))
            return c.execute("DELETE FROM data_products WHERE id = ?", (product_id,)).rowcount > 0

    def products_by_cadence(self) -> dict[int, list[dict]]:
        """Which data products each scanned schema is in: {cadence_source_id: [{id, name, owner, domain}]}."""
        with self.db.connect() as c:
            rows = c.rows("SELECT dps.cadence_source_id AS k, p.id, p.name, p.owner, d.id AS domain_id, d.name AS domain_name "
                          "FROM data_product_schemas dps JOIN data_products p ON p.id = dps.data_product_id "
                          "LEFT JOIN domain_products dp ON dp.data_product_id = p.id LEFT JOIN domains d ON d.id = dp.domain_id "
                          "ORDER BY p.name")
        return _group(rows, lambda r: r["k"])

    def memberships(self) -> Membership:
        """Whole-schema and single-table membership of every product, in two queries."""
        with self.db.connect() as c:
            rows = c.rows("SELECT a.source_system_id, a.table_full_name, p.id, p.name, p.owner, d.id AS domain_id, "
                          "d.name AS domain_name FROM data_product_assets a JOIN data_products p ON p.id = a.data_product_id "
                          "LEFT JOIN domain_products dp ON dp.data_product_id = p.id LEFT JOIN domains d ON d.id = dp.domain_id "
                          "ORDER BY p.name")
        return Membership(self.products_by_cadence(), _group(rows, lambda r: (r["source_system_id"], r["table_full_name"])))

    def current_tables_by_ids(self, ids: list[int]) -> dict[int, dict]:
        """id -> {id, source_system_id, full_name, cadence_source_id} for verified tables among `ids`."""
        out: dict[int, dict] = {}
        ids = list(dict.fromkeys(ids))
        with self.db.connect() as c:
            for i in range(0, len(ids), 500):
                batch = ids[i:i + 500]
                for r in c.rows(f"SELECT id, source_system_id, full_name, cadence_source_id FROM table_metadata "
                                f"WHERE status = 'current' AND id IN ({', '.join('?' for _ in batch)})", batch):
                    out[r["id"]] = r
        return out

    # ------------------------------------------------------- regions, markets
    def list_markets(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows("SELECT m.id, m.kind, m.name, m.region_id, "
                          "(SELECT COUNT(*) FROM data_product_markets pm WHERE pm.market_id = m.id) AS product_count "
                          "FROM markets m ORDER BY m.kind DESC, m.name")

    def get_market(self, market_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row("SELECT * FROM markets WHERE id = ?", (market_id,))

    def create_market(self, kind: str, name: str, region_id: Optional[int]) -> dict:
        with self.db.connect() as c:
            new_id = c.insert("markets", {"kind": kind, "name": name, "region_id": region_id, "created_at": utcnow()})
        return self.get_market(new_id)

    def update_market(self, market_id: int, fields: dict) -> Optional[dict]:
        with self.db.connect() as c:
            c.execute(f"UPDATE markets SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                      (*fields.values(), market_id))
        return self.get_market(market_id)

    def delete_market(self, market_id: int) -> bool:
        """Products lose it; markets in a deleted region keep existing, without a region."""
        with self.db.connect() as c:
            c.execute("DELETE FROM data_product_markets WHERE market_id = ?", (market_id,))
            c.execute("UPDATE markets SET region_id = NULL WHERE region_id = ?", (market_id,))
            return c.execute("DELETE FROM markets WHERE id = ?", (market_id,)).rowcount > 0

    # --------------------------------------------------------------- domains
    def list_domains(self) -> list[dict]:
        with self.db.connect() as c:
            ids = [r["id"] for r in c.rows("SELECT id FROM domains ORDER BY name")]
        return [self.get_domain(i) for i in ids]

    def get_domain(self, domain_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            domain = c.row("SELECT * FROM domains WHERE id = ?", (domain_id,))
            if not domain:
                return None
            pids = [r["data_product_id"] for r in c.rows(
                "SELECT dp.data_product_id FROM domain_products dp JOIN data_products p ON p.id = dp.data_product_id "
                "WHERE dp.domain_id = ? ORDER BY p.name", (domain_id,))]
        products = [self.get_product(pid) for pid in pids]
        domain["products"] = [{"id": p["id"], "name": p["name"], "table_count": p["table_count"]} for p in products if p]
        domain["table_count"] = sum(p["table_count"] for p in domain["products"])
        return domain

    def list_domain_names(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows("SELECT id, name, parent_id FROM domains")

    def domain_exists(self, domain_id: int) -> bool:
        with self.db.connect() as c:
            return bool(c.scalar("SELECT COUNT(*) FROM domains WHERE id = ?", (domain_id,)))

    @staticmethod
    def _put_products(c, domain_id: int, product_ids: list[int]) -> None:
        """This domain holds exactly these products. A product moved here leaves its old domain."""
        c.execute("DELETE FROM domain_products WHERE domain_id = ?", (domain_id,))
        for pid in product_ids:
            c.execute("DELETE FROM domain_products WHERE data_product_id = ?", (pid,))
        c.insert_many("domain_products", ("domain_id", "data_product_id"), [(domain_id, pid) for pid in product_ids])

    def create_domain(self, name: str, description: str | None, owner: str | None, product_ids: list[int],
                      parent_id: Optional[int] = None) -> dict:
        with self.db.connect() as c:
            domain_id = c.insert("domains", {"name": name, "description": description, "owner": owner,
                                             "parent_id": parent_id, "created_at": utcnow()})
            self._put_products(c, domain_id, product_ids)
        return self.get_domain(domain_id)

    def update_domain(self, domain_id: int, name: str | None = None, description: str | None = None,
                      owner: str | None = None, data_product_ids: list[int] | None = None,
                      parent_id: Optional[int] = None, clear_parent: bool = False) -> Optional[dict]:
        fields = {k: v for k, v in {"name": name, "description": description, "owner": owner,
                                    "parent_id": parent_id}.items() if v is not None}
        if clear_parent:
            fields["parent_id"] = None
        with self.db.connect() as c:
            if fields:
                c.execute(f"UPDATE domains SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                          (*fields.values(), domain_id))
            if data_product_ids is not None:
                self._put_products(c, domain_id, data_product_ids)
        return self.get_domain(domain_id)

    def delete_domain(self, domain_id: int) -> bool:
        """The data products stay, without a domain. Levels below move up to this domain's parent."""
        with self.db.connect() as c:
            row = c.row("SELECT parent_id FROM domains WHERE id = ?", (domain_id,))
            if row:
                c.execute("UPDATE domains SET parent_id = ? WHERE parent_id = ?", (row["parent_id"], domain_id))
            c.execute("DELETE FROM domain_products WHERE domain_id = ?", (domain_id,))
            return c.execute("DELETE FROM domains WHERE id = ?", (domain_id,)).rowcount > 0

    def products_for_cadence(self, cadence_source_id: int) -> set:
        """Ids of the data products that include this schedule, or any table in it (steward permissions on scans)."""
        with self.db.connect() as c:
            whole = {r["data_product_id"] for r in c.rows(
                "SELECT data_product_id FROM data_product_schemas WHERE cadence_source_id = ?", (cadence_source_id,))}
            some = {r["data_product_id"] for r in c.rows(
                "SELECT DISTINCT a.data_product_id FROM data_product_assets a JOIN table_metadata t "
                "ON t.source_system_id = a.source_system_id AND t.full_name = a.table_full_name "
                "WHERE t.cadence_source_id = ?", (cadence_source_id,))}
        return whole | some

    def product_exists(self, product_id: int) -> bool:
        with self.db.connect() as c:
            return bool(c.scalar("SELECT COUNT(*) FROM data_products WHERE id = ?", (product_id,)))

    def summary(self) -> dict:
        with self.db.connect() as c:
            return {"data_products": c.scalar("SELECT COUNT(*) FROM data_products"),
                    "domains": c.scalar("SELECT COUNT(*) FROM domains")}


def _group(rows: list[dict], key) -> dict:
    out: dict = {}
    for r in rows:
        domain = {"id": r["domain_id"], "name": r["domain_name"]} if r["domain_id"] else None
        out.setdefault(key(r), []).append({"id": r["id"], "name": r["name"], "owner": r["owner"], "domain": domain})
    return out
