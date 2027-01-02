"""
Data quality API (Databricks DQX).

  GET    /api/dq/tables/{table_id}           checks, runs, score and history for one table
  POST   /api/dq/tables/{table_id}/suggest   start a DQX profile; its checks arrive as suggestions
  POST   /api/dq/tables/{table_id}/accept    turn on every suggestion of the table
  POST   /api/dq/tables/{table_id}/checks    add a check by hand (uniqueness, freshness, comparisons, own rules)
  POST   /api/dq/tables/{table_id}/run       run the table's active checks
  PUT    /api/dq/tables/{table_id}/schedule  run the checks daily / weekly by themselves (or stop)
  PUT    /api/dq/tables/{table_id}/error-records  what runs keep of failing rows (sample, masking, quarantine table)
  GET    /api/dq/tables/{table_id}/pipeline  the saved checks for a pipeline (DQ in motion) and code to run them
  PUT    /api/dq/tables/{table_id}/pipeline  where the pipeline saves each run's result for CatOS
  POST   /api/dq/tables/{table_id}/pipeline/collect  pick up the results saved since last time
  GET    /api/dq/runs/{run_id}               one run (asks Databricks if it's still going)
  PATCH  /api/dq/rules/{rule_id}             turn a check on or off, change its level, limits or name
  DELETE /api/dq/rules/{rule_id}             drop a check
  GET    /api/dq/scores                      latest score and history per table (for the cards)
  GET    /api/dq/overview                    every checked table, worst first (the Data quality page)
  GET    /api/dq/alerts                      score drops and failed runs on tables you can manage (MyCat)
  GET    /api/dq/rollups                     score per data product and per domain
  GET    /api/dq/stats                       size, rows and last data change per table (the cards)
  POST   /api/dq/details                     read size and freshness of a whole schema (one Databricks run)
  GET    /api/dq/details-runs                recent size-and-freshness runs
"""

from fastapi import APIRouter, Depends

from app.core.auth import User
from app.core.web import current_user, get_ctx
from app.dq.models import CheckIn, DetailsIn, ErrorRecordsIn, PipelineIn, RuleUpdate, ScheduleIn

router = APIRouter(prefix="/api/dq", tags=["data quality"])


def _svc(ctx=Depends(get_ctx)):
    return ctx.service("dq")


@router.get("/tables/{table_id}")
def table_view(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.table_view(user, table_id)


@router.post("/tables/{table_id}/suggest", status_code=202)
def suggest(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.suggest(user, table_id)


@router.post("/tables/{table_id}/accept")
def accept_all(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return {"accepted": svc.accept_all(user, table_id)}


@router.post("/tables/{table_id}/checks", status_code=201)
def add_check(table_id: int, body: CheckIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.add_check(user, table_id, body.model_dump())


@router.post("/tables/{table_id}/run", status_code=202)
def run_checks(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.run_checks(user, table_id)


@router.put("/tables/{table_id}/schedule")
def set_schedule(table_id: int, body: ScheduleIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return {"schedule": svc.set_schedule(user, table_id, body.cadence)}


@router.put("/tables/{table_id}/error-records")
def set_error_records(table_id: int, body: ErrorRecordsIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.set_options(user, table_id, body.model_dump())


@router.get("/tables/{table_id}/pipeline")
def pipeline(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.pipeline(user, table_id)


@router.put("/tables/{table_id}/pipeline")
def set_pipeline(table_id: int, body: PipelineIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.set_results_table(user, table_id, body.results_table)


@router.post("/tables/{table_id}/pipeline/collect", status_code=202)
def collect_pipeline(table_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.collect(user, table_id)


@router.get("/runs/{run_id}")
def get_run(run_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.get_run(user, run_id)


@router.patch("/rules/{rule_id}")
def update_rule(rule_id: int, body: RuleUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.update_rule(user, rule_id, body.model_dump(exclude_unset=True))


@router.delete("/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_rule(user, rule_id)


@router.get("/scores")
def scores(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.scores(user)


@router.get("/overview")
def overview(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.overview(user)


@router.get("/alerts")
def alerts(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.alerts(user)


@router.get("/rollups")
def rollups(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.rollups(user)


@router.get("/stats")
def stats(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.stats_by_table(user)


@router.post("/details", status_code=202)
def start_details(body: DetailsIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.start_details(user, body.source_system_id, body.container, body.schema_name)


@router.get("/details-runs")
def details_runs(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.details_runs(user)
