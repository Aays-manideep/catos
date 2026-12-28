"""
Admin repository: people, their roles, and which data products they own or steward.
"""

from typing import Iterable, Optional

import app.admin.tables  # noqa: F401  (registers this module's tables)
from app.core import events
from app.core.auth import PRODUCT_ROLES, ROLES, User
from app.core.database import Database
from app.core.timeutil import utcnow


def _forget_product(c, product_id: int) -> None:
    """A data product is being deleted (catalog): remove its owner/steward assignments."""
    c.execute("DELETE FROM product_assignments WHERE data_product_id = ?", (product_id,))


events.on("product.deleting", _forget_product)


class AdminRepository:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------------ reads
    def _user_row(self, c, user_id: int) -> Optional[dict]:
        row = c.row("SELECT * FROM users WHERE id = ?", (user_id,))
        if not row:
            return None
        row["roles"] = sorted(r["role"] for r in c.rows("SELECT role FROM user_roles WHERE user_id = ?", (user_id,)))
        assigned = c.rows("SELECT pa.data_product_id, pa.role, p.name FROM product_assignments pa "
                          "JOIN data_products p ON p.id = pa.data_product_id WHERE pa.user_id = ? ORDER BY p.name",
                          (user_id,))
        row["products"] = {role: [{"id": a["data_product_id"], "name": a["name"]} for a in assigned if a["role"] == role]
                           for role in PRODUCT_ROLES}
        return row

    def get_user(self, user_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            return self._user_row(c, user_id)

    def find_user_id(self, email: str) -> Optional[int]:
        with self.db.connect() as c:
            return c.scalar("SELECT id FROM users WHERE email = ?", (email.strip().lower(),))

    def list_users(self) -> list[dict]:
        with self.db.connect() as c:
            ids = [r["id"] for r in c.rows("SELECT id FROM users ORDER BY email")]
            return [self._user_row(c, i) for i in ids]

    def load_user(self, email: str) -> User:
        """The signed-in person as a User. Unknown or deactivated people get no roles."""
        email = email.strip().lower()
        with self.db.connect() as c:
            uid = c.scalar("SELECT id FROM users WHERE email = ? AND is_active = 1", (email,))
            if uid is None:
                return User(email=email)
            row = self._user_row(c, uid)
        return User(email=email, id=uid, display_name=row["display_name"], roles=set(row["roles"]),
                    owner_of={p["id"] for p in row["products"]["product_owner"]},
                    steward_of={p["id"] for p in row["products"]["data_steward"]})

    def count_admins(self, exclude_user_id: Optional[int] = None) -> int:
        with self.db.connect() as c:
            return c.scalar("SELECT COUNT(*) FROM user_roles ur JOIN users u ON u.id = ur.user_id "
                            "WHERE ur.role = 'admin' AND u.is_active = 1 AND u.id <> ?", (exclude_user_id or -1,))

    # ----------------------------------------------------------------- writes
    def create_user(self, email: str, display_name: Optional[str], roles: Iterable[str],
                    products: dict[str, Iterable[int]] | None = None) -> dict:
        with self.db.connect() as c:
            uid = c.insert("users", {"email": email.strip().lower(), "display_name": display_name,
                                     "is_active": 1, "created_at": utcnow()})
            self._write_roles(c, uid, roles, products or {})
        return self.get_user(uid)

    def update_user(self, user_id: int, *, display_name: Optional[str] = None, is_active: Optional[bool] = None,
                    roles: Optional[Iterable[str]] = None, products: dict[str, Iterable[int]] | None = None) -> dict:
        with self.db.connect() as c:
            if display_name is not None:
                c.execute("UPDATE users SET display_name = ? WHERE id = ?", (display_name, user_id))
            if is_active is not None:
                c.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if is_active else 0, user_id))
            if roles is not None:
                self._write_roles(c, user_id, roles, products if products is not None else self._products_of(c, user_id))
            elif products is not None:
                current = [r["role"] for r in c.rows("SELECT role FROM user_roles WHERE user_id = ?", (user_id,))]
                self._write_roles(c, user_id, current, products)
        return self.get_user(user_id)

    @staticmethod
    def _products_of(c, user_id: int) -> dict:
        rows = c.rows("SELECT data_product_id, role FROM product_assignments WHERE user_id = ?", (user_id,))
        return {role: [r["data_product_id"] for r in rows if r["role"] == role] for role in PRODUCT_ROLES}

    @staticmethod
    def _write_roles(c, user_id: int, roles: Iterable[str], products: dict) -> None:
        roles = sorted({r for r in roles if r in ROLES})
        c.execute("DELETE FROM user_roles WHERE user_id = ?", (user_id,))
        c.insert_many("user_roles", ("user_id", "role"), [(user_id, r) for r in roles])
        # product assignments only make sense for the product roles the person actually has
        c.execute("DELETE FROM product_assignments WHERE user_id = ?", (user_id,))
        c.insert_many("product_assignments", ("user_id", "data_product_id", "role"),
                      [(user_id, pid, role) for role in PRODUCT_ROLES if role in roles
                       for pid in sorted(set(products.get(role, [])))])

    def names_by_email(self) -> dict[str, str]:
        with self.db.connect() as c:
            return {r["email"]: r["display_name"] for r in
                    c.rows("SELECT email, display_name FROM users WHERE display_name IS NOT NULL")}

    def people_by_product(self) -> dict[int, dict[str, list[dict]]]:
        """Active owners and stewards of every data product: {product_id: {role: [{email, name}]}}."""
        with self.db.connect() as c:
            rows = c.rows("SELECT pa.data_product_id, pa.role, u.email, u.display_name FROM product_assignments pa "
                          "JOIN users u ON u.id = pa.user_id WHERE u.is_active = 1 ORDER BY u.email")
        out: dict[int, dict[str, list[dict]]] = {}
        for r in rows:
            out.setdefault(r["data_product_id"], {}).setdefault(r["role"], []).append(
                {"email": r["email"], "name": r["display_name"] or r["email"]})
        return out

    def add_assignment(self, user_id: int, product_id: int, role: str) -> None:
        with self.db.connect() as c:
            exists = c.scalar("SELECT COUNT(*) FROM product_assignments WHERE user_id = ? AND data_product_id = ? "
                              "AND role = ?", (user_id, product_id, role))
            if not exists:
                c.insert("product_assignments", {"user_id": user_id, "data_product_id": product_id, "role": role})

    def delete_user(self, user_id: int) -> bool:
        with self.db.connect() as c:
            c.execute("DELETE FROM product_assignments WHERE user_id = ?", (user_id,))
            c.execute("DELETE FROM user_roles WHERE user_id = ?", (user_id,))
            return c.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount > 0

    def ensure_admins(self, emails: Iterable[str]) -> list[str]:
        """Make sure every email in ADMIN_EMAILS exists, is active and has the admin role."""
        added = []
        for email in {e.strip().lower() for e in emails if e and e.strip()}:
            uid = self.find_user_id(email)
            if uid is None:
                self.create_user(email, None, ["admin"])
                added.append(email)
                continue
            with self.db.connect() as c:
                c.execute("UPDATE users SET is_active = 1 WHERE id = ?", (uid,))
                if not c.scalar("SELECT COUNT(*) FROM user_roles WHERE user_id = ? AND role = 'admin'", (uid,)):
                    c.insert("user_roles", {"user_id": uid, "role": "admin"})
                    added.append(email)
        return added
