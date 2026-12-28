"""
Onboarding API (thin: read the request, call the service).

  /api/sources                        register / edit / test source systems
  /api/sources/{id}/containers...     browse a registered source live, to pick a schema
  /api/schedules                      which schema to scan + how often; "scan now"
  /api/scans                          scan history; review changes; verify / reject
  /sources/{type}/...                 connector explorer (browse a source type directly)
"""

from fastapi import APIRouter, BackgroundTasks, Depends

from app.core.auth import User
from app.core.connectors.models import Asset, Column, ConnectionStatus, Container, Schema
from app.core.connectors.registry import available_sources
from app.core.web import current_user, get_ctx
from app.onboarding.models import CadenceIn, CadenceUpdate, SourceIn, SourceUpdate


def _svc(ctx=Depends(get_ctx)):
    return ctx.service("onboarding")


router = APIRouter(prefix="/api", tags=["onboarding"])


# ------------------------------------------------------------------ sources
@router.get("/sources")
def list_sources(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_sources(user)


@router.post("/sources", status_code=201)
def create_source(body: SourceIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.create_source(user, body.name, body.source_type, body.description, body.connection_notes)


@router.patch("/sources/{source_id}")
def update_source(source_id: int, body: SourceUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.update_source(user, source_id, **body.model_dump())


@router.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_source(user, source_id)


@router.post("/sources/{source_id}/test")
def test_source(source_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.test_source(user, source_id)


@router.get("/sources/{source_id}/containers")
def source_containers(source_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.source_containers(user, source_id)


@router.get("/sources/{source_id}/containers/{container}/schemas")
def source_schemas(source_id: int, container: str, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.source_schemas(user, source_id, container)


# ---------------------------------------------------------------- schedules
@router.get("/schedules")
def list_schedules(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_schedules(user)


@router.post("/schedules", status_code=201)
def create_schedule(body: CadenceIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.create_schedule(user, body.source_system_id, body.container, body.schema_name, body.cadence)


@router.patch("/schedules/{schedule_id}")
def update_schedule(schedule_id: int, body: CadenceUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.update_schedule(user, schedule_id, cadence=body.cadence, is_active=body.is_active)


@router.delete("/schedules/{schedule_id}", status_code=204)
def delete_schedule(schedule_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_schedule(user, schedule_id)


@router.post("/schedules/{schedule_id}/scan", status_code=202)
def scan_now(schedule_id: int, background: BackgroundTasks, user: User = Depends(current_user), svc=Depends(_svc)):
    """Start a scan in the background; the page polls /api/schedules to see it finish."""
    background.add_task(svc.start_scan(user, schedule_id))
    return {"status": "started", "schedule_id": schedule_id}


# -------------------------------------------------------------------- scans
@router.get("/scans")
def list_scans(limit: int = 50, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_scans(user, limit)


@router.get("/scans/{run_id}/changes")
def scan_changes(run_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.scan_changes(user, run_id)


@router.post("/scans/{run_id}/verify")
def verify_scan(run_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.verify_scan(user, run_id)


@router.post("/scans/{run_id}/reject")
def reject_scan(run_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.reject_scan(user, run_id)


# ------------------------------------------------------ connector explorer
explorer = APIRouter(prefix="/sources", tags=["connector explorer"])


@explorer.get("", response_model=list[str])
def explorer_types():
    return available_sources()


@explorer.get("/{source}/test", response_model=ConnectionStatus)
def explorer_test(source: str, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.explore(user, source, lambda c: c.test_connection())


@explorer.get("/{source}/containers", response_model=list[Container])
def explorer_containers(source: str, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.explore(user, source, lambda c: c.list_containers())


@explorer.get("/{source}/containers/{container}/schemas", response_model=list[Schema])
def explorer_schemas(source: str, container: str, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.explore(user, source, lambda c: c.list_schemas(container))


@explorer.get("/{source}/containers/{container}/schemas/{schema}/assets", response_model=list[Asset])
def explorer_assets(source: str, container: str, schema: str, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.explore(user, source, lambda c: c.list_assets(container, schema))


# ':path' lets asset_id contain slashes, needed for storage paths like "raw/sales/orders.parquet"
@explorer.get("/{source}/assets/{asset_id:path}/columns", response_model=list[Column])
def explorer_columns(source: str, asset_id: str, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.explore(user, source, lambda c: c.get_columns(asset_id))


def routes() -> APIRouter:
    """Everything this module serves: the /api routes plus the connector explorer."""
    combined = APIRouter()
    combined.include_router(router)
    combined.include_router(explorer)
    return combined
