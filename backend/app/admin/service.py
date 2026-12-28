"""
Admin service: who can use the app and what they can do.

Safety rules:
  - you can't remove your own admin role, deactivate yourself or delete yourself
  - there is always at least one active admin
  - the emails in ADMIN_EMAILS are made admins on every start, so nobody gets locked out
"""

import re
from typing import Callable, Optional

from app.core.audit import no_audit
from app.core.auth import PRODUCT_ROLES, ROLES, User, permissions_for, require
from app.core.database import DuplicateError, atomic
from app.core.errors import BadRequest, Conflict, NotFound
from app.admin.repository import AdminRepository

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AdminService:
    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: AdminRepository, product_exists: Callable[[int], bool] = lambda pid: False,
                 auth_mode: str = "dev"):
        self.repo = repo
        self.product_exists = product_exists
        self.auth_mode = auth_mode

    # -------------------------------------------------------------- sign-in
    def load_user(self, email: str) -> User:
        return self.repo.load_user(email)

    def me(self, user: User) -> dict:
        return {
            "email": user.email or None,
            "display_name": user.display_name,
            "known": user.id is not None,
            "roles": sorted(user.roles),
            "owner_of": sorted(user.owner_of),
            "steward_of": sorted(user.steward_of),
            "permissions": permissions_for(user),
            "auth_mode": self.auth_mode,
        }

    def roles(self) -> list[dict]:
        """The five roles, each with what it may do: True, "scoped" (own products only) or False."""
        return [{"key": k, "label": label, "description": desc, "per_product": k in PRODUCT_ROLES,
                 "permissions": permissions_for(User(email="", roles={k}))}
                for k, (label, desc) in ROLES.items()]

    def dev_users(self) -> list[dict]:
        """For the "Acting as" switcher on a laptop. Never available with real sign-in."""
        if self.auth_mode != "dev":
            raise NotFound("Not available")
        return [{"email": u["email"], "display_name": u["display_name"], "roles": u["roles"]}
                for u in self.repo.list_users() if u["is_active"]]

    # --------------------------------------------------------------- people
    def list_users(self, user: User) -> list[dict]:
        require(user, "users.manage")
        return self.repo.list_users()

    def _clean_roles(self, roles) -> list[str]:
        unknown = [r for r in roles if r not in ROLES]
        if unknown:
            raise BadRequest(f"Unknown role(s): {', '.join(unknown)}. Roles: {', '.join(ROLES)}")
        return sorted(set(roles))

    def _clean_products(self, roles: list[str], products: Optional[dict]) -> dict:
        products = products or {}
        clean = {}
        for role in PRODUCT_ROLES:
            ids = sorted(set(products.get(role) or []))
            if ids and role not in roles:
                raise BadRequest(f"Give the {ROLES[role][0].lower()} role before assigning products to it")
            missing = [i for i in ids if not self.product_exists(i)]
            if missing:
                raise NotFound(f"Data product {missing[0]} not found")
            clean[role] = ids
        return clean

    @atomic
    def create_user(self, user: User, email: str, display_name: Optional[str] = None,
                    roles: list[str] = (), products: Optional[dict] = None) -> dict:
        require(user, "users.manage")
        email = email.strip().lower()
        if not EMAIL.match(email):
            raise BadRequest(f"'{email}' doesn't look like an email address")
        roles = self._clean_roles(roles)
        clean = self._clean_products(roles, products)
        try:
            created = self.repo.create_user(email, (display_name or "").strip() or None, roles, clean)
        except DuplicateError as exc:
            raise Conflict(f"{email} is already added") from exc
        self.audit(user, "user.create", "user", created.get("id"), email,
                   {"roles": roles, **({"products": {r: ids for r, ids in clean.items() if ids}} if any(clean.values()) else {})})
        return created

    def _target(self, user_id: int) -> dict:
        target = self.repo.get_user(user_id)
        if not target:
            raise NotFound(f"Person {user_id} not found")
        return target

    def _would_leave_no_admin(self, target: dict) -> bool:
        return "admin" in target["roles"] and target["is_active"] and self.repo.count_admins(target["id"]) == 0

    @atomic
    def update_user(self, user: User, user_id: int, display_name: Optional[str] = None,
                    is_active: Optional[bool] = None, roles: Optional[list[str]] = None,
                    products: Optional[dict] = None) -> dict:
        require(user, "users.manage")
        target = self._target(user_id)
        itself = target["id"] == user.id
        losing_admin = (roles is not None and "admin" not in roles) or is_active is False
        if losing_admin and "admin" in target["roles"]:
            if itself:
                raise Conflict("You can't remove your own admin access. Ask another admin.")
            if self._would_leave_no_admin(target):
                raise Conflict("This is the last admin. Make someone else an admin first.")
        if is_active is False and itself:
            raise Conflict("You can't deactivate yourself.")
        new_roles = self._clean_roles(roles) if roles is not None else target["roles"]
        clean = None
        if products is not None or roles is not None:
            current = {r: [p["id"] for p in target["products"][r]] for r in PRODUCT_ROLES}
            wanted = products if products is not None else {r: ids for r, ids in current.items() if r in new_roles}
            clean = self._clean_products(new_roles, wanted)
        updated = self.repo.update_user(user_id, display_name=display_name.strip() if display_name is not None else None,
                                        is_active=is_active, roles=new_roles if roles is not None else None,
                                        products=clean)
        before = {"roles": target["roles"], "active": bool(target["is_active"]),
                  "products": {r: [p["id"] for p in target["products"][r]] for r in PRODUCT_ROLES}}
        after = {"roles": updated["roles"], "active": bool(updated["is_active"]),
                 "products": {r: [p["id"] for p in updated["products"][r]] for r in PRODUCT_ROLES}}
        changed = {k: {"from": before[k], "to": after[k]} for k in before if before[k] != after[k]}
        if display_name is not None and display_name.strip() != (target.get("display_name") or ""):
            changed["name"] = {"from": target.get("display_name"), "to": display_name.strip()}
        if changed:
            self.audit(user, "user.update", "user", user_id, target["email"], changed)
        return updated

    @atomic
    def delete_user(self, user: User, user_id: int) -> None:
        require(user, "users.manage")
        target = self._target(user_id)
        if target["id"] == user.id:
            raise Conflict("You can't remove yourself.")
        if self._would_leave_no_admin(target):
            raise Conflict("This is the last admin. Make someone else an admin first.")
        self.repo.delete_user(user_id)
        self.audit(user, "user.delete", "user", user_id, target["email"], {"roles": target["roles"]})

    # ---------------------------------------------------------------- hooks
    def owner_of_new_product(self, user: User, product: dict) -> None:
        """A product owner who creates a data product becomes its owner."""
        if user.id is not None and "product_owner" in user.roles:
            self.repo.add_assignment(user.id, product["id"], "product_owner")
