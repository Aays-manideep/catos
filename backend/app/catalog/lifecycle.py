"""
Onboarding a data product, the way Hardik's sketch draws it:

  onboard   name, domain / subdomain, business description, product type, sources and tables  (the product form)
  tables    each table gets a description, an SLA, data promises and a target % per quality dimension
  profile   DQX profiles each table (on a sample) and suggests checks
  rules     accept suggested checks, add your own
  publish   the owner says it's ready  ->  review  a data steward looks  ->  certify  (or sends it back with a note)

Status: draft -> published -> certified. A steward can send a published product back to draft, or take a
certification away (back to published). Changing a certified product's tables also sends it back to published.

What blocks what (the checklist on the product page):
  publish   the product's details, and every table described (description, SLA, a promise, a target)
  certify   all of that, plus for every table DQX can check: profiled, checks on, a scored run, targets met
Tables DQX can't check (Power BI reports, SQL Server...) skip the quality items: they don't block.

Tables: table_promises (one row per table, by source + full name, so a re-scan never wipes it).
"""

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Optional

from app.core import events
from app.core.audit import no_audit
from app.core.auth import User, can, require
from app.core.database import Database, DuplicateError, atomic
from app.core.errors import BadRequest, Conflict, Forbidden, NotFound
from app.core.timeutil import utcnow
from app.catalog.curation import Key, table_key
from app.catalog.repository import REFRESH

DIMENSIONS = ("completeness", "uniqueness", "validity", "accuracy", "consistency", "timeliness")
MAX_PROMISES = 10
MAX_PROMISE = 200
MAX_SLA_NOTE = 300
MAX_REVIEW_NOTE = 1000
READY_BY = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
STATUSES = ("draft", "published", "certified")


# ------------------------------------------------------------------ SLA checks
# How old the data may be, per SLA frequency. With a "ready by" time (daily, weekly, monthly), the data must have
# changed within one period before the latest ready-by time; without one, within the period plus a quarter.
PERIODS = {"realtime": timedelta(hours=1), "hourly": timedelta(hours=1), "daily": timedelta(days=1),
           "weekly": timedelta(days=7), "monthly": timedelta(days=31)}


def parse_ts(value) -> Optional[datetime]:
    """Timestamps from Databricks and from CatOS, in their few shapes, as aware UTC datetimes (None if unreadable)."""
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace(" ", "T", 1).replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                dt = datetime.fromisoformat(text[:19])
            except ValueError:
                return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _deadline(at: datetime, ready_by: str, offset_minutes: int) -> datetime:
    """The latest ready-by time at or before `at` (ready-by is a local time of day; UTC in, UTC out)."""
    tz = timezone(timedelta(minutes=offset_minutes))
    local = at.astimezone(tz)
    h, m = (int(x) for x in ready_by.split(":"))
    due = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if due > local:
        due -= timedelta(days=1)
    return due.astimezone(timezone.utc)


def _age(td: timedelta) -> str:
    mins = int(td.total_seconds() // 60)
    if mins < 90:
        return f"{max(mins, 1)} min"
    hours = mins // 60
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"


def sla_check(promises: dict, stats: Optional[dict], now: datetime, offset_minutes: int = 330) -> Optional[dict]:
    """
    Is the table meeting its SLA? Judged from when Databricks last changed the data (last_modified) as read at
    `checked_at` (DESCRIBE DETAIL, on Data quality > size and freshness, or any DQX run):
      on_time  the data changed recently enough
      late     when CatOS last looked, the data was already older than the SLA allows
      unknown  CatOS hasn't looked since the SLA last required newer data, or never read the freshness
      none     no schedule to check (on demand)
    None when the table has no SLA.
    """
    freq = promises.get("sla_frequency")
    if not freq:
        return None
    if freq not in PERIODS:
        return {"state": "none", "text": "On demand: no schedule to check."}
    period, ready = PERIODS[freq], promises.get("sla_ready_by")
    use_ready = bool(ready) and freq in ("daily", "weekly", "monthly")
    last = parse_ts((stats or {}).get("last_modified"))
    seen = parse_ts((stats or {}).get("checked_at")) or now
    out = {"last_updated": last.isoformat() if last else None, "checked_at": (stats or {}).get("checked_at")}
    if last is None:
        return {**out, "state": "unknown", "text": "Freshness not read yet. Read it on Data quality (size and freshness)."}

    def needed_after(at: datetime) -> datetime:
        return _deadline(at, ready, offset_minutes) - period if use_ready else at - period * 1.25

    if last >= needed_after(now):
        return {**out, "state": "on_time", "text": f"On time: data updated {_age(now - last)} ago."}
    if last < needed_after(seen):            # already too old when CatOS last looked
        due = (needed_after(seen) + period) if use_ready else (last + period * 1.25)
        return {**out, "state": "late", "late_since": due.isoformat(),
                "text": f"Late: data last updated {_age(seen - last)} before CatOS checked, "
                        f"{'past its ' + ready + ' ready-by time' if use_ready else 'more than its ' + freq + ' SLA allows'}."}
    return {**out, "state": "unknown", "text": f"Not checked since the SLA last needed new data (data updated "
                                               f"{_age(now - last)} ago). Read size and freshness again."}


def _forget_source(c, source_id: int) -> None:
    c.execute("DELETE FROM table_promises WHERE source_system_id = ?", (source_id,))


events.on("source.deleting", _forget_source)


def _shape(row: Optional[dict]) -> dict:
    """A table's promises as the page sees them (an empty set when nothing is saved yet)."""
    row = row or {}
    return {"sla_frequency": row.get("sla_frequency"), "sla_ready_by": row.get("sla_ready_by"),
            "sla_note": row.get("sla_note"), "promises": json.loads(row.get("promises_json") or "[]"),
            "targets": json.loads(row.get("targets_json") or "{}"), "version": row.get("version") or 0,
            "updated_by": row.get("updated_by"), "updated_at": row.get("updated_at")}


class PromiseRepository:
    def __init__(self, db: Database):
        self.db = db

    def for_tables(self, keys: Iterable[Key]) -> dict[Key, dict]:
        """{(source, full name): promises} for these tables, 500 at a time (SQL Server's parameter limit)."""
        by_hash = {table_key(k): k for k in set(keys)}
        hashes = sorted(by_hash)
        out: dict[Key, dict] = {}
        with self.db.connect() as c:
            for i in range(0, len(hashes), 500):
                batch = hashes[i:i + 500]
                for r in c.rows(f"SELECT * FROM table_promises WHERE table_key IN ({', '.join('?' for _ in batch)})",
                                batch):
                    out[by_hash[r["table_key"]]] = _shape(r)
        return out

    def get(self, key: Key) -> dict:
        with self.db.connect() as c:
            return _shape(c.row("SELECT * FROM table_promises WHERE table_key = ?", (table_key(key),)))

    def save(self, key: Key, fields: dict, expected: Optional[int], by: str) -> dict:
        """Save the table's SLA, promises and targets. `expected` = the version the person's page showed:
        if someone saved in between, nothing is saved and this raises Conflict (same as table notes)."""
        h, now = table_key(key), utcnow()
        values = {"sla_frequency": fields["sla_frequency"], "sla_ready_by": fields["sla_ready_by"],
                  "sla_note": fields["sla_note"], "promises_json": json.dumps(fields["promises"]),
                  "targets_json": json.dumps(fields["targets"], sort_keys=True)}
        with self.db.connect() as c:
            row = c.row("SELECT id, version, updated_by, updated_at FROM table_promises WHERE table_key = ?", (h,))
            current = row["version"] if row else 0
            if expected is not None and expected != current:
                raise _changed(row)
            if row:
                sets = ", ".join(f"{k} = ?" for k in values)
                cur = c.execute(f"UPDATE table_promises SET {sets}, version = version + 1, updated_by = ?, "
                                "updated_at = ? WHERE id = ? AND version = ?",
                                (*values.values(), by, now, row["id"], current))
                if cur.rowcount == 0:
                    raise _changed(c.row("SELECT updated_by, updated_at FROM table_promises WHERE id = ?", (row["id"],)))
            else:
                try:
                    c.insert("table_promises", {"source_system_id": key[0], "table_full_name": key[1], "table_key": h,
                                                **values, "version": 1, "updated_by": by, "updated_at": now})
                except DuplicateError:
                    raise _changed(None) from None
        return self.get(key)


def _changed(row: Optional[dict]) -> Conflict:
    who = f" by {row['updated_by']}" if row and row.get("updated_by") else ""
    return Conflict(f"Someone else saved this table's promises{who} while you were editing. "
                    "Close and open it again to see their changes.")


def clean_promises(body: dict) -> dict:
    """Check what a person sent for a table's SLA, promises and targets; raise BadRequest saying what's wrong."""
    freq = (body.get("sla_frequency") or "").strip() or None
    if freq is not None and freq not in REFRESH:
        raise BadRequest("The SLA must be one of: " + ", ".join(r.replace("_", " ") for r in REFRESH))
    ready = (body.get("sla_ready_by") or "").strip() or None
    if ready is not None and not READY_BY.match(ready):
        raise BadRequest("Ready by must be a time of day like 07:30 (24-hour).")
    note = (body.get("sla_note") or "").strip() or None
    if note and len(note) > MAX_SLA_NOTE:
        raise BadRequest(f"The SLA note can be at most {MAX_SLA_NOTE} characters.")
    promises, seen = [], set()
    for p in body.get("promises") or []:
        text = " ".join(str(p or "").split())
        if not text:
            continue
        if len(text) > MAX_PROMISE:
            raise BadRequest(f"Each data promise can be at most {MAX_PROMISE} characters.")
        if text.lower() not in seen:
            seen.add(text.lower())
            promises.append(text)
    if len(promises) > MAX_PROMISES:
        raise BadRequest(f"A table can have at most {MAX_PROMISES} data promises.")
    targets = {}
    for dim, value in (body.get("targets") or {}).items():
        if dim not in DIMENSIONS:
            raise BadRequest(f"'{dim}' isn't a quality dimension. Use: " + ", ".join(DIMENSIONS))
        if value is None or value == "":
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise BadRequest(f"The {dim} target must be a number from 0 to 100.") from None
        if not 0 <= number <= 100:
            raise BadRequest(f"The {dim} target must be from 0 to 100.")
        targets[dim] = round(number, 2) + 0.0          # adding 0.0 turns -0.0 into 0.0
    return {"sla_frequency": freq, "sla_ready_by": ready, "sla_note": note, "promises": promises, "targets": targets}


def _item(key: str, label: str, done: bool, hint: Optional[str] = None, applies: bool = True) -> dict:
    return {"key": key, "label": label, "done": bool(done) if applies else None, "hint": hint}


class LifecycleService:
    """Readiness, table promises and the publish / review / certify steps of a data product."""

    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: PromiseRepository, catalog, curation):
        self.repo = repo
        self.catalog = catalog          # CatalogService: products, tables, who may see what
        self.curation = curation        # CurationService: who may edit a table, its descriptions
        # Set by the data quality module when it's on: fn(keys) -> {key: quality summary}, and which
        # source types DQX can check. Without it, the quality items don't apply.
        self.quality_of: Optional[Callable[[list[Key]], dict]] = None
        self.quality_sources: set = set()
        self.sample_fraction: Optional[float] = None
        self.freshness_of: Optional[Callable[[], dict]] = None    # dq: () -> {(source, name): stats}
        self.quality_setup: Optional[Callable[[str], dict]] = None  # dq: source type -> {ready, problem}
        self.offset_minutes = 330

    def _freshness(self) -> dict:
        try:
            return self.freshness_of() if self.freshness_of else {}
        except Exception:                      # noqa: BLE001 - freshness is extra; never break the page over it
            return {}

    def sla_all(self, user: User) -> dict:
        """{table id: SLA check} for today's tables that have an SLA, with `mine` = this person looks after it
        (owner, the products' owners and stewards, or an admin): the bell and MyCat show their late ones."""
        require(user, "catalog.view")
        with self.repo.db.connect() as c:
            rows = c.rows("SELECT t.id, t.cadence_source_id, t.source_system_id, t.full_name, p.sla_frequency, "
                          "p.sla_ready_by FROM table_promises p JOIN table_metadata t ON t.source_system_id = "
                          "p.source_system_id AND t.full_name = p.table_full_name "
                          "WHERE t.status = 'current' AND p.sla_frequency IS NOT NULL")
        if not rows:
            return {}
        fresh, now = self._freshness(), datetime.now(timezone.utc)
        members = self.catalog.repo.memberships()
        notes = self.curation.repo.for_tables((r["source_system_id"], r["full_name"]) for r in rows)
        out = {}
        for r in rows:
            key = (r["source_system_id"], r["full_name"])
            check = sla_check(r, fresh.get(key), now, self.offset_minutes)
            if check is None:
                continue
            table = {"data_products": [{"id": i} for i in members.ids(r["cadence_source_id"], *key)],
                     "table_owners": (notes.get(key) or {}).get("owners") or []}
            out[str(r["id"])] = {**check, "frequency": r["sla_frequency"], "ready_by": r["sla_ready_by"],
                                 "mine": self.curation.can_curate(user, table)}
        return out

    # ---------------------------------------------------------------- tables
    def table_promises(self, user: User, table_id: int) -> dict:
        table = self.catalog.get_table(user, table_id)
        return {**self.repo.get((table["source_system_id"], table["full_name"])),
                "can_edit": self.curation.can_curate(user, table)}

    @atomic
    def save_table_promises(self, user: User, table_id: int, body: dict) -> dict:
        table = self.catalog.get_table(user, table_id)
        if not self.curation.can_curate(user, table):
            raise Forbidden("Only this table's owners, its data products' owners and stewards, or an admin can "
                            "change its SLA, promises and targets.")
        fields = clean_promises(body)
        key = (table["source_system_id"], table["full_name"])
        before = self.repo.get(key)
        saved = self.repo.save(key, fields, body.get("version"), user.email)
        changed = {k: v for k, v in fields.items() if before.get(k) != v}
        if changed:
            self.audit(user, "table.promises", "table", table_id, table["full_name"], changed)
        return {**saved, "can_edit": True}

    @atomic
    def fill_empty_tables(self, user: User, product_id: int, body: dict) -> dict:
        """Give every table of the product that has no SLA yet this SLA, and every table with no targets these
        targets (and promises, to tables with none). What a table already has is never overwritten."""
        product = self._product(user, product_id)
        require(user, "catalog.curate", [product_id])
        fields = clean_promises(body)
        if not fields["sla_frequency"] and not fields["targets"] and not fields["promises"]:
            raise BadRequest("Give an SLA, a promise or a target to copy to the other tables.")
        tables = self._tables(product)
        current = self.repo.for_tables((t["source_system_id"], t["full_name"]) for t in tables)
        filled = []
        for t in tables:
            key = (t["source_system_id"], t["full_name"])
            have = current.get(key) or _shape(None)
            new = {"sla_frequency": have["sla_frequency"] or fields["sla_frequency"],
                   "sla_ready_by": have["sla_ready_by"] if have["sla_frequency"] else fields["sla_ready_by"],
                   "sla_note": have["sla_note"] if have["sla_frequency"] else fields["sla_note"],
                   "promises": have["promises"] or fields["promises"],
                   "targets": have["targets"] or fields["targets"]}
            if new != {k: have[k] for k in new}:
                self.repo.save(key, new, None, user.email)
                filled.append(t["full_name"])
        if filled:
            self.audit(user, "product.fill_promises", "product", product_id, product["name"],
                       {"tables": filled, **fields})
        return {"filled": len(filled)}

    # ------------------------------------------------------------- products
    def _product(self, user: User, product_id: int) -> dict:
        return self.catalog.get_product(user, product_id)       # checks catalog.view, raises NotFound

    def _tables(self, product: dict) -> list[dict]:
        ids = [s["cadence_source_id"] for s in product["schemas"]]
        singles = [a["table_id"] for a in product["assets"] if a.get("table_id")]
        return self.catalog.repo.product_tables(ids, singles)

    def onboarding(self, user: User, product_id: int) -> dict:
        """Everything the product page's onboarding tracker shows: the product and table checklists, each table's
        promises and quality, what's blocking publish and certify, and what this person may do."""
        product = self._product(user, product_id)
        tables = self._tables(product)
        keys = [(t["source_system_id"], t["full_name"]) for t in tables]
        promises = self.repo.for_tables(keys)
        notes = self.curation.repo.for_tables(keys)
        quality = self.quality_of(keys) if self.quality_of else {}
        fresh, now = self._freshness(), datetime.now(timezone.utc)
        may_edit = can(user, "catalog.curate", [product_id])

        rows = []
        for t, key in zip(tables, keys):
            p = promises.get(key) or _shape(None)
            note = (notes.get(key) or {}).get("note") or {}
            owners = (notes.get(key) or {}).get("owners") or []
            description = note.get("description") or t.get("description")
            supported = self.quality_of is not None and t["source_type"] in self.quality_sources \
                and t.get("asset_type") != "report"
            q = (quality.get(key) or {}) if supported else {}
            gaps = _target_gaps(p["targets"], q.get("dimensions") or {}) if supported else []
            measured = supported and q.get("score") is not None
            described = [
                _item("description", "Table description", description),
                _item("sla", "SLA", p["sla_frequency"]),
                _item("promises", "Data promises", p["promises"]),
                _item("targets", "Dimension targets", p["targets"]),
            ]
            checks = [
                _item("profiled", "Profiled", q.get("profiled_at"), applies=supported),
                _item("rules", "Quality rules on", (q.get("active") or 0) > 0, applies=supported),
                _item("scored", "Rules run", measured, applies=supported),
                _item("targets_met", "Targets met", measured and p["targets"] and not gaps,
                      hint="; ".join(g["text"] for g in gaps) or None, applies=supported),
            ]
            can_edit = may_edit or (bool(user and user.roles) and (user.email or "").lower() in
                                    {o.lower() for o in owners})
            rows.append({
                "table_id": t["id"], "table_name": t["table_name"], "full_name": t["full_name"],
                "source_name": t["source_name"], "source_type": t["source_type"], "asset_type": t.get("asset_type"),
                "column_count": t.get("column_count"),
                "description": description, "description_from_source": not note.get("description") and bool(description),
                "notes_version": note.get("version") or 0,
                "promises": p, "quality": {**q, "supported": supported, "gaps": gaps},
                "sla_check": sla_check(p, fresh.get(key), now, self.offset_minutes),
                "described": described, "checks": checks,
                "ready_to_publish": all(i["done"] for i in described),
                "ready_to_certify": all(i["done"] is not False for i in described + checks),
                "can_edit": can_edit,
                "can_manage_quality": supported and can(user, "dq.manage", [product_id]),
            })

        # can DQX actually run here? One reason, said once (e.g. Databricks sign-in isn't set up on this server)
        quality_problem = None
        if self.quality_setup:
            for st in sorted({r["source_type"] for r in rows if r["quality"]["supported"]}):
                try:
                    setup = self.quality_setup(st)
                except Exception as exc:          # noqa: BLE001
                    setup = {"ready": False, "problem": str(exc)}
                if not setup.get("ready"):
                    quality_problem = setup.get("problem")
                    break
        product_items = [
            _item("purpose", "Business description", product.get("purpose")),
            _item("owner", "Owner", product.get("owner")),
            _item("domain", "Domain", product.get("domain")),
            _item("product_type", "Product type", product.get("product_type")),
            _item("tables", "At least one table", tables),
        ]
        product_ready = all(i["done"] for i in product_items)
        publish_ready = product_ready and all(r["ready_to_publish"] for r in rows)
        certify_ready = publish_ready and all(r["ready_to_certify"] for r in rows)
        status = product["status"]
        manage, certify = product["can_manage"], product["can_certify"]
        return {
            "product_id": product_id, "status": status, "product_type": product.get("product_type"),
            "published_at": product.get("published_at"), "published_by": product.get("published_by"),
            "certified_at": product.get("certified_at"), "certified_by": product.get("certified_by"),
            "review_note": product.get("review_note"), "reviewed_by": product.get("reviewed_by"),
            "reviewed_at": product.get("reviewed_at"),
            "product_items": product_items, "tables": rows,
            "counts": {"tables": len(rows), "described": sum(r["ready_to_publish"] for r in rows),
                       "quality_tables": sum(r["quality"]["supported"] for r in rows),
                       "profiled": sum(bool(r["quality"].get("profiled_at")) for r in rows),
                       "with_rules": sum((r["quality"].get("active") or 0) > 0 for r in rows),
                       "meeting_targets": sum(r["ready_to_certify"] for r in rows)},
            "ready": {"publish": publish_ready, "certify": certify_ready},
            "attention": status == "certified" and not certify_ready,
            "own_review": bool(product.get("own_review")) and status == "published",     # certified, but slipped since
            "quality_on": self.quality_of is not None,
            "quality_problem": quality_problem,
            "sample_fraction": self.sample_fraction,
            "actions": {
                "publish": manage and status == "draft",
                "withdraw": manage and status == "published",
                "send_back": certify and status == "published",
                "certify": certify and status == "published" and not product.get("own_review"),
                "revoke": certify and status == "certified",
            },
            "can_edit": may_edit,
        }

    @atomic
    def act(self, user: User, product_id: int, action: str, note: Optional[str] = None) -> dict:
        """Move the product along: publish, withdraw (back to draft), send_back (with a note), certify, revoke."""
        product = self._product(user, product_id)
        note = (note or "").strip() or None
        if note and len(note) > MAX_REVIEW_NOTE:
            raise BadRequest(f"The note can be at most {MAX_REVIEW_NOTE} characters.")
        now, by = utcnow(), user.email
        if action in ("publish", "withdraw"):
            require(user, "products.manage", [product_id])
        elif action in ("send_back", "certify", "revoke"):
            require(user, "products.certify", [product_id])
        else:
            raise BadRequest("The action must be publish, withdraw, send_back, certify or revoke.")
        needed = {"publish": "draft", "withdraw": "published", "send_back": "published", "certify": "published",
                  "revoke": "certified"}[action]
        if product["status"] != needed:
            raise Conflict(f"This data product is {product['status']}, so it can't be "
                           f"{_DONE[action]} now. Reload the page to see where it is.")
        if action == "certify" and product.get("own_review"):
            raise Forbidden("You published this data product, so another data steward certifies it. "
                            "That way two people have checked it.")
        if action in ("send_back", "revoke") and not note:
            raise BadRequest("Say what needs to change, so the owner knows what to fix.")
        if action in ("publish", "certify"):
            view = self.onboarding(user, product_id)
            if not view["ready"][action]:
                raise BadRequest(_blockers(view, action))
        fields = {
            "publish": {"status": "published", "published_at": now, "published_by": by, "review_note": None,
                        "reviewed_by": None, "reviewed_at": None},
            "withdraw": {"status": "draft"},
            "send_back": {"status": "draft", "review_note": note, "reviewed_by": by, "reviewed_at": now},
            "certify": {"status": "certified", "certified_at": now, "certified_by": by, "review_note": note,
                        "reviewed_by": by, "reviewed_at": now},
            "revoke": {"status": "published", "certified_at": None, "certified_by": None, "review_note": note,
                       "reviewed_by": by, "reviewed_at": now},
        }[action]
        if not self.catalog.repo.set_lifecycle(product_id, fields, expect_status=needed):
            raise Conflict("Someone else changed this data product's status just now. Reload the page.")
        self.audit(user, f"product.{action}", "product", product_id, product["name"],
                   {"from": needed, "to": fields["status"], **({"note": note} if note else {})})
        return self.catalog.get_product(user, product_id)


_DONE = {"publish": "published", "withdraw": "withdrawn", "send_back": "sent back", "certify": "certified",
         "revoke": "un-certified"}


def _target_gaps(targets: dict, dims: dict) -> list[dict]:
    """The dimensions whose latest score is below the table's target, or that have a target but no score."""
    gaps = []
    for dim, target in sorted(targets.items(), key=lambda kv: DIMENSIONS.index(kv[0])):
        score = (dims.get(dim) or {}).get("score")
        name = dim.capitalize()
        if score is None:
            gaps.append({"dimension": dim, "target": target, "score": None,
                         "text": f"{name} not measured yet (target {target:g}%)"})
        elif score < target:
            gaps.append({"dimension": dim, "target": target, "score": score,
                         "text": f"{name} {score:g}% (target {target:g}%)"})
    return gaps


def _blockers(view: dict, action: str) -> str:
    """Why publish or certify can't happen yet, in one readable message."""
    missing = [i["label"].lower() for i in view["product_items"] if not i["done"]]
    parts = [f"the product needs: {', '.join(missing)}"] if missing else []
    key = "ready_to_publish" if action == "publish" else "ready_to_certify"
    behind = [r for r in view["tables"] if not r[key]]
    if behind:
        names = ", ".join(r["table_name"] for r in behind[:5]) + (f" and {len(behind) - 5} more" if len(behind) > 5 else "")
        what = "described (description, SLA, a promise and targets)" if action == "publish" \
            else "described, profiled, checked and meeting their targets"
        parts.append(f"{len(behind)} table{'s' if len(behind) != 1 else ''} not yet {what}: {names}")
    return f"Not ready to {action.replace('_', ' ')}: " + "; ".join(parts) + "."
