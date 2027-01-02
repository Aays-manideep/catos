"""
Fill your LOCAL CatOS with the Loomstead demo company, so every page has something real-looking to show on a
laptop: lines of business, domains and subdomains, data products in every status, tables with descriptions,
reports, lineage, glossary terms, SLAs, quality checks and their run history.

Run from the backend folder, with the venv on:

    python -m tools.seed_demo            # adds the demo (once; running it again says it's already there)
    python -m tools.seed_demo --reset    # removes the demo source first, then adds it again

Then add this line to backend\\.env, so the demo catalog stays visible to rescans and lineage:

    DEMO_DATA=true

It only ever writes to a local SQLite database. If .env points at Azure SQL it stops without touching anything.
Everything it makes is invented (a clothing company called Loomstead); nothing reaches Databricks or Power BI.
"""

import argparse
import os
import sys
import time

os.environ.setdefault("DEMO_DATA", "true")        # this run sees the demo catalog, whatever .env says

SOURCE = "Loomstead demo"
CAT = "loomstead_demo"

DOMAINS = {   # line of business -> domain -> subdomains
    "Supply": {"Supply chain": ["Suppliers", "Materials"], "Inventory": ["Stock levels", "Warehousing"],
               "Demand planning": ["Forecasting"]},
    "Finance": {"General ledger": [], "Billing": []},
    "Customer": {"CRM": [], "Orders": [], "Customer analytics": []},
}

ABOUT = {   # domain -> (owner, description)
    "Supply": ("priya@example.com", "Everything from buying material to having stock in the right store: suppliers, plants, inventory and planning."),
    "Finance": ("arjun@example.com", "The ledger, budgets and billing behind the monthly close."),
    "Customer": ("sara@example.com", "Who buys, what they order and how they feel about it, across stores and online."),
    "Supply chain": ("priya@example.com", "Who supplies what, and the master list of materials everyone joins to."),
    "Inventory": ("kiran@example.com", "What is in stock, where it sits and how long it will last."),
    "Demand planning": ("kiran@example.com", "How much will sell, and what to order because of it."),
    "Stock levels": ("kiran@example.com", "Units on hand, units promised and weeks of cover per style and plant."),
    "Warehousing": ("kiran@example.com", "Warehouses, moves between plants and stock counts."),
    "Suppliers": ("priya@example.com", "Suppliers, their lead times and how reliably they deliver."),
    "Materials": ("priya@example.com", "Materials, styles, colours and sizes."),
    "Forecasting": ("kiran@example.com", "Weekly demand forecasts and how accurate they turned out."),
    "General ledger": ("arjun@example.com", "Postings, accounts and cost centres."),
    "Billing": ("arjun@example.com", "Invoices and payments."),
    "CRM": ("sara@example.com", "Accounts, contacts, cases and campaigns from Salesforce."),
    "Orders": ("sara@example.com", "Orders, lines, shipments and returns."),
    "Customer analytics": ("sara@example.com", "The combined view of each customer."),
}

PRODUCTS = [   # name, type, domain, status, purpose, tables (schema.table)
    ("Inventory Health", "gold", "Stock levels", "certified",
     "Is there enough stock of each style, in the right place, for the coming weeks?",
     ["gold_supply.inventory_health", "gold_supply.stock_cover_by_style", "sap_inventory.stock_levels",
      "demand_planning.safety_stock", "reports.inventory_health_dashboard"]),
    ("Material Master", "source_system", "Materials", "certified",
     "The one list of materials, styles, plants, colours and sizes everyone joins to.",
     ["sap_master_data.materials", "sap_master_data.styles", "sap_master_data.plants",
      "sap_master_data.colour_codes", "sap_master_data.size_grid"]),
    ("Supplier Performance", "gold", "Suppliers", "published",
     "Which suppliers deliver on time and in full, month by month?",
     ["gold_supply.supplier_otif", "sap_master_data.suppliers", "sap_inventory.goods_movements"]),
    ("Demand Forecast", "analytical", "Forecasting", "published",
     "How much of each material will sell, and how good were past forecasts?",
     ["demand_planning.forecasts", "demand_planning.forecast_accuracy", "demand_planning.replenishment_plan",
      "reports.demand_vs_forecast"]),
    ("Warehouse Operations", "silver", "Warehousing", "draft",
     "Stock moves between plants and how accurate the counts are.",
     ["sap_inventory.warehouses", "sap_inventory.stock_transfers", "sap_inventory.cycle_counts"]),
    ("Customer 360", "gold", "Customer analytics", "certified",
     "Everything about a customer in one row: orders, returns, service cases and loyalty.",
     ["gold_customer.customer_360", "gold_customer.customer_lifetime_value", "reports.customer_360_overview"]),
    ("CRM Raw", "bronze", "CRM", "draft",
     "Salesforce accounts, contacts, deals, cases and campaigns as they arrive.",
     ["salesforce_crm.accounts", "salesforce_crm.contacts", "salesforce_crm.opportunities",
      "salesforce_crm.cases", "salesforce_crm.campaigns"]),
    ("Order to Cash", "silver", "Orders", "published",
     "Every order from placement to shipment, return and invoice.",
     ["oracle_orders.sales_orders", "oracle_orders.order_lines", "oracle_orders.shipments",
      "oracle_orders.returns", "oracle_orders.invoices"]),
    ("Financial Close", "gold", "General ledger", "draft",
     "Ledger postings and budgets behind the monthly P&L.",
     ["finance_ledger.gl_entries", "finance_ledger.gl_accounts", "finance_ledger.cost_centres",
      "finance_ledger.budgets", "reports.monthly_pnl"]),
]

GLOSSARY = [   # term, definition, columns (schema.table.column)
    ("Weeks of cover", "How many weeks the available stock lasts at the forecast rate of sale. Below 2 is a risk of "
     "running out; above 12 is overstock.", ["gold_supply.inventory_health.weeks_of_cover",
                                              "gold_supply.stock_cover_by_style.weeks_of_cover"]),
    ("Available stock", "Units on hand minus units already promised to open orders.",
     ["gold_supply.inventory_health.qty_available"]),
    ("Safety stock", "The buffer of units kept so a normal spike in demand doesn't empty the shelf.",
     ["demand_planning.safety_stock.target_units"]),
    ("On time in full (OTIF)", "Share of purchase orders delivered by the agreed date with every unit ordered.",
     ["gold_supply.supplier_otif.on_time_in_full_pct"]),
    ("Material", "A sellable item: one style in one colour and one size, with its own SAP number.",
     ["sap_master_data.materials.material_id", "sap_inventory.stock_levels.material_id",
      "oracle_orders.order_lines.material_id"]),
    ("Plant", "A place that holds stock: a distribution centre, store or outlet.",
     ["sap_master_data.plants.plant_id", "sap_inventory.stock_levels.plant_id"]),
    ("Order value", "What the customer pays for an order, in INR, tax included, before returns.",
     ["oracle_orders.sales_orders.order_total"]),
    ("Net sales", "Sales less returns and discounts, in INR.", ["gold_customer.customer_360.net_sales_12m"]),
    ("Return rate", "Returned units divided by ordered units over the same period.",
     ["gold_customer.customer_360.return_rate"]),
    ("Customer lifetime value", "The value a customer is expected to bring over the next three years.",
     ["gold_customer.customer_lifetime_value.predicted_clv"]),
    ("Forecast accuracy", "100% minus the absolute forecast error as a share of what actually sold.",
     ["demand_planning.forecast_accuracy.abs_error_pct"]),
]

CHECKED = {   # schema.table -> extra checks besides the suggested ones (they run 3 times for a history)
    "gold_supply.inventory_health": [{"kind": "filled", "column": "material_id"},
                                      {"kind": "between", "column": "weeks_of_cover", "min_limit": 0, "max_limit": 52}],
    "sap_inventory.stock_levels": [{"kind": "filled", "column": "plant_id"}],
    "sap_master_data.materials": [{"kind": "unique", "columns": ["material_id"]}],
    "oracle_orders.sales_orders": [{"kind": "one_of", "column": "channel", "allowed": ["store", "web", "marketplace", "wholesale"]},
                                   # custom rule against another schema: every order's account is in the CRM
                                   {"kind": "match", "match": "keys", "columns": ["account_id"], "ref": "salesforce_crm.accounts",
                                    "ref_columns": ["account_id"]},
                                   # one rule over two tables: each order's total is the sum of its lines
                                   {"kind": "match", "match": "condition", "ref": "oracle_orders.order_lines",
                                    "columns": ["order_id"], "ref_columns": ["order_id"],
                                    "parts": [{"column": "order_total", "operator": "=", "ref_column": "line_total",
                                               "agg": "sum", "tolerance_pct": 0.5}]}],
    "oracle_orders.order_lines": [{"kind": "filled", "column": "material_id"},
                                  {"kind": "match", "match": "keys", "columns": ["material_id"], "ref": "sap_master_data.materials",
                                   "ref_columns": ["material_id"]},
                                  # custom rule combining two conditions
                                  {"kind": "combine", "join": "and", "dimension": "accuracy",
                                   "description": "quantity is 1 to 500 and the line total is at least the unit price",
                                   "parts": [{"kind": "between", "column": "quantity", "min_limit": 1, "max_limit": 500},
                                             {"kind": "compare", "column": "line_total", "operator": ">=", "other_column": "unit_price"}]}],
    "gold_customer.customer_360": [{"kind": "between", "column": "return_rate", "min_limit": 0, "max_limit": 1},
                                   # across schemas: the gold table's loyalty tier agrees with the CRM's
                                   {"kind": "match", "match": "condition", "ref": "salesforce_crm.contacts",
                                    "columns": ["customer_id"], "ref_columns": ["contact_id"],
                                    "parts": [{"column": "loyalty_tier", "operator": "=", "ref_column": "loyalty_tier"}]}],
    "demand_planning.forecasts": [{"kind": "filled", "column": "forecast_units"}],
    "finance_ledger.gl_entries": [{"kind": "filled", "column": "gl_account"},
                                  {"kind": "match", "match": "totals", "column": "amount", "ref": "oracle_orders.invoices",
                                   "ref_column": "amount", "tolerance_pct": 1, "criticality": "warn"}],
}

PEOPLE = [("priya@example.com", "Priya Raman", ["data_steward"]), ("kiran@example.com", "Kiran Rao", ["product_owner"]),
          ("arjun@example.com", "Arjun Mehta", ["data_analyst"]), ("sara@example.com", "Sara Thomas", ["data_engineer"])]


def build():
    try:
        from app.core.config import Settings
    except ImportError:
        sys.exit("Run this inside backend\\.venv:  .venv\\Scripts\\activate  then  python -m tools.seed_demo")
    from app.core.database import make_database
    from app.main import create_app
    env = Settings()
    if env.database_backend != "sqlite":
        sys.exit("Stopped: .env points at Azure SQL. The demo is for your local SQLite database only.")
    admin = (env.admin_emails.split(",")[0].strip() if env.admin_emails else "") or "admin@example.com"
    settings = Settings(auth_mode="dev", dev_default_user=None, scheduler_enabled=False, admin_emails=admin,
                        modules="onboarding,catalog,admin,dq", enable_fake_source=True, demo_data=True)
    from app.core.connectors import fake
    fake._demo_on = lambda: True                    # the connector reads the global settings; this run wants the demo
    app = create_app(settings, make_database(settings), start_background=False)
    app.state.ctx.service("dq").runner_for("fake").delay = 0      # sample quality results at once
    from fastapi.testclient import TestClient
    return TestClient(app, headers={"X-Dev-User": admin}), admin, settings


def ok(r, what):
    """The response's JSON, or None (and a line saying what went wrong) when the call was refused."""
    try:
        body = r.json()
    except Exception:              # 204 No Content and the like
        body = {}
    if r.status_code >= 300:
        detail = body.get("detail") if isinstance(body, dict) else body
        print(f"  ! {what}: {r.status_code} {str(detail)[:200]}")
        return None
    return body


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="remove the demo source first, then add it again")
    args = ap.parse_args()
    c, admin, settings = build()
    print(f"Local database: {settings.database_path}   (acting as {admin})")

    existing = next((s for s in c.get("/api/sources").json() if s["name"] == SOURCE), None)
    if existing and not args.reset:
        print("The demo is already there. Run with --reset to rebuild it.")
        return
    if existing:
        ok(c.delete(f"/api/sources/{existing['id']}"), "remove the old demo")
        for p in c.get("/api/data-products").json():
            if p["name"] in {x[0] for x in PRODUCTS}:
                c.delete(f"/api/data-products/{p['id']}")
        print("Removed the old demo source and its products.")

    # 1. the source, one schedule per schema, scanned and approved
    from app.core.connectors import demo_data as demo
    src = ok(c.post("/api/sources", json={"name": SOURCE, "source_type": "fake"}), "add the source")
    schemas = list(demo.TABLES) + list(demo.REPORTS)
    for schema in schemas:
        sched = ok(c.post("/api/schedules", json={"source_system_id": src["id"], "container": CAT, "schema_name": schema,
                                                  "cadence": "manual"}), f"schedule {schema}")
        if sched:
            c.post(f"/api/schedules/{sched['id']}/scan")
    for run in c.get("/api/scans").json():
        if run.get("review_status") == "pending":
            c.post(f"/api/scans/{run['id']}/verify")
    tables = {t["full_name"]: t for t in c.get("/api/catalog/tables").json() if t["full_name"].startswith(CAT + ".")}
    tid = lambda short: tables[f"{CAT}.{short}"]["id"]          # noqa: E731
    print(f"1. Scanned {len(schemas)} schemas: {len(tables)} tables and reports")

    # 2. people
    for email, name, roles in PEOPLE:
        c.post("/api/admin/users", json={"email": email, "display_name": name, "roles": roles})

    # 3. lines of business > domains > subdomains
    have = {d["name"]: d for d in c.get("/api/domains").json()}
    ids = {}
    def domain(name, parent=None):
        if name in have:
            ids[name] = have[name]["id"]
        else:
            owner, about = ABOUT.get(name, (None, None))
            d = ok(c.post("/api/domains", json={"name": name, "owner": owner, "description": about, **({"parent_id": ids[parent]} if parent else {})}), f"domain {name}")
            ids[name] = d["id"] if d else None
    for lob, doms in DOMAINS.items():
        domain(lob)
        for dom, subs in doms.items():
            domain(dom, lob)
            for sub in subs:
                domain(sub, dom)
    print(f"2. {len(ids)} domains in {len(DOMAINS)} lines of business")

    # 4. glossary terms, linked to their columns
    terms = {t["name"]: t["id"] for t in c.get("/api/glossary").json()["terms"]}
    linked = 0
    for name, definition, columns in GLOSSARY:
        if name not in terms:
            t = ok(c.post("/api/glossary", json={"name": name, "definition": definition}), f"term {name}")
            terms[name] = t["id"] if t else None
        for path in columns:
            schema, table, column = path.split(".")
            if terms[name] and ok(c.put(f"/api/catalog/tables/{tid(f'{schema}.{table}')}/columns/{column}/term",
                                        json={"term_id": terms[name]}), f"link {path}"):
                linked += 1
    print(f"3. {len(GLOSSARY)} glossary terms, linked to {linked} columns")

    # column lineage of the calculated tables
    for short in ("gold_supply.inventory_health", "gold_supply.supplier_otif", "gold_customer.customer_360",
                  "demand_planning.forecast_accuracy", "oracle_orders.order_lines", "oracle_orders.sales_orders"):
        ok(c.post(f"/api/catalog/tables/{tid(short)}/column-lineage"), f"column lineage {short}")

    # 5. quality: suggested checks accepted, a few added, three runs each for a history
    def finish(run):
        for _ in range(200):
            if c.get(f"/api/dq/runs/{run['id']}").json()["status"] != "running":
                return
            time.sleep(0.01)
    # every table of a product that goes out for review or certification gets checked too, reports aside
    todo = dict(CHECKED)
    for name, ptype, dom, status, purpose, members in PRODUCTS:
        if status in ("published", "certified"):
            for m in members:
                if not m.startswith("reports."):
                    todo.setdefault(m, [])
    for short, extra in todo.items():
        t = tid(short)
        run = ok(c.post(f"/api/dq/tables/{t}/suggest"), f"suggest {short}")
        if run:
            finish(run)
            c.post(f"/api/dq/tables/{t}/accept")
        if not extra:          # at least one check of our own: the table's first column is always filled in
            first = c.get(f"/api/catalog/tables/{t}").json()["columns"][0]["column_name"]
            extra = [{"kind": "filled", "column": first}]
        for check in extra:
            check = dict(check)
            if "ref" in check:
                check["ref_table_id"] = tid(check.pop("ref"))
            ok(c.post(f"/api/dq/tables/{t}/checks", json=check), f"check on {short}")
        if short == "oracle_orders.order_lines":     # one table also keeps every failing row in a quarantine table
            ok(c.put(f"/api/dq/tables/{t}/error-records", json={"keep_samples": True, "show_text": False,
                                                                "quarantine_table": f"{CAT}.dq_quarantine.order_lines_failed"}), "error records")
        if short in ("oracle_orders.order_lines", "oracle_orders.sales_orders", "sap_inventory.stock_levels"):   # checked inside their pipelines too
            ok(c.put(f"/api/dq/tables/{t}/pipeline", json={"results_table": f"{CAT}.dq_quarantine.pipeline_results"}), "pipeline results")
        for _ in range(3):
            run = ok(c.post(f"/api/dq/tables/{t}/run"), f"run {short}")
            if run:
                finish(run)
    print(f"4. Quality checks on {len(todo)} tables, 3 runs each")

    # 6. data products: domain, type, owner, promises, then publish / certify as planned
    made = 0
    for i, (name, ptype, dom, status, purpose, members) in enumerate(PRODUCTS):
        owner = admin if i % 2 == 0 else "kiran@example.com"      # two owners, so the lists show who is who
        p = ok(c.post("/api/data-products", json={"name": name, "purpose": purpose, "description": purpose,
                                                  "product_type": ptype, "domain_id": ids.get(dom), "owner": owner,
                                                  "table_ids": [tid(m) for m in members]}), f"product {name}")
        if not p:
            continue
        made += 1
        c.post(f"/api/data-products/{p['id']}/fill-promises",
               json={"sla_frequency": "daily", "sla_ready_by": "07:30", "promises": ["Refreshed every morning by 07:30 IST"],
                     "targets": {"completeness": 80}})
        if status in ("published", "certified"):
            if ok(c.post(f"/api/data-products/{p['id']}/lifecycle", json={"action": "publish"}), f"publish {name}") and status == "certified":
                ok(c.post(f"/api/data-products/{p['id']}/lifecycle", json={"action": "certify"}), f"certify {name}")
    print(f"5. {made} data products (draft, in review and certified)")
    print("\nDone. Add DEMO_DATA=true to backend\\.env, start the backend as usual and open CatOS.")


if __name__ == "__main__":
    main()
