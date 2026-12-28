"""
Admin API: sign-in info, people and roles.

  /api/me                    who is signed in, their roles and what they may do
  /api/roles                 the five roles, for the page
  /api/admin/users           add / edit / remove people (admins only)
  /api/dev/users             people to pick in "Acting as" (AUTH_MODE=dev only)
  /api/admin/audit           who changed what, newest first (admins only; the page exports it as CSV)
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.admin.models import UserIn, UserUpdate
from app.core.audit import PAGE_MAX as AUDIT_PAGE_MAX
from app.core.auth import User, require
from app.core.web import current_user, get_ctx


def _svc(ctx=Depends(get_ctx)):
    return ctx.service("admin")


router = APIRouter(prefix="/api", tags=["admin"])


@router.get("/me")
def me(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.me(user)


@router.get("/roles")
def roles(svc=Depends(_svc)):
    return svc.roles()


@router.get("/dev/users")
def dev_users(svc=Depends(_svc)):
    return svc.dev_users()


@router.get("/admin/users")
def list_users(user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.list_users(user)


@router.post("/admin/users", status_code=201)
def create_user(body: UserIn, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.create_user(user, body.email, body.display_name, body.roles, body.products.model_dump())


@router.patch("/admin/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, user: User = Depends(current_user), svc=Depends(_svc)):
    return svc.update_user(user, user_id, display_name=body.display_name, is_active=body.is_active,
                           roles=body.roles, products=body.products.model_dump() if body.products else None)


@router.delete("/admin/users/{user_id}", status_code=204)
def delete_user(user_id: int, user: User = Depends(current_user), svc=Depends(_svc)):
    svc.delete_user(user, user_id)


@router.get("/admin/audit")
def audit_log(actor: Optional[str] = None, action: Optional[str] = None, since: Optional[str] = None,
              until: Optional[str] = None, search: Optional[str] = None,
              limit: int = Query(100, ge=1, le=AUDIT_PAGE_MAX), offset: int = Query(0, ge=0),
              user: User = Depends(current_user), ctx=Depends(get_ctx)):
    """One page of the audit log. The first page also lists every action and person, for the filters."""
    require(user, "users.manage")
    out = ctx.audit.entries(actor=actor, action=action, since=since, until=until, search=search,
                            limit=limit, offset=offset)
    if offset == 0:
        out.update(actions=ctx.audit.actions(), actors=ctx.audit.actors())
    return out
