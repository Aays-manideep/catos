"""
Onboarding module: connecting data.

Register sources (Unity Catalog, Snowflake, ADLS), schedule which schemas to scan and how often,
run scans, and review each scan's changes before they reach the catalog (verify / reject).

  repository.py   SQL for sources, schedules, scan runs and scanned metadata
  scanner.py      one scan of one schema, saved as "pending"
  scheduler.py    background thread that runs scans when they are due
  service.py      the rules + permission checks (testable without a web server)
  router.py       the HTTP endpoints
"""

from app.core.modules import Module


def _setup(ctx):
    from app.onboarding.repository import OnboardingRepository
    from app.onboarding.scanner import Scanner
    from app.onboarding.service import OnboardingService
    repo = OnboardingRepository(ctx.db)
    ctx.services["onboarding"] = OnboardingService(repo, Scanner(repo))


def _startup(ctx):
    svc = ctx.service("onboarding")
    svc.repo.fail_stale_runs()   # scans cut off by a restart
    s = ctx.settings
    if s.scheduler_enabled:
        from app.onboarding.scheduler import CadenceScheduler
        svc.scheduler = CadenceScheduler(svc.repo, svc.scanner, s.scheduler_interval_seconds,
                                         s.scheduler_max_sleep_seconds)
        svc.scheduler.start()


def _shutdown(ctx):
    svc = ctx.service("onboarding")
    if svc.scheduler is not None:
        svc.scheduler.stop()
        svc.scheduler = None


def _router():
    from app.onboarding.router import routes
    return routes()


def _summary(ctx):
    return ctx.service("onboarding").repo.summary()


MODULE = Module(
    name="onboarding",
    title="Onboarding",
    description="Connect sources, schedule and run scans, review and verify changes.",
    setup=_setup, router=_router, on_startup=_startup, on_shutdown=_shutdown, summary=_summary,
)
