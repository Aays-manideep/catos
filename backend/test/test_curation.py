"""Curation (descriptions, badges, tags, table owners) and the audit log."""

import pytest

pytest.importorskip("fastapi")

from test.helpers import ADMIN, make_client  # noqa: E402

MODULES = "onboarding,catalog,admin,dq"


@pytest.fixture(autouse=True)
def fake_source(monkeypatch):
    from app.core.connectors import registry
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path, modules=MODULES)


def _scan(client, sched_id):
    client.post(f"/api/schedules/{sched_id}/scan")
    run = client.get("/api/scans").json()[0]
    assert client.post(f"/api/scans/{run['id']}/verify").status_code == 200


def _setup(client):
    src = client.post("/api/sources", json={"name": "Demo lake", "source_type": "fake"}).json()
    sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                                "schema_name": "sales", "cadence": "manual"}).json()
    _scan(client, sched["id"])
    tables = client.get("/api/catalog/tables").json()
    assert len(tables) >= 2
    return src, sched, tables


def _person(client, email, roles, products=None):
    body = {"email": email, "roles": roles}
    if products:
        body["products"] = products
    assert client.post("/api/admin/users", json=body).status_code == 201
    return {"X-Dev-User": email}


def _notes(client, table_id, headers=None, **body):
    return client.patch(f"/api/catalog/tables/{table_id}/notes", json=body, headers=headers)


# ---------------------------------------------------------------- descriptions
def test_description_shows_instead_of_the_source_and_survives_a_rescan(client):
    _, sched, tables = _setup(client)
    t = tables[0]
    source_text = t["description"]
    r = _notes(client, t["id"], description="  Orders placed online, one row per order line.  ")
    assert r.status_code == 200
    body = r.json()
    assert body["description"] == "Orders placed online, one row per order line."
    assert body["description_from"] == "catos" and body["source_description"] == source_text
    assert body["curation"]["description_by"] == ADMIN and body["can_curate"] is True

    # the list (cards, search) shows it too
    listed = {x["id"]: x for x in client.get("/api/catalog/tables").json()}[t["id"]]
    assert listed["description"] == body["description"]

    # a new scan gives the table a new id; what people wrote stays
    _scan(client, sched["id"])
    again = {x["full_name"]: x for x in client.get("/api/catalog/tables").json()}[t["full_name"]]
    assert again["id"] != t["id"]
    assert again["description"] == body["description"] and again["description_from"] == "catos"

    # clearing goes back to the source's text
    cleared = _notes(client, again["id"], description="").json()
    assert cleared["description"] == source_text
    assert cleared["description_from"] == ("source" if source_text else None)


def test_column_descriptions(client):
    _, _, tables = _setup(client)
    t = client.get(f"/api/catalog/tables/{tables[0]['id']}").json()
    col = t["columns"][0]["column_name"]
    r = client.put(f"/api/catalog/tables/{t['id']}/columns/{col}", json={"description": "When the order was placed"})
    assert r.status_code == 200
    got = {c["column_name"]: c for c in r.json()["columns"]}[col]
    assert got["description"] == "When the order was placed" and got["description_from"] == "catos"
    assert got["description_by"] == ADMIN

    assert client.put(f"/api/catalog/tables/{t['id']}/columns/no_such_column",
                      json={"description": "x"}).status_code == 404
    cleared = client.put(f"/api/catalog/tables/{t['id']}/columns/{col}", json={"description": None}).json()
    assert {c["column_name"]: c for c in cleared["columns"]}[col]["description_from"] != "catos"


def test_text_limits_and_odd_characters(client):
    _, _, tables = _setup(client)
    tid = tables[0]["id"]
    odd = "Revenue in € — 100% of 'gross' sales_net; emoji 📈 and \"quotes\""
    assert _notes(client, tid, description=odd).json()["description"] == odd
    assert _notes(client, tid, description="x" * 4001).status_code == 400
    assert client.get(f"/api/catalog/tables/{tid}").json()["description"] == odd   # unchanged by the failed save


# ---------------------------------------------------------------------- badges
def test_certify_and_deprecate_with_a_replacement(client):
    _, _, tables = _setup(client)
    old, new = tables[0], tables[1]

    cert = _notes(client, new["id"], badge="certified", badge_note="Use for finance reporting").json()
    assert cert["badge"] == "certified" and cert["badge_note"] == "Use for finance reporting"
    assert cert["replaced_by"] is None and cert["curation"]["badge_by"] == ADMIN

    dep = _notes(client, old["id"], badge="deprecated", badge_note="Old layout",
                 replaced_by=new["full_name"]).json()
    assert dep["badge"] == "deprecated" and dep["replaced_by"] == new["full_name"]
    assert dep["replaced_by_id"] == new["id"]

    cards = {x["id"]: x for x in client.get("/api/catalog/tables").json()}
    assert cards[old["id"]]["badge"] == "deprecated" and cards[new["id"]]["badge"] == "certified"

    # rules
    assert _notes(client, old["id"], badge="gold").status_code == 400
    assert _notes(client, old["id"], badge="deprecated", replaced_by=old["full_name"]).status_code == 400
    assert _notes(client, old["id"], badge="deprecated", replaced_by="nope.nope.nope").status_code == 404

    # certifying drops the replacement; removing the badge drops the note
    assert _notes(client, old["id"], badge="certified").json()["replaced_by"] is None
    none = _notes(client, old["id"], badge=None).json()
    assert none["badge"] is None and none["badge_note"] is None


# ------------------------------------------------------------------ tags, owners
def test_tags_and_table_owners(client):
    _, _, tables = _setup(client)
    tid = tables[0]["id"]
    got = _notes(client, tid, tags=["Finance", " gold ", "finance", ""]).json()
    assert got["labels"] == ["Finance", "gold"]                       # trimmed, no duplicates (any case)
    assert _notes(client, tid, tags=["<script>"]).status_code == 400
    assert _notes(client, tid, tags=[f"t{i}" for i in range(21)]).status_code == 400

    client.post("/api/admin/users", json={"email": "priya@test.local", "display_name": "Priya",
                                          "roles": ["data_analyst"]})
    got = _notes(client, tid, owners=["Priya@Test.local", "sam@test.local"]).json()
    assert got["table_owners"] == ["priya@test.local", "sam@test.local"]
    assert got["owners"][0] == {"email": "priya@test.local", "name": "Priya", "via": "table"}
    assert _notes(client, tid, owners=["not-an-email"]).status_code == 400

    # setting the list again replaces it
    assert _notes(client, tid, tags=["gold"]).json()["labels"] == ["gold"]

    # search finds tables by their CatOS tags and descriptions
    _notes(client, tid, description="Settled card payments only")
    assert [x["id"] for x in client.get("/api/catalog/tables?search=gold").json()] == [tid]
    assert [x["id"] for x in client.get("/api/catalog/tables?search=card%20payments").json()] == [tid]


# ----------------------------------------------------------------- who may edit
def test_who_can_edit(client):
    _, sched, tables = _setup(client)
    tid = tables[0]["id"]
    product = client.post("/api/data-products", json={"name": "Sales", "cadence_source_ids": [sched["id"]]}).json()

    ana = _person(client, "ana@test.local", ["data_analyst"])
    eng = _person(client, "eng@test.local", ["data_engineer"])
    stew = _person(client, "stew@test.local", ["data_steward"], {"data_steward": [product["id"]]})
    other = _person(client, "other@test.local", ["data_steward"])            # steward of nothing

    assert client.get(f"/api/catalog/tables/{tid}", headers=ana).json()["can_curate"] is False
    assert _notes(client, tid, ana, description="mine").status_code == 403
    assert _notes(client, tid, eng, badge="certified").status_code == 403
    assert _notes(client, tid, other, description="x").status_code == 403
    assert client.put(f"/api/catalog/tables/{tid}/columns/x", json={"description": "x"}, headers=ana).status_code == 403

    assert client.get(f"/api/catalog/tables/{tid}", headers=stew).json()["can_curate"] is True
    assert _notes(client, tid, stew, description="By the steward").status_code == 200

    # someone named as an owner of the table may edit it, even as an analyst
    _notes(client, tid, owners=["ana@test.local"])
    assert client.get(f"/api/catalog/tables/{tid}", headers=ana).json()["can_curate"] is True
    assert _notes(client, tid, ana, description="By the owner").status_code == 200
    # ...but only that table
    assert _notes(client, tables[1]["id"], ana, description="x").status_code == 403

    # nobody without a role
    assert client.get(f"/api/catalog/tables/{tid}", headers={"X-Dev-User": "stranger@test.local"}).status_code == 403


def test_deleting_the_source_removes_its_notes(client):
    src, _, tables = _setup(client)
    tid = tables[0]["id"]
    _notes(client, tid, description="d", badge="certified", tags=["a"], owners=["a@test.local"])
    client.put(f"/api/catalog/tables/{tid}/columns/{client.get(f'/api/catalog/tables/{tid}').json()['columns'][0]['column_name']}",
               json={"description": "c"})
    db = client.app.state.ctx.db
    client.delete(f"/api/sources/{src['id']}")
    with db.connect() as c:
        for table in ("table_notes", "column_notes", "table_labels"):
            assert c.scalar(f"SELECT COUNT(*) FROM {table}") == 0


# -------------------------------------------------------------------- audit log
def _audit(client, headers=None, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get("/api/admin/audit" + (f"?{query}" if query else ""), headers=headers)


def test_every_change_is_in_the_audit_log(client):
    _, _, tables = _setup(client)
    tid, name = tables[0]["id"], tables[0]["full_name"]
    _notes(client, tid, description="One")
    _notes(client, tid, description="One")                     # no change -> no new entry
    _notes(client, tid, badge="certified")
    _notes(client, tid, tags=["gold"])
    col = client.get(f"/api/catalog/tables/{tid}").json()["columns"][0]["column_name"]
    client.put(f"/api/catalog/tables/{tid}/columns/{col}", json={"description": "c"})
    _person(client, "ana@test.local", ["data_analyst"])

    log = _audit(client).json()
    actions = [e["action"] for e in log["items"]]
    assert actions.count("table.describe") == 1
    for a in ("table.badge", "table.tags", "column.describe", "user.create", "source.create",
              "schedule.create", "scan.start", "scan.verify"):
        assert a in actions, a
    assert all(e["actor"] == ADMIN for e in log["items"])
    badge = next(e for e in log["items"] if e["action"] == "table.badge")
    assert badge["target_name"] == name and badge["details"]["badge"] == "certified"
    assert log["total"] == len(log["items"]) and "table.badge" in log["actions"] and ADMIN in log["actors"]

    # newest first, filters, paging
    assert log["items"][0]["action"] == "user.create"
    assert {e["action"] for e in _audit(client, action="table").json()["items"]} == \
        {"table.describe", "table.badge", "table.tags"}
    page = _audit(client, limit=2, offset=2).json()
    assert len(page["items"]) == 2 and page["items"][0]["id"] == log["items"][2]["id"] and "actions" not in page
    assert _audit(client, actor="nobody@test.local").json()["total"] == 0
    assert _audit(client, search=name).json()["total"] >= 3


def test_role_changes_and_access_decisions_are_logged(client):
    _, sched, tables = _setup(client)
    client.post("/api/data-products", json={"name": "Sales", "cadence_source_ids": [sched["id"]]})
    ana = _person(client, "ana@test.local", ["data_analyst"])
    uid = next(u["id"] for u in client.get("/api/admin/users").json() if u["email"] == "ana@test.local")
    client.patch(f"/api/admin/users/{uid}", json={"roles": ["data_analyst", "data_engineer"]})
    req = client.post("/api/access-requests", json={"table_id": tables[0]["id"], "reason": "reporting"},
                      headers=ana).json()
    client.post(f"/api/access-requests/{req['id']}/decide", json={"approve": True, "note": "ok"})

    items = _audit(client).json()["items"]
    upd = next(e for e in items if e["action"] == "user.update")
    assert upd["target_name"] == "ana@test.local"
    assert upd["details"]["roles"] == {"from": ["data_analyst"], "to": ["data_analyst", "data_engineer"]}
    dec = next(e for e in items if e["action"] == "access.approve")
    assert dec["details"]["requester"] == "ana@test.local" and dec["details"]["note"] == "ok"
    assert any(e["action"] == "product.create" for e in items)


def test_only_admins_see_the_audit_log(client):
    _setup(client)
    ana = _person(client, "ana@test.local", ["data_analyst"])
    eng = _person(client, "eng@test.local", ["data_engineer"])
    assert _audit(client, ana).status_code == 403
    assert _audit(client, eng).status_code == 403
    assert _audit(client).status_code == 200


def test_secrets_never_reach_the_log(client):
    log = client.app.state.ctx.audit
    log.record(ADMIN, "test.secret", "source", 1, "x",
               {"client_secret": "s3cr3t", "password": "p", "api_key": "k", "nested": {"token": "t", "ok": "yes"},
                "long": "y" * 2000})
    entry = log.entries(action="test.secret")["items"][0]
    text = str(entry["details"])
    assert "s3cr3t" not in text and "'p'" not in text and "'k'" not in text and "'t'" not in text
    assert entry["details"]["nested"] == {"ok": "yes"} and len(entry["details"]["long"]) <= 501


# ------------------------------------------------------------------- hardening
def _svc(client, name):
    return client.app.state.ctx.service(name)


def _admin(client):
    return _svc(client, "admin").load_user(ADMIN)


def test_a_change_and_its_audit_entry_are_saved_together(client, monkeypatch):
    _, _, tables = _setup(client)
    tid = tables[0]["id"]
    curation, admin = _svc(client, "curation"), _svc(client, "admin")

    def broken(*a, **k):
        raise RuntimeError("audit storage down")
    monkeypatch.setattr(curation, "audit", broken)
    with pytest.raises(RuntimeError):
        curation.update(_admin(client), tid, {"description": "Should not stay", "tags": ["x"]})
    t = client.get(f"/api/catalog/tables/{tid}").json()
    assert t["description_from"] != "catos" and t["labels"] == [] and t["curation"]["version"] == 0

    # the same for people and roles
    ana = admin.create_user(_admin(client), "ana@test.local", None, ["data_analyst"])
    monkeypatch.setattr(admin, "audit", broken)
    with pytest.raises(RuntimeError):
        admin.update_user(_admin(client), ana["id"], roles=["admin"])
    assert admin.repo.get_user(ana["id"])["roles"] == ["data_analyst"]


def test_saving_over_someone_elses_change_is_refused(client):
    _, _, tables = _setup(client)
    tid = tables[0]["id"]
    v0 = client.get(f"/api/catalog/tables/{tid}").json()["curation"]["version"]
    first = _notes(client, tid, description="Priya's text", version=v0)
    assert first.status_code == 200 and first.json()["curation"]["version"] == v0 + 1
    late = _notes(client, tid, description="Sam's text", version=v0)          # Sam's page still showed v0
    assert late.status_code == 409 and "Someone else changed this" in late.json()["detail"]
    assert client.get(f"/api/catalog/tables/{tid}").json()["description"] == "Priya's text"
    # after reloading (new version) Sam can save; without a version the last save wins, as before
    assert _notes(client, tid, description="Sam's text", version=v0 + 1).status_code == 200
    assert _notes(client, tid, description="No check").status_code == 200
    # saving what's already there changes nothing, so it can't conflict and doesn't add an audit entry
    assert _notes(client, tid, description="No check", version=0).status_code == 200


def test_column_edits_check_what_the_page_showed(client):
    _, _, tables = _setup(client)
    tid = tables[0]["id"]
    col = client.get(f"/api/catalog/tables/{tid}").json()["columns"][0]["column_name"]
    url = f"/api/catalog/tables/{tid}/columns/{col}"
    assert client.put(url, json={"description": "A", "expected": None}).status_code == 200
    assert client.put(url, json={"description": "B", "expected": None}).status_code == 409   # page still showed none
    assert client.put(url, json={"description": "B", "expected": "A"}).status_code == 200
    assert client.put(url, json={"description": None, "expected": "A"}).status_code == 409
    assert client.put(url, json={"description": "C"}).status_code == 200                      # no check: last wins


def test_the_database_itself_keeps_one_row_per_table(client):
    from app.catalog.curation import table_key
    from app.core.database import DuplicateError
    _, _, tables = _setup(client)
    t = tables[0]
    _notes(client, t["id"], description="x", tags=["Gold"])
    h = table_key((t["source_system_id"], t["full_name"]))
    with pytest.raises(DuplicateError):
        with client.app.state.ctx.db.connect() as c:
            c.insert("table_notes", {"source_system_id": t["source_system_id"], "table_full_name": t["full_name"],
                                     "table_key": h, "version": 0})
    with pytest.raises(DuplicateError):
        with client.app.state.ctx.db.connect() as c:
            c.insert("table_labels", {"source_system_id": t["source_system_id"], "table_full_name": t["full_name"],
                                      "table_key": h, "kind": "tag", "value": "GOLD", "value_key": "gold",
                                      "added_at": "2026-01-01"})


def test_rows_saved_before_the_keys_existed_are_upgraded(tmp_path):
    """Step 26 saved notes without keys. On the next start they get keys, duplicates go, the indexes appear."""
    from app.catalog.curation import CurationRepository, table_key
    from app.core.database import Database
    import app.catalog.tables  # noqa: F401
    db = Database(str(tmp_path / "old.db"))
    db.init()
    with db.connect() as c:
        for name in ("ux_table_notes_key", "ux_column_notes_key", "ux_table_labels_key"):
            c.execute(f"DROP INDEX IF EXISTS {name}")
        for d in ("old", "newer"):
            c.insert("table_notes", {"source_system_id": 1, "table_full_name": "a.b.c", "description": d})
        c.insert("table_labels", {"source_system_id": 1, "table_full_name": "a.b.c", "kind": "tag", "value": "Gold",
                                  "added_at": "2026-01-01"})
    repo = CurationRepository(db)
    repo.prepare()
    repo.prepare()                                  # running it again changes nothing
    assert repo.note((1, "a.b.c"))["description"] == "newer"
    assert repo.labels((1, "a.b.c"), "tag") == ["Gold"]
    with db.connect() as c:
        assert c.scalar("SELECT COUNT(*) FROM table_notes") == 1
        assert c.scalar("SELECT table_key FROM table_notes") == table_key((1, "a.b.c"))
        assert c.scalar("SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND name LIKE 'ux_%'") == 3


def test_eight_people_saving_at_once_one_wins_the_rest_are_told(client):
    import threading
    from app.core.errors import Conflict
    _, _, tables = _setup(client)
    tid = tables[0]["id"]
    curation, admin = _svc(client, "curation"), _admin(client)
    results, start = [], threading.Barrier(8)

    def save(i):
        start.wait()
        try:
            curation.update(admin, tid, {"description": f"Version {i}", "version": 0})
            results.append("saved")
        except Conflict:
            results.append("conflict")

    threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert results.count("saved") == 1 and results.count("conflict") == 7
    t = client.get(f"/api/catalog/tables/{tid}").json()
    assert t["curation"]["version"] == 1 and t["description"].startswith("Version ")
    log = client.get("/api/admin/audit?action=table.describe").json()
    assert log["total"] == 1 and log["items"][0]["details"]["description"] == t["description"]
