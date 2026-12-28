"""
Admin module: people, roles and sign-in. Always on.

  roles      admin, product owner, data steward, data engineer, data analyst (see app/core/auth.py)
  sign-in    AUTH_MODE=dev  -> "Acting as" switcher on your laptop
             AUTH_MODE=easyauth -> Microsoft sign-in through Azure App Service
  bootstrap  ADMIN_EMAILS=a@x.com,b@x.com are made admins on every start
"""

import logging

from app.core.modules import Module

log = logging.getLogger("uvicorn.error")


def _setup(ctx):
    from app.admin.repository import AdminRepository
    from app.admin.service import AdminService
    repo = AdminRepository(ctx.db)
    catalog = ctx.service("catalog")
    svc = AdminService(repo,
                       product_exists=catalog.repo.product_exists if catalog else (lambda pid: False),
                       auth_mode=ctx.settings.auth_mode)
    ctx.services["admin"] = svc
    if catalog:
        catalog.after_create.append(svc.owner_of_new_product)
        catalog.people_by_product = repo.people_by_product   # owners and stewards shown on every table
        catalog.names_by_email = repo.names_by_email         # names of people named as a table's owners
    added = repo.ensure_admins((ctx.settings.admin_emails or "").split(","))
    if added:
        log.info("Admins from ADMIN_EMAILS: %s", ", ".join(added))
    if repo.count_admins() == 0:
        log.warning("Nobody is an admin yet. Set ADMIN_EMAILS=you@company.com in .env and restart.")


def _router():
    from app.admin.router import router
    return router


def _summary(ctx):
    users = ctx.service("admin").repo.list_users()
    return {"people": sum(1 for u in users if u["is_active"])}


MODULE = Module(
    name="admin",
    title="Admin",
    requires=("catalog",),
    description="People, roles and sign-in.",
    setup=_setup, router=_router, summary=_summary,
)
