"""
Admin tables: people, their roles, and which data products they own or steward.

  users                 one row per person (work email, as Microsoft sign-in reports it)
  user_roles            admin / product_owner / data_steward / data_engineer / data_analyst
  product_assignments   "this person is product owner / data steward of this data product"
"""

import app.catalog.tables  # noqa: F401  (data_products must exist first)
from app.core.database import register_tables

TABLES = [
    ("users", """
    id           {PK},
    email        {NAME} NOT NULL UNIQUE,      -- stored lower-case
    display_name {NAME},
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   {TS} NOT NULL"""),
    ("user_roles", """
    id      {PK},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role    {CODE} NOT NULL,
    UNIQUE (user_id, role)"""),
    ("product_assignments", """
    id              {PK},
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    data_product_id INTEGER NOT NULL REFERENCES data_products(id) {CASCADE},
    role            {CODE} NOT NULL,          -- product_owner / data_steward
    UNIQUE (user_id, data_product_id, role)"""),
]

INDEXES = [("ix_assign_product", "product_assignments", "data_product_id")]

register_tables(TABLES, INDEXES)
