"""
Catalog API.

  /api/catalog/tables        verified (current) metadata
  /api/catalog/tables/{id}/notes            what people write in CatOS: description, badge, tags, owners
  /api/catalog/tables/{id}/columns/{name}   a column's description
  /api/lineage               verified lineage
  /api/data-products         business-ready groups of tables, reports and schemas, with purpose and owners
  /api/data-products/{id}/onboarding   the onboarding checklist: table promises, profiling, rules, publish/certify
  /api/catalog/tables/{id}/promises    a table's SLA, data promises and target % per quality dimension
  /api/markets               the regions and markets admins keep, for products to pick
  /api/domains               business domains, each grouping data products
  /api/domains/tags          'domain' tag values found on tables, matched to domains
  /api/access-requests       asking for access to a table or data product, and deciding
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.catalog.models import (AccessDecision, AccessRequestIn, ColumnNoteIn, ColumnTermIn, GlossaryTermIn, DataProductIn, DataProductUpdate,
                                DomainIn, DomainUpdate, LifecycleAction, MarketIn, MarketUpdate, TableNotesUpdate,
                                TablePromisesIn)
from app.core.auth import User
from app.core.errors import Conflict
from app.core.web import current_user, get_ctx


def _svc(ctx=Depends(get_ctx)):
    return ctx.service("catalog")


router = APIRouter(prefix="/api", tags=["catalog"])
PAGE_MAX = 2000      # rows per request; bigger catalogs come back in several pages


@router.get("/catalog/tables")
def catalog_tables(search: Optional[str] = None, schedule_id: Optional[int] = None, status: str = "current",
                   limit: int = Query(1000, ge=1, le=PAGE_MAX), offset: int = Query(0, ge=0),
                   user: User = Depends(current_user), svc=Depends(_svc)):
    """One page of tables. The web app asks for the next page until a page comes back short."""
    return svc.list_tables(user, search=search, schedule_id=schedule_id, status=status, limit=limit, offset=offset)


@router.get("/catalog/tables/{table_id}")
def catalog_table(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.get_table(user, table_id)


def _curation(ctx=Depends(get_ctx)):
    return ctx.service("curation")


@router.patch("/catalog/tables/{table_id}/notes")
def update_table_notes(table_id: int, body: TableNotesUpdate, user: User = Depends(current_user),
                       svc=Depends(_curation)):
    """Change the table's description, badge, tags or owners. Returns the whole table."""
    return svc.update(user, table_id, body.model_dump(exclude_unset=True))


@router.put("/catalog/tables/{table_id}/columns/{column_name}")
def describe_column(table_id: int, column_name: str, body: ColumnNoteIn, user: User = Depends(current_user),
                    svc=Depends(_curation)):
    sent = body.model_dump(exclude_unset=True)
    return svc.describe_column(user, table_id, column_name, body.description,
                               expected=body.expected, check="expected" in sent)


def _glossary(ctx=Depends(get_ctx)):
    return ctx.service("glossary")


@router.get("/glossary")
def glossary(user: User = Depends(current_user), svc=Depends(_glossary)):
    return svc.terms(user)


@router.post("/glossary", status_code=201)
def add_term(body: GlossaryTermIn, user: User = Depends(current_user), svc=Depends(_glossary)):
    return svc.create(user, body.model_dump(exclude_unset=True))


@router.patch("/glossary/{term_id}")
def change_term(term_id: int, body: GlossaryTermIn, user: User = Depends(current_user), svc=Depends(_glossary)):
    return svc.update(user, term_id, body.model_dump(exclude_unset=True))


@router.delete("/glossary/{term_id}", status_code=204)
def delete_term(term_id: int, user: User = Depends(current_user), svc=Depends(_glossary)):
    svc.delete(user, term_id)


@router.get("/glossary/{term_id}/columns")
def term_columns(term_id: int, user: User = Depends(current_user), svc=Depends(_glossary)):
    return svc.columns_of(user, term_id)


@router.put("/catalog/tables/{table_id}/columns/{column_name}/term")
def link_term(table_id: int, column_name: str, body: ColumnTermIn, user: User = Depends(current_user),
              svc=Depends(_glossary)):
    return svc.link(user, table_id, column_name, body.term_id)


def _lifecycle(ctx=Depends(get_ctx)):
    return ctx.service("lifecycle")


@router.get("/catalog/tables/{table_id}/promises")
def table_promises(table_id: int, user: User = Depends(current_user), svc=Depends(_lifecycle)):
    return svc.table_promises(user, table_id)


@router.put("/catalog/tables/{table_id}/promises")
def save_table_promises(table_id: int, body: TablePromisesIn, user: User = Depends(current_user),
                        svc=Depends(_lifecycle)):
    """Save the table's SLA, promises and targets (the whole set). Send `version` to catch someone else's save."""
    return svc.save_table_promises(user, table_id, body.model_dump())


@router.get("/catalog/sla")
def catalog_sla(user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """{table id: {state: on_time | late | unknown | none, text, ...}} for tables with an SLA."""
    return ctx.service("lifecycle").sla_all(user)


@router.get("/catalog/usage")
def catalog_usage(user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """{table id: {reads, people, days, read_at}} for tables whose usage has been read from Databricks."""
    return ctx.service("activity").summary(user)


@router.get("/catalog/tables/{table_id}/activity")
def table_activity(table_id: int, user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """Transformation (what writes it) and usage (what reads it), as last read from Databricks."""
    return ctx.service("activity").get(user, table_id)


@router.post("/catalog/tables/{table_id}/activity")
def read_table_activity(table_id: int, user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """Read them again from system.access.table_lineage (runs one query on the SQL warehouse)."""
    return ctx.service("activity").read(user, table_id)


@router.get("/catalog/tables/{table_id}/column-lineage")
def column_lineage(table_id: int, user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """Which columns each column comes from and feeds, as last read from Databricks."""
    return ctx.service("column_lineage").get(user, table_id)


@router.post("/catalog/tables/{table_id}/column-lineage")
def read_column_lineage(table_id: int, user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """Read it again from Databricks (one query on the SQL warehouse, or one API call per column without one)."""
    return ctx.service("column_lineage").read(user, table_id)


@router.get("/lineage")
def lineage(limit: int = Query(1000, ge=1, le=PAGE_MAX), offset: int = Query(0, ge=0),
            user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.lineage(user, limit=limit, offset=offset)


@router.get("/data-products")
def list_products(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_products(user)


@router.post("/data-products", status_code=201)
def create_product(body: DataProductIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.create_product(user, body.name, body.cadence_source_ids, body.description, body.owner,
                              body.table_ids, body.market_ids, body.purpose, body.used_by, body.refresh,
                              body.product_type, body.domain_id)


@router.get("/data-products/{product_id}")
def get_product(product_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.get_product(user, product_id)


@router.get("/data-products/{product_id}/onboarding")
def product_onboarding(product_id: int, user: User = Depends(current_user), svc=Depends(_lifecycle)):
    return svc.onboarding(user, product_id)


@router.get("/data-products/{product_id}/tables")
def product_tables(product_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    """The product's tables today (its whole schemas' current tables plus its single tables): light, for trees."""
    return svc.product_table_list(user, product_id)


@router.post("/data-products/{product_id}/fill-promises")
def fill_promises(product_id: int, body: TablePromisesIn, user: User = Depends(current_user),
                  svc=Depends(_lifecycle)):
    """Copy an SLA, promises and targets to the product's tables that don't have them yet (never overwrites)."""
    return svc.fill_empty_tables(user, product_id, body.model_dump())


@router.post("/data-products/{product_id}/lifecycle")
def product_lifecycle(product_id: int, body: LifecycleAction, user: User = Depends(current_user),
                      svc=Depends(_lifecycle)):
    """publish / withdraw (owner), send_back / certify / revoke (data steward or admin)."""
    return svc.act(user, product_id, body.action, body.note)


@router.patch("/data-products/{product_id}")
def update_product(product_id: int, body: DataProductUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    """Only the fields you send change (send null to clear a text field)."""
    return svc.update_product(user, product_id, **body.model_dump(exclude_unset=True))


@router.delete("/data-products/{product_id}", status_code=204)
def delete_product(product_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_product(user, product_id)


@router.get("/markets")
def list_markets(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_markets(user)


@router.post("/markets", status_code=201)
def create_market(body: MarketIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.create_market(user, body.kind, body.name, body.region_id)


@router.patch("/markets/{market_id}")
def update_market(market_id: int, body: MarketUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.update_market(user, market_id, body.name, body.region_id)


@router.delete("/markets/{market_id}", status_code=204)
def delete_market(market_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_market(user, market_id)


@router.get("/domains")
def list_domains(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_domains(user)


@router.get("/domains/tags")
def domain_tags(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.domain_tags(user)


@router.post("/domains", status_code=201)
def create_domain(body: DomainIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.create_domain(user, body.name, body.data_product_ids, body.description, body.owner, body.parent_id)


@router.patch("/domains/{domain_id}")
def update_domain(domain_id: int, body: DomainUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.update_domain(user, domain_id, **body.model_dump())


@router.delete("/domains/{domain_id}", status_code=204)
def delete_domain(domain_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_domain(user, domain_id)


def _access(ctx=Depends(get_ctx)):
    return ctx.service("access")


@router.get("/access-requests")
def list_access_requests(user: User = Depends(current_user), svc=Depends(_access)):
    return svc.list(user)


@router.post("/access-requests", status_code=201)
def request_access(body: AccessRequestIn, user: User = Depends(current_user), svc=Depends(_access)):
    if (body.table_id is None) == (body.data_product_id is None):
        raise Conflict("Ask for either one table (table_id) or one data product (data_product_id)")
    if body.table_id is not None:
        return svc.request_table(user, body.table_id, body.access, body.reason)
    return svc.request_product(user, body.data_product_id, body.access, body.reason)


@router.post("/access-requests/{request_id}/decide")
def decide_access(request_id: int, body: AccessDecision, user: User = Depends(current_user), svc=Depends(_access)):
    return svc.decide(user, request_id, body.approve, body.note)


@router.post("/access-requests/{request_id}/withdraw")
def withdraw_access(request_id: int, user: User = Depends(current_user), svc=Depends(_access)):
    return svc.withdraw(user, request_id)
