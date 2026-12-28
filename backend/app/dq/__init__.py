"""
Data quality module (Databricks DQX).

DQX needs Spark, so CatOS doesn't run it itself: it starts the notebook backend/dqx/catos_dqx.py as a
one-time Databricks job run and reads what the notebook returns. The DQX profiler suggests checks;
a data steward or engineer accepts them; running them gives the table a score (% of rows with no errors).
Tables: dq_rules, dq_runs (see tables.py). Permission: "dq.manage" (admin, data engineer,
data stewards for their products). Turn on with MODULES=...,dq; set DQX_NOTEBOOK_PATH (and DQX_CLUSTER_ID
for a cluster instead of serverless).
"""

from app.core.modules import Module


def _setup(ctx):
    from app.core.errors import BadRequest
    from app.dq.repository import DqRepository
    from app.dq.runner import DatabricksRunner, FakeRunner
    from app.dq.service import DqService

    repo = DqRepository(ctx.db)
    repo.fill_dimensions()      # checks saved before dimensions existed get one (once; then nothing to do)
    onboarding = ctx.service("onboarding")
    runners: dict = {}

    def runner_for(source_type: str):
        if source_type not in runners:
            if source_type == "unity":
                runners["unity"] = DatabricksRunner.from_settings(ctx.settings)   # raises if not set up
            elif source_type == "fake":
                runners["fake"] = FakeRunner(repo.columns_of)
            else:
                names = {"snowflake": "Snowflake", "adls": "Azure Storage", "sqlserver": "SQL Server",
                         "postgres": "PostgreSQL"}
                raise BadRequest(f"DQX runs on Databricks (Unity Catalog) tables. This table is in "
                                 f"{names.get(source_type, source_type)}.")
        return runners[source_type]

    def source_type_of(source_id: int) -> str:
        return (onboarding.repo.get_source(source_id) or {}).get("source_type") or ""

    ctx.services["dq"] = DqService(repo, ctx.service("catalog"), runner_for, source_type_of,
                                   grace_seconds=getattr(ctx.settings, "dqx_timeout_seconds", 3600) + 600)
    # the product onboarding checklist asks DQ about profiling, checks and scores
    lifecycle = ctx.services.get("lifecycle")
    if lifecycle is not None:
        lifecycle.quality_of = ctx.services["dq"].quality_summary
        lifecycle.quality_sources = {"unity", "fake"}
        lifecycle.sample_fraction = getattr(ctx.settings, "dqx_sample_fraction", 0.3)   # same default as the runner
        lifecycle.quality_setup = ctx.services["dq"]._setup     # can DQX run here? (a plain reason if not)
        lifecycle.freshness_of = lambda: {(r["source_system_id"], r["table_full_name"]): r for r in repo.all_stats()}


def _startup(ctx):
    if not getattr(ctx.settings, "scheduler_enabled", True):
        return
    from app.dq.scheduler import DqScheduler
    svc = ctx.service("dq")
    svc.scheduler = DqScheduler(svc, max_sleep_seconds=getattr(ctx.settings, "scheduler_max_sleep_seconds", 21600))
    svc.on_schedule_change = svc.scheduler.wake
    svc.scheduler.start()


def _shutdown(ctx):
    svc = ctx.service("dq")
    if getattr(svc, "scheduler", None) is not None:
        svc.scheduler.stop()
        svc.scheduler = None


def _router():
    from app.dq.router import router
    return router


def _summary(ctx):
    rows = ctx.service("dq").repo.rule_counts()
    return {"dq_tables": len(rows), "dq_checks": sum(int(r["active"] or 0) for r in rows)}


MODULE = Module(
    name="dq",
    title="Data quality",
    requires=("catalog",),
    description="Checks suggested by the DQX profiler, run as Databricks jobs; a score per table.",
    setup=_setup, router=_router, summary=_summary, on_startup=_startup, on_shutdown=_shutdown,
)
