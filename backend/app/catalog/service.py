"""
Catalog service: the verified metadata (tables, columns, lineage) and data products.

Everyone with a role can read. Admins and product owners create data products; a product owner
then manages only the products they own (an admin can assign more).
"""

from typing import Callable, Optional

from app.core.audit import no_audit
from app.core.auth import User, can, require
from app.core.database import DuplicateError, atomic
from app.core.errors import BadRequest, Conflict, NotFound
from app.catalog.curation import CurationRepository, shape_summary, table_key
from app.catalog.repository import REFRESH, CatalogRepository


MAX_ASSETS = 500      # single tables per product; more than that = add the whole schema
# The product types of Hardik's onboarding sketch: the medallion layer, or what the product is for.
PRODUCT_TYPES = {"bronze": "Bronze", "silver": "Silver", "gold": "Gold", "analytical": "Analytical",
                 "source_system": "Source system"}


class CatalogService:
    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: CatalogRepository, schedule_exists: Callable[[int], bool], max_schemas: int = 2):
        self.repo = repo
        self.schedule_exists = schedule_exists
        self.max_schemas = max_schemas
        # Called as fn(user, product) after a product is created. The admin module uses it
        # to make a product owner the owner of what they just created.
        self.after_create: list[Callable[[User, dict], None]] = []
        # Returns {product_id: {"product_owner": [person], "data_steward": [person]}} with person = {email, name}.
        # The admin module fills this in (it owns the assignments); without it, nobody is assigned.
        self.people_by_product: Callable[[], dict] = dict
        # {email: display name} of everyone added in the admin pages (to name a table's own owners)
        self.names_by_email: Callable[[], dict] = dict
        # What people wrote in CatOS (descriptions, badges, tags, table owners), added to every table
        self.notes = CurationRepository(repo.db)
        # Called as fn(user, table) for the single-table page (column notes, can_curate...)
        self.on_detail: list[Callable[[User, dict], None]] = []

    # ---------------------------------------------------------------- tables
    def list_tables(self, user: User, search: Optional[str] = None, schedule_id: Optional[int] = None,
                    status: str = "current", limit: int = 1000, offset: int = 0) -> list[dict]:
        require(user, "catalog.view")
        if status not in ("current", "pending"):
            raise BadRequest("status must be 'current' or 'pending'")
        return self._with_people(self.repo.list_tables(status=status, cadence_source_id=schedule_id, search=search,
                                                       limit=limit, offset=offset))

    def get_table(self, user: User, table_id: int) -> dict:
        require(user, "catalog.view")
        table = self.repo.get_table(table_id)
        if not table:
            raise NotFound(f"Table {table_id} not found")
        table = self._with_people([table])[0]
        for hook in self.on_detail:
            hook(user, table)
        return table

    def _with_people(self, tables: list[dict]) -> list[dict]:
        """
        Add each table's tags, data products, domain, owners and stewards.

        Owners and stewards: a table belongs to the data products of its schema; their assigned product
        owners and data stewards are the table's. A product with no owner assigned falls back to the
        owner written on the product itself.

        Domain: the table's own 'domain' tag wins when it names an existing domain (so one schema can
        hold tables from several domains). Otherwise the domain of its data product. A tag that names
        no domain yet is still shown, with id None, so an admin can create that domain.
        """
        if not tables:
            return tables
        products, people = self.repo.memberships(), self.people_by_product()
        tags = self.repo.tags_for([t["id"] for t in tables])
        curated = self.notes.for_tables((t["source_system_id"], t["full_name"]) for t in tables)
        people_names = None
        names = self.repo.list_domain_names()
        paths = _tree(names)["path"]
        by_key = {_key(d["name"]): {"id": d["id"], "name": d["name"], "path": paths[d["id"]]} for d in names}

        def unique(items: list[dict]) -> list[dict]:
            seen, out = set(), []
            for p in items:
                key = (p.get("email") or p.get("name") or "").lower()
                if key and key not in seen:
                    seen.add(key); out.append(p)
            return out

        for t in tables:
            mine = products.of(t["cadence_source_id"], t["source_system_id"], t["full_name"])
            owners, stewards = [], []
            for p in mine:
                assigned = people.get(p["id"], {})
                owners += assigned.get("product_owner") or ([{"email": p["owner"] if "@" in p["owner"] else None,
                                                             "name": p["owner"]}] if p["owner"] else [])
                stewards += assigned.get("data_steward", [])
            t["tags"] = tags.get(t["id"], {})
            t["data_products"] = [{"id": p["id"], "name": p["name"]} for p in mine]
            tag = _domain_tag(t["tags"])
            if tag and _key(tag) in by_key:
                t["domains"] = [{**by_key[_key(tag)], "via": "tag"}]
            elif tag:
                t["domains"] = [{"id": None, "name": tag, "via": "tag", "path": [tag]}]
            else:
                t["domains"] = list({p["domain"]["id"]: {**p["domain"], "via": "product",
                                                         "path": paths.get(p["domain"]["id"], [p["domain"]["name"]])}
                                     for p in mine if p["domain"]}.values())
            shape_summary(t, curated.get((t["source_system_id"], t["full_name"])))
            if t["table_owners"] and people_names is None:
                people_names = {k.lower(): v for k, v in (self.names_by_email() or {}).items()}
            named = [{"email": e, "name": (people_names or {}).get(e.lower()) or e, "via": "table"}
                     for e in t["table_owners"]]
            t["owners"], t["stewards"] = unique(named + owners), unique(stewards)
        return tables

    def lineage(self, user: User, limit: int = 1000, offset: int = 0) -> list[dict]:
        require(user, "catalog.view")
        return self.repo.list_lineage(limit=limit, offset=offset)

    # -------------------------------------------------------- data products
    def list_products(self, user: User) -> list[dict]:
        require(user, "catalog.view")
        tree = _tree(self.repo.list_domain_names())    # one light query (id, name, parent), not every domain's products
        return [self._shape_product(user, p, tree) for p in self.repo.list_products()]

    def product_table_list(self, user: User, product_id: int) -> list[dict]:
        """A product's tables today, light: for the domain tree (line of business > ... > product > tables)."""
        product = self.get_product(user, product_id)
        ids = [s["cadence_source_id"] for s in product["schemas"]]
        singles = [a["table_id"] for a in product["assets"] if a.get("table_id")]
        return [{k: t[k] for k in ("id", "table_name", "full_name", "asset_type", "source_name", "source_type",
                                   "description", "column_count")}
                for t in self.repo.product_tables(ids, singles)]

    def _shape_product(self, user: User, product: dict, tree: Optional[dict] = None) -> dict:
        """What every product payload carries: its domain's place in the hierarchy (line of business first),
        its status (products from before the life cycle count as published) and what the person may do."""
        tree = tree or _tree(self.repo.list_domain_names())
        d = product.get("domain")
        if d and d["id"] in tree["by_id"]:
            chain, cur = [], d["id"]
            while cur is not None and cur in tree["by_id"] and cur not in [x["id"] for x in chain]:
                node = tree["by_id"][cur]
                chain.insert(0, {"id": cur, "name": node["name"], "level": tree["level"][cur]})
                cur = node.get("parent_id")
            product["domain"] = {**d, "level": tree["level"][d["id"]], "path": [x["name"] for x in chain], "chain": chain}
        product["status"] = product.get("status") or "published"
        own = bool(product.get("published_by")) and product.get("published_by") == user.email and "admin" not in user.roles
        return {**product, "can_manage": can(user, "products.manage", [product["id"]]),
                "can_certify": can(user, "products.certify", [product["id"]]),
                "own_review": own}   # this person published it, so someone else certifies it

    def _check_schemas(self, ids: list[int]) -> list[int]:
        ids = list(dict.fromkeys(ids))   # remove duplicates, keep order
        if self.max_schemas and len(ids) > self.max_schemas:
            raise BadRequest(f"A data product can contain at most {self.max_schemas} whole schemas")
        for cid in ids:
            if not self.schedule_exists(cid):
                raise NotFound(f"Scanned schema {cid} not found")
        return ids

    def _check_assets(self, table_ids: list[int]) -> list[dict]:
        """Picked tables/reports (by today's id) -> what's stored: source + full name, which outlive re-scans."""
        found = self.repo.current_tables_by_ids(table_ids)
        missing = [i for i in dict.fromkeys(table_ids) if i not in found]
        if missing:
            raise NotFound(f"Table {missing[0]} isn't in the catalog (it may have been re-scanned). Reload and pick again.")
        if len(found) > MAX_ASSETS:
            raise BadRequest(f"A data product can list at most {MAX_ASSETS} single tables. Add whole schemas instead.")
        return [{"source_system_id": t["source_system_id"], "full_name": t["full_name"],
                 "table_key": table_key((t["source_system_id"], t["full_name"]))} for t in found.values()]

    def _check_markets(self, ids: list[int]) -> list[int]:
        ids = list(dict.fromkeys(ids))
        known = {m["id"] for m in self.repo.list_markets()}
        for mid in ids:
            if mid not in known:
                raise NotFound(f"Region or market {mid} not found")
        return ids

    def _business_fields(self, fields: dict) -> dict:
        """Check and tidy the product's text fields (only those given)."""
        out = {}
        for k, limit in (("name", 100), ("description", 4000), ("owner", 255), ("purpose", 4000), ("used_by", 2000)):
            if k in fields:
                v = fields[k]
                v = v.strip() if isinstance(v, str) else v
                if k == "name" and not v:
                    raise BadRequest("A data product needs a name.")
                if v and len(v) > limit:
                    raise BadRequest(f"The {k.replace('_', ' ')} is too long. Keep it under {limit} characters.")
                out[k] = v or None
        if "refresh" in fields:
            v = fields["refresh"] or None
            if v is not None and v not in REFRESH:
                raise BadRequest("How often it refreshes must be one of: " + ", ".join(REFRESH))
            out["refresh"] = v
        if "product_type" in fields:
            v = fields["product_type"] or None
            if v is not None and v not in PRODUCT_TYPES:
                raise BadRequest("The product type must be one of: " + ", ".join(PRODUCT_TYPES.values()))
            out["product_type"] = v
        return out

    def _check_domain(self, domain_id: Optional[int]) -> Optional[int]:
        if domain_id is not None and not self.repo.domain_exists(domain_id):
            raise NotFound(f"Domain {domain_id} not found")
        return domain_id

    @atomic
    def create_product(self, user: User, name: str, cadence_source_ids: list[int] | None = None,
                       description: Optional[str] = None, owner: Optional[str] = None, table_ids: list[int] | None = None,
                       market_ids: list[int] | None = None, purpose: Optional[str] = None,
                       used_by: Optional[str] = None, refresh: Optional[str] = None,
                       product_type: Optional[str] = None, domain_id: Optional[int] = None) -> dict:
        """A data product: a name and business purpose, its domain and type, owners, what it's made of (whole
        schemas and/or single tables and reports, from any source; at least one), and where it applies.
        It starts as a draft: the owner publishes it once its tables are described, and a steward certifies it."""
        require(user, "products.create")
        ids = self._check_schemas(cadence_source_ids or [])
        assets = self._check_assets(table_ids or [])
        # A new product is a draft: its tables can come in the onboarding flow's second step. It needs at least
        # one before it can be published (see lifecycle.py).
        markets = self._check_markets(market_ids or [])
        domain_id = self._check_domain(domain_id)
        f = self._business_fields({"name": name, "description": description, "owner": owner, "purpose": purpose,
                                   "used_by": used_by, "refresh": refresh, "product_type": product_type})
        try:
            product = self.repo.create_product(f["name"], f["description"], f["owner"] or user.display_name or user.email,
                                               ids, assets, markets, f["purpose"], f["used_by"], f["refresh"], user.email,
                                               product_type=f["product_type"], domain_id=domain_id, status="draft")
        except DuplicateError as exc:
            raise Conflict(f"A data product named '{name.strip()}' already exists") from exc
        for hook in self.after_create:
            hook(user, product)
        self.audit(user, "product.create", "product", product["id"], product["name"],
                   {"schemas": ids, "tables": [a["full_name"] for a in assets], "markets": markets,
                    "refresh": f["refresh"], "product_type": f["product_type"], "domain_id": domain_id})
        return self._shape_product(user, self.repo.get_product(product["id"]))

    @atomic
    def update_product(self, user: User, product_id: int, **fields) -> dict:
        """Only the fields given change. Lists (cadence_source_ids, table_ids, market_ids) replace what's there."""
        before = self.repo.get_product(product_id)
        if not before:
            raise NotFound(f"Data product {product_id} not found")
        require(user, "products.manage", [product_id])
        ids = self._check_schemas(fields["cadence_source_ids"]) if fields.get("cadence_source_ids") is not None else None
        assets = self._check_assets(fields["table_ids"]) if fields.get("table_ids") is not None else None
        markets = self._check_markets(fields["market_ids"]) if fields.get("market_ids") is not None else None
        schemas_after = ids if ids is not None else [x["cadence_source_id"] for x in before["schemas"]]
        assets_after = assets if assets is not None else before["assets"]
        if not schemas_after and not assets_after and (before.get("status") or "published") != "draft":
            raise BadRequest("A published data product must keep at least one table, report or schema. "
                             "Withdraw it to draft first to empty it.")
        text = self._business_fields({k: v for k, v in fields.items() if k in self.repo.PRODUCT_FIELDS})
        domain = (self._check_domain(fields.get("domain_id")),) if "domain_id" in fields else None
        try:
            updated = self.repo.update_product(product_id, text, ids, assets, markets, user.email, domain=domain)
        except DuplicateError as exc:
            raise Conflict(f"A data product named '{fields.get('name')}' already exists") from exc
        changed = {k: v for k, v in text.items() if before.get(k) != v}
        if domain is not None and domain[0] != (before.get("domain") or {}).get("id"):
            changed["domain_id"] = domain[0]
        if ids is not None and ids != [x["cadence_source_id"] for x in before["schemas"]]:
            changed["schemas"] = ids
        if assets is not None and {a["full_name"] for a in assets} != {a["full_name"] for a in before["assets"]}:
            changed["tables"] = sorted(a["full_name"] for a in assets)
        if markets is not None and set(markets) != {m["id"] for m in before["regions"] + before["markets"]}:
            changed["markets"] = markets
        # A certified product whose contents change goes back to the steward: what was certified isn't what's there.
        if (before.get("status") == "certified" and ("schemas" in changed or "tables" in changed)
                and self.repo.set_lifecycle(product_id, {"status": "published", "review_note":
                                            "Tables changed after certification: review it again.",
                                            "reviewed_by": None, "reviewed_at": None}, expect_status="certified")):
            changed["status"] = "published (tables changed after certification)"
            updated = self.repo.get_product(product_id)
        if changed:
            self.audit(user, "product.update", "product", product_id, updated.get("name"), changed)
        return self._shape_product(user, updated)

    def get_product(self, user: User, product_id: int) -> dict:
        require(user, "catalog.view")
        product = self.repo.get_product(product_id)
        if not product:
            raise NotFound(f"Data product {product_id} not found")
        return self._shape_product(user, product)

    # -------------------------------------------------- regions and markets
    def list_markets(self, user: User) -> dict:
        """{regions: [...], markets: [...]}: the lists admins keep, for pickers and filters."""
        require(user, "catalog.view")
        rows = self.repo.list_markets()
        manage = can(user, "domains.manage")
        return {"regions": [{**m, "can_manage": manage} for m in rows if m["kind"] == "region"],
                "markets": [{**m, "can_manage": manage} for m in rows if m["kind"] == "market"],
                "can_add": manage or can(user, "products.create")}

    def _market_fields(self, kind: Optional[str], name: Optional[str], region_id: Optional[int],
                       current: Optional[dict] = None) -> dict:
        kind = kind or (current or {}).get("kind")
        if kind not in ("region", "market"):
            raise BadRequest("Choose region or market.")
        out: dict = {}
        if name is not None or current is None:
            name = " ".join((name or "").split())
            if not name or len(name) > 100:
                raise BadRequest("Give it a name of 1 to 100 characters.")
            out["name"] = name
        if region_id is not None:
            if kind != "market":
                raise BadRequest("Only a market belongs to a region.")
            region = self.repo.get_market(region_id) if region_id else None
            if region_id and (not region or region["kind"] != "region"):
                raise NotFound(f"Region {region_id} not found")
            out["region_id"] = region_id or None
        return {"kind": kind, **out}

    @atomic
    def create_market(self, user: User, kind: str, name: str, region_id: Optional[int] = None) -> dict:
        """Anyone who creates data products can add a region or market (while creating one, in step 4).
        Renaming and deleting stay with admins. Names are matched ignoring case, so "uae" won't sit next to "UAE"."""
        if not (can(user, "products.create") or can(user, "domains.manage")):
            require(user, "domains.manage")          # raises with the usual message
        f = self._market_fields(kind, name, region_id)
        same = next((m for m in self.repo.list_markets()
                     if m["kind"] == f["kind"] and m["name"].lower() == f["name"].lower()), None)
        if same:
            raise Conflict(f"There's already a {f['kind']} called {same['name']}.")
        try:
            created = self.repo.create_market(f["kind"], f["name"], f.get("region_id"))
        except DuplicateError as exc:
            raise Conflict(f"There's already a {f['kind']} called {f['name']}.") from exc
        self.audit(user, f"{f['kind']}.create", f["kind"], created["id"], created["name"],
                   {"region_id": created["region_id"]} if created["region_id"] else None)
        return created

    @atomic
    def update_market(self, user: User, market_id: int, name: Optional[str] = None,
                      region_id: Optional[int] = None) -> dict:
        require(user, "domains.manage")
        current = self.repo.get_market(market_id)
        if not current:
            raise NotFound(f"Region or market {market_id} not found")
        f = self._market_fields(None, name, region_id, current)
        f.pop("kind")
        if not f:
            return current
        if "name" in f and any(m["id"] != market_id and m["kind"] == current["kind"] and m["name"].lower() == f["name"].lower()
                               for m in self.repo.list_markets()):
            raise Conflict(f"There's already a {current['kind']} called {f['name']}.")
        try:
            updated = self.repo.update_market(market_id, f)
        except DuplicateError as exc:
            raise Conflict(f"There's already a {current['kind']} called {f.get('name')}.") from exc
        self.audit(user, f"{current['kind']}.update", current["kind"], market_id, updated["name"],
                   {k: {"from": current.get(k), "to": v} for k, v in f.items() if current.get(k) != v})
        return updated

    @atomic
    def delete_market(self, user: User, market_id: int) -> None:
        require(user, "domains.manage")
        current = self.repo.get_market(market_id)
        if not current or not self.repo.delete_market(market_id):
            raise NotFound(f"Region or market {market_id} not found")
        self.audit(user, f"{current['kind']}.delete", current["kind"], market_id, current["name"])

    @atomic
    def delete_product(self, user: User, product_id: int) -> None:
        if not self.repo.product_exists(product_id):
            raise NotFound(f"Data product {product_id} not found")
        require(user, "products.manage", [product_id])
        name = (self.repo.get_product(product_id) or {}).get("name")
        self.repo.delete_product(product_id)
        self.audit(user, "product.delete", "product", product_id, name)

    # -------------------------------------------------------------- domains
    # Domains are a line-of-business hierarchy: level 1 is the line of business (Supply), each level below
    # narrows it (Supply > Manufacturing > Waste), up to MAX_DOMAIN_LEVELS deep. Any level can hold data
    # products, and a table's 'domain' tag can name any level. Everyone can read them; only admins change them.
    def list_domains(self, user: User) -> list[dict]:
        """Every domain in tree order (each line of business, then the levels under it), with its level,
        its path from the top, and how many verified tables land in it and in everything under it."""
        require(user, "catalog.view")
        manage = can(user, "domains.manage")
        domains = self.repo.list_domains()
        counts = self._tables_per_domain(domains)["ids"]
        tree = _tree(domains)
        out = []
        for did in tree["order"]:
            d = tree["by_id"][did]
            below = tree["below"][did]
            out.append({**d, "level": tree["level"][did], "path": tree["path"][did],
                        "table_count": counts.get(did, 0),
                        "total_table_count": counts.get(did, 0) + sum(counts.get(x, 0) for x in below),
                        "child_count": sum(1 for x in domains if x["parent_id"] == did), "can_manage": manage})
        return out

    def _counted(self, domain: dict, user: User) -> dict:
        return next(d for d in self.list_domains(user) if d["id"] == domain["id"])

    def _check_parent(self, parent_id: Optional[int], domain_id: Optional[int] = None) -> None:
        """The parent must exist, must not be the domain itself or anything under it, and the result must
        stay within MAX_DOMAIN_LEVELS."""
        if parent_id is None:
            return
        tree = _tree(self.repo.list_domains())
        if parent_id not in tree["by_id"]:
            raise NotFound(f"Domain {parent_id} not found")
        if domain_id is not None and (parent_id == domain_id or parent_id in tree["below"][domain_id]):
            raise Conflict("A domain can't sit under itself or under one of its own levels")
        # how many levels hang under the domain being moved (0 for a new one, or one with nothing under it)
        depth_below = 0 if domain_id is None else \
            max((tree["level"][x] for x in tree["below"][domain_id]), default=tree["level"][domain_id]) - tree["level"][domain_id]
        if tree["level"][parent_id] + 1 + depth_below > MAX_DOMAIN_LEVELS:
            raise Conflict(f"Domains go at most {MAX_DOMAIN_LEVELS} levels deep")

    def domain_tags(self, user: User) -> list[dict]:
        """'domain' tag values found on verified tables, with how many tables carry each and the domain they match."""
        require(user, "catalog.view")
        counts = self._tables_per_domain(self.repo.list_domains())
        return [{"value": v, "table_count": n, "domain_id": counts["match"].get(_key(v))}
                for v, n in sorted(counts["tags"].items(), key=lambda kv: (-kv[1], kv[0].lower()))]

    def _tables_per_domain(self, domains: list[dict]) -> dict:
        by_key = {_key(d["name"]): d["id"] for d in domains}
        product_domain = {p["id"]: d["id"] for d in domains for p in d["products"]}
        products = self.repo.memberships()
        ids: dict[int, int] = {}
        tags: dict[str, int] = {}
        seen: set = set()
        for row in self.repo.domain_inputs():
            if row["id"] in seen:       # a table tagged both 'domain' and 'Domain' counts once (first tag wins)
                continue
            seen.add(row["id"])
            tag = (row["domain_tag"] or "").strip()
            if tag:
                tags[tag] = tags.get(tag, 0) + 1
            if tag and _key(tag) in by_key:
                hits = {by_key[_key(tag)]}
            elif tag:
                hits = set()
            else:
                hits = {product_domain[p] for p in products.ids(row["cadence_source_id"], row["source_system_id"],
                                                                   row["full_name"]) if p in product_domain}
            for did in hits:
                ids[did] = ids.get(did, 0) + 1
        return {"ids": ids, "tags": tags, "match": by_key}

    def table_groups(self, domains: list[dict]) -> list[dict]:
        """
        Every verified table with just its data products and domain (same rules as the table page:
        its own 'domain' tag wins, else its products' domain). Two queries for the whole catalog, for
        pages that add things up per product or domain without needing each table's details.
        `domains` = list_domains() (each with its products).
        """
        by_key = {_key(d["name"]): d["id"] for d in domains}
        product_domain = {p["id"]: d["id"] for d in domains for p in d["products"]}
        products = self.repo.memberships()
        out, seen = [], set()
        for row in self.repo.domain_inputs():
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            pids = products.ids(row["cadence_source_id"], row["source_system_id"], row["full_name"])
            tag = (row["domain_tag"] or "").strip()
            if tag:
                dids = [by_key[_key(tag)]] if _key(tag) in by_key else []
            else:
                dids = sorted({product_domain[p] for p in pids if p in product_domain})
            out.append({"id": row["id"], "source_system_id": row["source_system_id"], "full_name": row["full_name"],
                        "table_name": row["table_name"], "product_ids": pids, "domain_ids": dids})
        return out

    def _check_products(self, ids: list[int]) -> list[int]:
        ids = list(dict.fromkeys(ids))
        for pid in ids:
            if not self.repo.product_exists(pid):
                raise NotFound(f"Data product {pid} not found")
        return ids

    @atomic
    def create_domain(self, user: User, name: str, data_product_ids: list[int],
                      description: Optional[str] = None, owner: Optional[str] = None,
                      parent_id: Optional[int] = None) -> dict:
        require(user, "domains.manage")
        ids = self._check_products(data_product_ids)
        self._check_parent(parent_id)
        try:
            created = self._counted(self.repo.create_domain(name.strip(), description, owner, ids, parent_id), user)
        except DuplicateError as exc:
            raise Conflict(f"A domain named '{name}' already exists") from exc
        self.audit(user, "domain.create", "domain", created["id"], created["name"],
                   {"parent_id": parent_id, "products": ids})
        return created

    @atomic
    def update_domain(self, user: User, domain_id: int, **fields) -> dict:
        require(user, "domains.manage")
        if not self.repo.domain_exists(domain_id):
            raise NotFound(f"Domain {domain_id} not found")
        if fields.get("data_product_ids") is not None:
            fields["data_product_ids"] = self._check_products(fields["data_product_ids"])
        if fields.get("name") is not None:
            fields["name"] = fields["name"].strip()
        if fields.get("parent_id") is not None and not fields.get("clear_parent"):
            self._check_parent(fields["parent_id"], domain_id)
        try:
            updated = self._counted(self.repo.update_domain(domain_id, **fields), user)
        except DuplicateError as exc:
            raise Conflict(f"A domain named '{fields.get('name')}' already exists") from exc
        self.audit(user, "domain.update", "domain", domain_id, updated["name"],
                   {k: v for k, v in fields.items() if v not in (None, False)})
        return updated

    @atomic
    def delete_domain(self, user: User, domain_id: int) -> None:
        require(user, "domains.manage")
        name = (self.repo.get_domain(domain_id) or {}).get("name")
        if not self.repo.delete_domain(domain_id):
            raise NotFound(f"Domain {domain_id} not found")
        self.audit(user, "domain.delete", "domain", domain_id, name)


MAX_DOMAIN_LEVELS = 6


def _tree(domains: list[dict]) -> dict:
    """Levels, paths and descendants of every domain, and a tree order to list them in
    (each line of business, then its levels depth-first, names A to Z at each level)."""
    by_id = {d["id"]: d for d in domains}
    kids: dict = {}
    for d in domains:
        parent = d["parent_id"] if d["parent_id"] in by_id else None     # a missing parent: treat as top
        kids.setdefault(parent, []).append(d["id"])
    level, path, below, order = {}, {}, {}, []

    def walk(did: int, depth: int, trail: list[str]) -> list[int]:
        level[did], path[did] = depth, trail + [by_id[did]["name"]]
        order.append(did)
        under: list[int] = []
        for k in sorted(kids.get(did, []), key=lambda x: by_id[x]["name"].lower()):
            under += [k] + walk(k, depth + 1, path[did])
        below[did] = under
        return under

    for top in sorted(kids.get(None, []), key=lambda x: by_id[x]["name"].lower()):
        walk(top, 1, [])
    for did in by_id:            # anything unreachable (a loop in old data) still shows, at the top
        if did not in level:
            walk(did, 1, [])
    return {"by_id": by_id, "level": level, "path": path, "below": below, "order": order}


def _key(name: str) -> str:
    """'Master data', 'master_data' and 'MASTER-DATA' all match."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _domain_tag(tags: dict[str, str]) -> str:
    return next((v.strip() for k, v in tags.items() if k.lower() == "domain" and v and v.strip()), "")
