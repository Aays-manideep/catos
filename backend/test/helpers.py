"""
Shared test helpers.

Before the modular split there was one CatalogRepository. Now onboarding and catalog each have
their own. Many repository tests use both, so `Repos` puts them behind one object:
onboarding methods first, then catalog; summary() merges both.
"""

import app.admin.tables  # noqa: F401  (registers every module's tables, parents first)
import app.dq.tables  # noqa: F401
import app.core.audit  # noqa: F401  (the audit_log table)
from app.admin.repository import AdminRepository
from app.catalog.repository import CatalogRepository
from app.onboarding.repository import OnboardingRepository


def plain(params) -> list[dict]:
    """SQL parameters as {name, value}, whether the Databricks SDK is installed (objects) or not (dicts)."""
    return [p if isinstance(p, dict) else {"name": p.name, "value": p.value} for p in params]


class Repos:
    def __init__(self, db):
        self.db = db
        self.onboarding = OnboardingRepository(db)
        self.catalog = CatalogRepository(db)
        self.admin = AdminRepository(db)

    def __getattr__(self, name):
        for repo in (self.onboarding, self.catalog):
            if hasattr(repo, name):
                return getattr(repo, name)
        raise AttributeError(name)

    def summary(self) -> dict:
        return {**self.onboarding.summary(), **self.catalog.summary()}


ADMIN = "admin@test.local"


def make_settings(**overrides):
    """Settings for tests: never reads .env, no background scheduler, one known admin."""
    values = dict(modules="onboarding,catalog,admin", auth_mode="dev", dev_default_user=None,
                  admin_emails=ADMIN, scheduler_enabled=False, max_schemas_per_product=2,
                  app_name="metadata-connectors-test")
    values.update(overrides)
    try:
        from app.core.config import Settings
        return Settings(_env_file=None, **values)
    except ImportError:   # settings library missing in a bare environment
        from types import SimpleNamespace
        return SimpleNamespace(**values)


def make_client(tmp_path, as_user=ADMIN, **overrides):
    """The real app on a temporary database, with requests sent as `as_user` (dev sign-in header)."""
    from fastapi.testclient import TestClient
    from app.core.database import Database
    from app.main import create_app
    app = create_app(make_settings(**overrides), Database(str(tmp_path / "api.db")), start_background=False)
    return TestClient(app, headers={"X-Dev-User": as_user} if as_user else {})
