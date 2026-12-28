"""
Roles and permissions, tested on the real module services with a temporary database.

People in these tests:
  admin@test.local      admin (from ADMIN_EMAILS)
  eng@test.local        data engineer
  analyst@test.local    data analyst
  owner@test.local      product owner
  steward@test.local    data steward of the "Sales" product only
  nobody@test.local     not added -> no access
"""

from types import SimpleNamespace

import pytest

from app.core.auth import can, permissions_for, signed_in_email
from app.core.connectors.fake import FakeConnector
from app.core.database import Database
from app.core.errors import BadRequest, Conflict, Forbidden, NotFound
from app.core.modules import build_context, resolve


@pytest.fixture
def ctx(tmp_path):
    settings = SimpleNamespace(modules="onboarding,catalog,admin", auth_mode="dev", dev_default_user=None,
                               admin_emails="Admin@Test.local", max_schemas_per_product=2,
                               scheduler_enabled=False)
    db = Database(str(tmp_path / "roles.db"))
    ctx = build_context(settings, db, settings.modules)
    ctx.service("onboarding").scanner.connector_factory = lambda source_type: FakeConnector()
    return ctx


@pytest.fixture
def people(ctx):
    admin_svc = ctx.service("admin")
    admin = admin_svc.load_user("admin@test.local")
    for email, roles in [("eng@test.local", ["data_engineer"]), ("analyst@test.local", ["data_analyst"]),
                         ("owner@test.local", ["product_owner"]), ("steward@test.local", ["data_steward"])]:
        admin_svc.create_user(admin, email, None, roles)
    return lambda email: admin_svc.load_user(email)


@pytest.fixture
def world(ctx, people):
    """Two scanned schemas: "sales" is in the Sales product (stewarded), "customers" is in none."""
    onb, cat, adm = ctx.service("onboarding"), ctx.service("catalog"), ctx.service("admin")
    eng = people("eng@test.local")
    src = onb.create_source(eng, "Demo lake", "fake")
    sales = onb.create_schedule(eng, src["id"], "retail_catalog", "sales", "manual")
    customers = onb.create_schedule(eng, src["id"], "retail_catalog", "customers", "manual")
    product = cat.create_product(people("admin@test.local"), "Sales", [sales["id"]])
    steward = people("steward@test.local")
    adm.update_user(people("admin@test.local"), steward.id, products={"data_steward": [product["id"]]})
    for s in (sales, customers):
        onb.start_scan(eng, s["id"])()          # run the scan job right here
    runs = {r["cadence_source_id"]: r for r in onb.list_scans(eng)}
    return SimpleNamespace(src=src, sales=sales, customers=customers, product=product,
                           sales_run=runs[sales["id"]], customers_run=runs[customers["id"]])


# ---------------------------------------------------------------- the basics
def test_admin_emails_become_admins_on_start(ctx):
    user = ctx.service("admin").load_user("ADMIN@test.local")
    assert user.roles == {"admin"}


def test_unknown_person_has_no_access(ctx, people):
    nobody = people("nobody@test.local")
    assert nobody.roles == set()
    with pytest.raises(Forbidden, match="don't have access yet"):
        ctx.service("onboarding").list_sources(nobody)
    assert all(v is False for v in permissions_for(nobody).values())


def test_everyone_with_a_role_can_read_the_catalog(ctx, people):
    for email in ["admin", "eng", "analyst", "owner", "steward"]:
        user = people(f"{email}@test.local")
        assert ctx.service("catalog").list_tables(user) == []
        assert ctx.service("onboarding").list_schedules(user) == []


def test_deactivated_person_loses_access(ctx, people):
    admin, eng = people("admin@test.local"), people("eng@test.local")
    ctx.service("admin").update_user(admin, eng.id, is_active=False)
    assert people("eng@test.local").roles == set()


# ------------------------------------------------------------- onboarding
def test_only_admin_and_engineer_manage_sources(ctx, people):
    onb = ctx.service("onboarding")
    onb.create_source(people("admin@test.local"), "A", "fake")
    onb.create_source(people("eng@test.local"), "B", "fake")
    for email in ["analyst", "owner", "steward"]:
        with pytest.raises(Forbidden, match="manage sources"):
            onb.create_source(people(f"{email}@test.local"), f"X-{email}", "fake")


def test_analyst_cannot_start_a_scan(ctx, people, world):
    with pytest.raises(Forbidden):
        ctx.service("onboarding").start_scan(people("analyst@test.local"), world.sales["id"])


def test_steward_verifies_only_scans_of_their_products(ctx, people, world):
    onb = ctx.service("onboarding")
    steward = people("steward@test.local")
    flags = {r["cadence_source_id"]: r["can_review"] for r in onb.list_scans(steward)}
    assert flags == {world.sales["id"]: True, world.customers["id"]: False}

    with pytest.raises(Forbidden, match="verify or reject"):
        onb.verify_scan(steward, world.customers_run["id"])
    assert onb.verify_scan(steward, world.sales_run["id"])["review_status"] == "verified"


def test_engineer_and_admin_verify_anything_analyst_and_owner_cannot(ctx, people, world):
    onb = ctx.service("onboarding")
    for email in ["analyst", "owner"]:
        with pytest.raises(Forbidden):
            onb.verify_scan(people(f"{email}@test.local"), world.customers_run["id"])
    assert onb.reject_scan(people("eng@test.local"), world.customers_run["id"])["review_status"] == "rejected"
    with pytest.raises(Conflict):   # already decided
        onb.verify_scan(people("admin@test.local"), world.customers_run["id"])


def test_without_catalog_stewards_have_nothing_to_review(ctx, people, world):
    onb = ctx.service("onboarding")
    onb.products_for_schedule = lambda schedule_id: set()   # as if the catalog module were off
    with pytest.raises(Forbidden):
        onb.verify_scan(people("steward@test.local"), world.sales_run["id"])


# ------------------------------------------------------------ data products
def test_product_owner_owns_what_they_create(ctx, people, world):
    cat = ctx.service("catalog")
    owner = people("owner@test.local")
    mine = cat.create_product(owner, "Customers", [world.customers["id"]])
    assert mine["owner"] == "owner@test.local"
    owner = people("owner@test.local")             # reload: now owns it
    assert owner.owner_of == {mine["id"]}
    assert cat.update_product(owner, mine["id"], description="All customers")["description"] == "All customers"
    with pytest.raises(Forbidden, match="change this data product"):
        cat.update_product(owner, world.product["id"], description="not mine")
    flags = {p["name"]: p["can_manage"] for p in cat.list_products(owner)}
    assert flags == {"Customers": True, "Sales": False}


def test_engineer_and_analyst_cannot_create_products(ctx, people, world):
    for email in ["eng", "analyst", "steward"]:
        with pytest.raises(Forbidden, match="create data products"):
            ctx.service("catalog").create_product(people(f"{email}@test.local"), f"P-{email}", [world.sales["id"]])


def test_deleting_a_product_removes_its_assignments(ctx, people, world):
    ctx.service("catalog").delete_product(people("admin@test.local"), world.product["id"])
    assert people("steward@test.local").steward_of == set()


def test_deleting_a_schedule_removes_it_from_products(ctx, people, world):
    ctx.service("onboarding").delete_schedule(people("eng@test.local"), world.sales["id"])
    assert ctx.service("catalog").repo.get_product(world.product["id"])["schemas"] == []


# ------------------------------------------------------------------ people
def test_only_admins_manage_people(ctx, people):
    for email in ["eng", "analyst", "owner", "steward"]:
        with pytest.raises(Forbidden, match="manage people"):
            ctx.service("admin").list_users(people(f"{email}@test.local"))


def test_people_validation(ctx, people, world):
    adm, admin = ctx.service("admin"), people("admin@test.local")
    with pytest.raises(BadRequest, match="email"):
        adm.create_user(admin, "not-an-email", None, ["data_analyst"])
    with pytest.raises(BadRequest, match="Unknown role"):
        adm.create_user(admin, "x@test.local", None, ["superuser"])
    with pytest.raises(Conflict, match="already added"):
        adm.create_user(admin, "ENG@test.local", None, ["data_analyst"])
    with pytest.raises(BadRequest, match="data steward role"):
        adm.create_user(admin, "y@test.local", None, ["data_analyst"], {"data_steward": [world.product["id"]]})
    with pytest.raises(NotFound):
        adm.create_user(admin, "z@test.local", None, ["data_steward"], {"data_steward": [999]})


def test_removing_a_role_drops_its_product_assignments(ctx, people, world):
    adm, admin, steward = ctx.service("admin"), people("admin@test.local"), people("steward@test.local")
    adm.update_user(admin, steward.id, roles=["data_analyst"])
    assert people("steward@test.local").steward_of == set()


def test_admins_cannot_lock_themselves_out(ctx, people):
    adm, admin = ctx.service("admin"), people("admin@test.local")
    with pytest.raises(Conflict, match="your own admin"):
        adm.update_user(admin, admin.id, roles=["data_analyst"])
    with pytest.raises(Conflict, match="yourself"):
        adm.delete_user(admin, admin.id)

    second = adm.create_user(admin, "second@test.local", None, ["admin"])
    adm.update_user(people("second@test.local"), admin.id, roles=["data_engineer"])   # fine: 'second' is still admin
    with pytest.raises(Conflict, match="your own admin"):
        adm.update_user(people("second@test.local"), second["id"], roles=["data_analyst"])


def test_roles_list_says_what_each_role_can_do(ctx):
    roles = {r["key"]: r for r in ctx.service("admin").roles()}
    assert roles["data_steward"]["permissions"]["scans.verify"] == "scoped"
    assert roles["data_analyst"]["permissions"]["sources.manage"] is False
    assert roles["admin"]["per_product"] is False and roles["product_owner"]["per_product"] is True


def test_dev_switcher_lists_active_people_only_in_dev_mode(ctx, people):
    adm = ctx.service("admin")
    assert "eng@test.local" in [u["email"] for u in adm.dev_users()]
    adm.auth_mode = "easyauth"
    with pytest.raises(NotFound):
        adm.dev_users()


# ----------------------------------------------------------- sign-in & modules
def test_signed_in_email_by_mode():
    headers = {"x-dev-user": "Eng@Test.local", "x-ms-client-principal-name": "real@company.com"}
    assert signed_in_email(headers, "dev", None) == "eng@test.local"
    assert signed_in_email({}, "dev", "me@x.com") == "me@x.com"
    assert signed_in_email(headers, "easyauth", "me@x.com") == "real@company.com"   # dev header ignored
    assert signed_in_email({"x-dev-user": "hacker@x.com"}, "easyauth", None) is None


def test_permission_matrix_spot_checks():
    from app.core.auth import User
    steward = User("s@x", 1, roles={"data_steward"}, steward_of={7})
    assert can(steward, "scans.verify", [7]) and not can(steward, "scans.verify", [8])
    assert can(steward, "dq.manage", [7]) and not can(steward, "sources.manage")
    assert permissions_for(steward)["scans.verify"] == "scoped"


def test_modules_start_in_dependency_order_and_admin_is_always_on():
    assert [m.name for m in resolve("dq")] == ["onboarding", "catalog", "dq", "admin"]
    with pytest.raises(ValueError, match="Unknown module"):
        resolve("onboarding,billing")


def test_dev_sign_in_refuses_to_run_on_azure():
    pytest.importorskip("fastapi")
    from app.main import check_sign_in
    dev, prod = SimpleNamespace(auth_mode="dev"), SimpleNamespace(auth_mode="easyauth")
    check_sign_in(dev, environ={})                                    # laptop: fine
    check_sign_in(prod, environ={"WEBSITE_SITE_NAME": "aays-meta"})    # Azure + Microsoft sign-in: fine
    with pytest.raises(RuntimeError, match="laptop only"):
        check_sign_in(dev, environ={"WEBSITE_SITE_NAME": "aays-meta"})
    with pytest.raises(RuntimeError, match="AUTH_MODE"):
        check_sign_in(SimpleNamespace(auth_mode="none"), environ={})


# ------------------------------------------------------------ owner and steward on tables
def test_tables_show_their_products_owners_and_stewards(ctx, people, world):
    onb, cat = ctx.service("onboarding"), ctx.service("catalog")
    admin, eng = people("admin@test.local"), people("eng@test.local")
    for run in (world.sales_run, world.customers_run):
        onb.verify_scan(admin, run["id"])
    rows = {t["schema_name"]: t for t in cat.list_tables(eng)}
    sales, customers = rows["sales"], rows["customers"]
    assert sales["data_products"] == [{"id": world.product["id"], "name": "Sales"}]
    assert [p["email"] for p in sales["stewards"]] == ["steward@test.local"]
    assert sales["owners"] == [{"email": "admin@test.local", "name": "admin@test.local"}]   # creator became owner
    assert customers["data_products"] == [] and customers["owners"] == [] and customers["stewards"] == []
    assert cat.get_table(eng, sales["id"])["stewards"] == sales["stewards"]
    ctx.service("admin").update_user(admin, people("steward@test.local").id, is_active=False)
    assert cat.get_table(eng, sales["id"])["stewards"] == []     # deactivated people drop off


# ----------------------------------------------------------------------- domains
def test_domains_group_products_and_show_on_tables(ctx, people, world):
    onb, cat = ctx.service("onboarding"), ctx.service("catalog")
    admin, eng, owner = people("admin@test.local"), people("eng@test.local"), people("owner@test.local")
    for run in (world.sales_run, world.customers_run):
        onb.verify_scan(admin, run["id"])
    with pytest.raises(Forbidden, match="manage domains"):
        cat.create_domain(owner, "Supply", [world.product["id"]])
    supply = cat.create_domain(admin, "Supply", [world.product["id"]], owner="Supply team")
    assert supply["products"][0]["name"] == "Sales"
    with pytest.raises(Conflict):
        cat.create_domain(admin, "Supply", [])
    assert [d["name"] for d in cat.list_domains(eng)] == ["Supply"] and not cat.list_domains(eng)[0]["can_manage"]

    # the sample "sales" tables carry a 'domain' = 'Sales' tag: the tag wins over the product's domain,
    # but no "Sales" domain exists yet, so it shows without an id and Supply counts none of them
    rows = {t["table_name"]: t for t in cat.list_tables(eng)}
    assert rows["orders"]["tags"] == {"domain": "Sales", "layer": "raw"}
    assert rows["orders"]["domains"] == [{"id": None, "name": "Sales", "via": "tag", "path": ["Sales"]}]
    assert cat.list_domains(eng)[0]["table_count"] == 0
    assert cat.domain_tags(eng) == [{"value": "Sales", "table_count": 2, "domain_id": None}]

    sales = cat.create_domain(admin, "sales", [])           # any spelling matches the tag
    assert sales["table_count"] == 2
    assert cat.get_table(eng, rows["orders"]["id"])["domains"] == [{"id": sales["id"], "name": "sales", "via": "tag", "path": ["sales"]}]
    assert cat.domain_tags(eng)[0]["domain_id"] == sales["id"]

    # untagged tables still take their product's domain
    customers = next(t for t in cat.list_tables(eng) if t["schema_name"] == "customers")
    assert customers["tags"] == {} and customers["domains"] == []
    other = cat.create_product(admin, "Customers", [world.customers["id"]])
    cat.update_domain(admin, supply["id"], data_product_ids=[other["id"]])
    customers = cat.get_table(eng, customers["id"])
    assert customers["domains"] == [{"id": supply["id"], "name": "Supply", "via": "product", "path": ["Supply"]}]
    assert {d["name"]: d["table_count"] for d in cat.list_domains(admin)} == {"sales": 2, "Supply": 1}

    # a product sits in one domain: putting it in another moves it
    cat.update_domain(admin, sales["id"], data_product_ids=[other["id"]])
    assert {d["name"]: len(d["products"]) for d in cat.list_domains(admin)} == {"sales": 1, "Supply": 0}

    # deleting a domain keeps its products; deleting a product leaves the domain empty
    cat.delete_domain(admin, supply["id"])
    cat.delete_product(admin, other["id"])
    assert cat.list_domains(admin)[0]["products"] == []
    with pytest.raises(NotFound):
        cat.update_domain(admin, 999, name="Nope")


def test_tags_are_skipped_quietly_when_the_source_refuses(ctx, people, world):
    from app.core.connectors.base import ConnectorError
    from app.core.connectors.fake import FakeConnector

    class NoTags(FakeConnector):
        def get_tags(self, asset_id):
            raise ConnectorError("no permission to read tags")

    onb = ctx.service("onboarding")
    onb.scanner.connector_factory = lambda source_type: NoTags()
    eng = people("eng@test.local")
    onb.start_scan(eng, world.sales["id"])()
    run = next(r for r in onb.list_scans(eng) if r["cadence_source_id"] == world.sales["id"] and r["review_status"] == "pending")
    assert run["status"] == "success" and "Tags skipped: no permission to read tags" in run["notes"]


# ---------------------------------------------------------------- access requests
def test_access_requests_go_to_the_product_owners(ctx, people, world):
    onb, cat, acc = ctx.service("onboarding"), ctx.service("catalog"), ctx.service("access")
    admin, eng, owner, analyst = (people(e) for e in ("admin@test.local", "eng@test.local", "owner@test.local", "analyst@test.local"))
    for run in (world.sales_run, world.customers_run):
        onb.verify_scan(admin, run["id"])
    ctx.service("admin").update_user(admin, owner.id, products={"product_owner": [world.product["id"]]})
    owner = people("owner@test.local")                       # now owns the Sales product
    rows = {t["table_name"]: t for t in cat.list_tables(eng)}
    orders, customers = rows["orders"], next(t for t in rows.values() if t["schema_name"] == "customers")

    with pytest.raises(Conflict, match="Say why"):
        acc.request_table(analyst, orders["id"], "read", "  ")
    req = acc.request_table(analyst, orders["id"], "read", "Monthly sales report")
    assert req["status"] == "pending" and req["table_id"] == orders["id"] and req["grant"] is None
    with pytest.raises(Conflict, match="already asked"):
        acc.request_table(analyst, orders["id"], "read", "again")

    # the owner of the Sales product sees it; an engineer with no products doesn't
    assert [r["id"] for r in acc.list(owner)["to_decide"]] == [req["id"]] and acc.list(owner)["to_decide"][0]["can_decide"]
    assert acc.list(eng)["to_decide"] == [] and acc.pending_count(owner) == 1
    with pytest.raises(Forbidden, match="approve or decline"):
        acc.decide(eng, req["id"], True)
    done = acc.decide(owner, req["id"], True, "OK for the quarter")
    assert done["status"] == "approved" and done["decided_by"] == "owner@test.local"
    assert acc.list(analyst)["mine"][0]["grant"] is None            # fake source: no GRANT to suggest
    with pytest.raises(Conflict, match="already approved"):
        acc.decide(owner, req["id"], False)

    # a table in no data product: only an admin decides; asker can withdraw
    other = acc.request_table(analyst, customers["id"], "write", "Fix addresses")
    assert acc.list(owner)["to_decide"][0]["id"] == req["id"] and len(acc.list(admin)["to_decide"]) == 2
    with pytest.raises(Conflict, match="Only the person who asked"):
        acc.withdraw(owner, other["id"])
    assert acc.withdraw(analyst, other["id"])["status"] == "withdrawn"

    # whole data product
    prod = acc.request_product(analyst, world.product["id"], "read", "Dashboard")
    assert prod["target_name"] == "Sales" and acc.decide(admin, prod["id"], False, "Use the curated view")["status"] == "declined"


def test_grant_sql_for_each_platform():
    from app.catalog.access import grant_sql
    base = {"target_type": "table", "requester": "ana@x.com", "access": "read"}
    assert grant_sql({**base, "source_type": "unity", "full_name": "main.sales.orders"}) == \
        "GRANT SELECT ON TABLE `main`.`sales`.`orders` TO `ana@x.com`;"
    assert "ON [dbo].[orders] TO [ana@x.com]" in grant_sql({**base, "source_type": "sqlserver", "full_name": "db.dbo.orders"})
    assert grant_sql({**base, "source_type": "snowflake", "full_name": "DB.S.T", "access": "write"}).startswith(
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE "DB"."S"."T"')
    assert grant_sql({**base, "target_type": "product", "source_type": None, "full_name": None}) is None


def test_a_table_tagged_twice_counts_once_per_domain(ctx, people, world):
    """'domain' and 'Domain' on one table: it lands in one domain, once."""
    onb, cat = ctx.service("onboarding"), ctx.service("catalog")
    admin, eng = people("admin@test.local"), people("eng@test.local")
    onb.verify_scan(admin, world.sales_run["id"])
    orders = next(t for t in cat.list_tables(eng) if t["table_name"] == "orders")
    with ctx.db.connect() as c:
        c.insert("tag_metadata", {"table_id": orders["id"], "tag_key": "Domain", "tag_value": "Supply"})
    cat.create_domain(admin, "Sales", [])
    cat.create_domain(admin, "Supply", [])
    counts = {d["name"]: d["table_count"] for d in cat.list_domains(admin)}
    assert counts == {"Sales": 2, "Supply": 0}          # orders keeps its first tag (domain = Sales)
    assert cat.get_table(eng, orders["id"])["domains"][0]["name"] == "Sales"
    assert len(cat.repo.tags_for([orders["id"]] * 3)) == 1


def test_domains_form_a_line_of_business_hierarchy(ctx, people, world):
    """The CatOS sketch: Supply > Inventory, Supply > Manufacturing > Waste, Supply > End-to-end > Master data."""
    onb, cat = ctx.service("onboarding"), ctx.service("catalog")
    admin, eng = people("admin@test.local"), people("eng@test.local")
    onb.verify_scan(admin, world.sales_run["id"])
    supply = cat.create_domain(admin, "Supply", [])
    inventory = cat.create_domain(admin, "Inventory", [], parent_id=supply["id"])
    manu = cat.create_domain(admin, "Manufacturing", [], parent_id=supply["id"])
    waste = cat.create_domain(admin, "Waste", [world.product["id"]], parent_id=manu["id"])
    assert waste["level"] == 3 and waste["path"] == ["Supply", "Manufacturing", "Waste"]

    tree = cat.list_domains(eng)
    assert [(d["name"], d["level"]) for d in tree] == [("Supply", 1), ("Inventory", 2), ("Manufacturing", 2), ("Waste", 3)]
    by = {d["name"]: d for d in tree}
    assert by["Supply"]["child_count"] == 2 and by["Manufacturing"]["child_count"] == 1

    # no loops, no deeper than 6
    with pytest.raises(Conflict, match="under itself"):
        cat.update_domain(admin, supply["id"], parent_id=waste["id"])
    chain = waste
    for i in range(3):
        chain = cat.create_domain(admin, f"L{4 + i}", [], parent_id=chain["id"])
    assert chain["level"] == 6
    with pytest.raises(Conflict, match="6 levels"):
        cat.create_domain(admin, "L7", [], parent_id=chain["id"])
    with pytest.raises(Conflict, match="6 levels"):
        cat.update_domain(admin, inventory["id"], parent_id=chain["id"])   # Inventory has nothing under it: 6+1 = 7

    # move Manufacturing to the top: it becomes a line of business, Waste goes with it
    moved = cat.update_domain(admin, manu["id"], clear_parent=True)
    assert moved["level"] == 1 and {d["name"]: d["level"] for d in cat.list_domains(eng)}["Waste"] == 2

    # deleting a level moves what's under it up one
    cat.delete_domain(admin, manu["id"])
    assert {d["name"]: (d["level"], d["path"]) for d in cat.list_domains(eng)}["Waste"] == (1, ["Waste"])


def test_new_columns_are_added_to_an_existing_database(tmp_path):
    """A database made before domains had levels gets parent_id on the next start, without losing rows."""
    import sqlite3

    from app.core.database import Database
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE domains (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, "
                "description TEXT, owner TEXT, created_at TEXT NOT NULL)")
    old.execute("INSERT INTO domains (name, created_at) VALUES ('Supply', '2026-12-01')")
    old.commit(); old.close()
    db = Database(str(path))
    db.init()
    db.init()                                   # running twice is fine
    with db.connect() as c:
        assert c.rows("SELECT name, parent_id FROM domains") == [{"name": "Supply", "parent_id": None}]



def test_guest_users_get_their_own_email():
    import base64, json
    from app.core.auth import guest_email, signed_in_email
    assert guest_email("john.doe_gmail.com#EXT#@aays.onmicrosoft.com") == "john.doe@gmail.com"
    assert guest_email("someone@aaysinsight.com") is None
    claims = {"auth_typ": "aad", "claims": [{"typ": "preferred_username", "val": "john.doe@gmail.com"}]}
    principal = base64.b64encode(json.dumps(claims).encode()).decode()
    guest = {"x-ms-client-principal-name": "john.doe_gmail.com#EXT#@aays.onmicrosoft.com", "x-ms-client-principal": principal}
    assert signed_in_email(guest, "easyauth", None) == "john.doe@gmail.com"
    only_name = {"x-ms-client-principal-name": "John.Doe_gmail.com#EXT#@aays.onmicrosoft.com"}
    assert signed_in_email(only_name, "easyauth", None) == "john.doe@gmail.com"
    member = {"x-ms-client-principal-name": "Kolisetty.Manideep@aaysinsight.com"}
    assert signed_in_email(member, "easyauth", None) == "kolisetty.manideep@aaysinsight.com"
