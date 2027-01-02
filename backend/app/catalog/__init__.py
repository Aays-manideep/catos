"""
Catalog module: the verified metadata people browse, data products (1-2 schemas grouped together),
domains, and access requests.

Needs onboarding (the catalog shows what onboarding scanned and verified).
"""

from app.core.modules import Module


def _setup(ctx):
    from app.catalog.repository import CatalogRepository
    from app.catalog.service import CatalogService
    repo = CatalogRepository(ctx.db)
    onboarding = ctx.service("onboarding")
    ctx.services["catalog"] = CatalogService(
        repo, schedule_exists=lambda cid: onboarding.repo.get_cadence(cid) is not None,
        max_schemas=ctx.settings.max_schemas_per_product)
    # stewards review scans of the schemas in their products
    onboarding.products_for_schedule = repo.products_for_cadence
    from app.catalog.access import AccessRepository, AccessService
    ctx.services["access"] = AccessService(AccessRepository(ctx.db), ctx.services["catalog"])
    from app.catalog.curation import CurationService
    ctx.services["catalog"].notes.prepare()      # keys for older rows, then the unique indexes
    curation = CurationService(ctx.services["catalog"].notes, ctx.services["catalog"])
    ctx.services["curation"] = curation
    ctx.services["catalog"].on_detail.append(curation.detail)
    from app.catalog.glossary import GlossaryService
    ctx.services["glossary"] = GlossaryService(ctx.db, ctx.services["catalog"], curation)
    ctx.services["catalog"].on_detail.append(ctx.services["glossary"].detail)
    from app.catalog.lifecycle import LifecycleService, PromiseRepository
    repo.mark_existing_published()               # products from before the life cycle were already in use
    ctx.services["lifecycle"] = LifecycleService(PromiseRepository(ctx.db), ctx.services["catalog"], curation)
    ctx.services["lifecycle"].offset_minutes = getattr(ctx.settings, "sla_utc_offset_minutes", 330)
    from app.catalog.activity import ActivityService
    from app.core.connectors.registry import get_connector
    ctx.services["activity"] = ActivityService(ctx.db, ctx.services["catalog"], curation, get_connector)
    from app.catalog.column_lineage import ColumnLineageService
    ctx.services["column_lineage"] = ColumnLineageService(ctx.db, ctx.services["catalog"], curation, get_connector)
    from app.catalog.usage import how_to_use
    host = getattr(ctx.settings, "databricks_host", None)
    ctx.services["catalog"].on_detail.append(lambda user, table: table.update(use=how_to_use(table, host)))


def _router():
    from app.catalog.router import router
    return router


def _summary(ctx):
    return ctx.service("catalog").repo.summary()


MODULE = Module(
    name="catalog",
    title="Catalog",
    requires=("onboarding",),
    description="Browse verified tables, columns and lineage; group schemas into data products.",
    setup=_setup, router=_router, summary=_summary,
)
