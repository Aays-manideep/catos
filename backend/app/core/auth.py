"""
Roles and permissions.

Roles (a person can have several):
  admin           manages everything, including people and roles
  product_owner   manages the data products they own   (placeholder for now)
  data_steward    reviews scans and looks after quality for the products they steward
  data_engineer   connects sources, schedules and runs scans, verifies scans
  data_analyst    reads the catalog and data products

"Scoped" means the role applies only to the data products an admin assigned to that person.

Who is signed in:
  AUTH_MODE=easyauth  Azure App Service sign-in (Microsoft account) sets X-MS-CLIENT-PRINCIPAL-NAME
  AUTH_MODE=dev       your laptop: the page's "Acting as" switcher sets X-Dev-User (testing only)
"""

import base64
import binascii
import json
from dataclasses import dataclass, field
from typing import Iterable, Optional, Union

from app.core.errors import Forbidden

ROLES = {
    "admin": ("Admin", "Manages everything, including people and roles."),
    "product_owner": ("Product owner", "Manages the data products they own."),
    "data_steward": ("Data steward", "Reviews scans, looks after quality, and reviews and certifies the products they steward."),
    "data_engineer": ("Data engineer", "Connects sources, schedules and runs scans, verifies scans."),
    "data_analyst": ("Data analyst", "Reads the catalog and data products."),
}
PRODUCT_ROLES = ("product_owner", "data_steward")   # the roles that are tied to specific products

ALL = set(ROLES)
# permission -> (roles that have it everywhere, role(s) that have it only for their assigned products)
PERMISSIONS: dict[str, tuple[set, Union[str, tuple, None]]] = {
    "catalog.view":    (ALL, None),
    "users.manage":    ({"admin"}, None),
    "sources.manage":  ({"admin", "data_engineer"}, None),   # sources, schedules, run scans
    "scans.verify":    ({"admin", "data_engineer"}, "data_steward"),
    "products.create": ({"admin", "product_owner"}, None),
    "products.manage": ({"admin"}, "product_owner"),
    "products.certify": ({"admin"}, "data_steward"),        # review a published product; certify or send it back
    "domains.manage":  ({"admin"}, None),
    "access.decide":   ({"admin"}, "product_owner"),
    "dq.manage":       ({"admin", "data_engineer"}, "data_steward"),
    # describe tables and columns, set badges, tags and table owners
    "catalog.curate":  ({"admin"}, ("product_owner", "data_steward")),
    # the business glossary is one list for the whole company: stewards keep it, whatever their products
    "glossary.manage": ({"admin", "data_steward"}, None),
}
ACTIONS = {
    "catalog.view": "view the catalog",
    "users.manage": "manage people and roles",
    "sources.manage": "manage sources, schedules and scans",
    "scans.verify": "verify or reject this scan",
    "products.create": "create data products",
    "products.manage": "change this data product",
    "products.certify": "review and certify this data product",
    "domains.manage": "manage domains",
    "access.decide": "approve or decline this access request",
    "dq.manage": "manage data quality",
    "catalog.curate": "edit this table's description, badge, tags or owners",
    "glossary.manage": "add or change business glossary terms",
}


@dataclass
class User:
    email: str
    id: Optional[int] = None
    display_name: Optional[str] = None
    roles: set = field(default_factory=set)
    owner_of: set = field(default_factory=set)      # product ids
    steward_of: set = field(default_factory=set)    # product ids

    def scoped_products(self, role: str) -> set:
        return self.owner_of if role == "product_owner" else self.steward_of if role == "data_steward" else set()


def can(user: Optional[User], permission: str, product_ids: Iterable[int] = ()) -> bool:
    """True if the person may do this. product_ids = the data products the thing belongs to."""
    if user is None or not user.roles:
        return False
    everywhere, scoped = PERMISSIONS[permission]
    if user.roles & everywhere:
        return True
    ids = set(product_ids)
    return any(role in user.roles and ids & user.scoped_products(role) for role in _scoped(scoped))


def _scoped(scoped) -> tuple:
    """The per-product role(s) of a permission, always as a tuple."""
    return () if not scoped else (scoped,) if isinstance(scoped, str) else tuple(scoped)


def require(user: Optional[User], permission: str, product_ids: Iterable[int] = ()) -> None:
    if not can(user, permission, product_ids):
        if user is None or not user.roles:
            raise Forbidden("You don't have access yet. Ask an admin to add you and give you a role.")
        raise Forbidden(f"Your role can't {ACTIONS[permission]}.")


def permissions_for(user: Optional[User]) -> dict:
    """For the page: True = everywhere, "scoped" = only their products, False = not allowed."""
    out = {}
    for name, (everywhere, scoped) in PERMISSIONS.items():
        if user and user.roles & everywhere:
            out[name] = True
        elif user and any(role in user.roles for role in _scoped(scoped)):
            out[name] = "scoped"
        else:
            out[name] = False
    return out


AUTH_MODES = ("dev", "swa", "easyauth")


def _principal(headers) -> Optional[dict]:
    """The base64 JSON in x-ms-client-principal (added by Azure, never by the browser)."""
    raw = headers.get("x-ms-client-principal")
    if not raw:
        return None
    try:
        return json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))
    except (ValueError, binascii.Error):
        return None


def _email_from_principal(p: dict) -> Optional[str]:
    # Static Web Apps: {"identityProvider": "aad", "userDetails": "name@company.com", "userRoles": [...]}
    if p.get("userDetails"):
        return p["userDetails"]
    # App Service: {"auth_typ": "aad", "name_typ": "...", "claims": [{"typ": ..., "val": ...}]}
    claims = {c.get("typ"): c.get("val") for c in p.get("claims", []) if isinstance(c, dict)}
    for key in ("email", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
                p.get("name_typ"), "preferred_username", "name"):
        if key and claims.get(key) and "@" in claims[key] and "#ext#" not in claims[key].lower():
            return claims[key]
    return None


def guest_email(name: Optional[str]) -> Optional[str]:
    """A guest's directory name back to their own email: john_gmail.com#EXT#@aays.onmicrosoft.com -> john@gmail.com."""
    if not name or "#ext#" not in name.lower():
        return None
    local = name[: name.lower().index("#ext#")]
    if "_" not in local:
        return None
    user, domain = local.rsplit("_", 1)
    return f"{user}@{domain}" if "." in domain else None


def signed_in_email(headers, auth_mode: str, dev_default: Optional[str]) -> Optional[str]:
    """Read who is signed in from the request headers (case-insensitive mapping).

    dev       the page's "Switch person" menu sends X-Dev-User (laptop testing only)
    swa       Azure Static Web Apps signs people in and forwards /api calls with x-ms-client-principal
    easyauth  App Service sign-in in front of this backend: x-ms-client-principal-name (or the principal)
    """
    if auth_mode == "swa":
        p = _principal(headers)
        if p and "authenticated" in (p.get("userRoles") or ["authenticated"]):
            value = _email_from_principal(p)
        else:
            value = None
    elif auth_mode == "easyauth":
        p = _principal(headers)
        name = headers.get("x-ms-client-principal-name")
        if name and "@" in name and "#ext#" not in name.lower():
            value = name
        else:   # a guest (or no name header): their real email from the sign-in claims
            value = (p and _email_from_principal(p)) or guest_email(name) or name
    else:
        value = headers.get("x-dev-user") or dev_default
    return value.strip().lower() if value else None
