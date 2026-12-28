"""One-app hosting: the API also serves the built React page (single App Service, free plan)."""

import pytest

fastapi = pytest.importorskip("fastapi")
if not hasattr(fastapi.FastAPI, "middleware"):      # a stand-in without the real FastAPI stack
    pytest.skip("needs the real FastAPI", allow_module_level=True)

from test.helpers import make_client  # noqa: E402


@pytest.fixture
def web(tmp_path):
    folder = tmp_path / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<!doctype html><title>CatOS</title>")
    (folder / "assets" / "app.js").write_text("console.log('hi')")
    (folder / "favicon.svg").write_text("<svg/>")
    return folder


def test_page_routes_get_index_and_api_still_wins(tmp_path, web):
    client = make_client(tmp_path, web_dir=str(web))
    assert "CatOS" in client.get("/").text
    assert "CatOS" in client.get("/catalog/12?tab=quality").text            # browser routes -> index.html
    assert client.get("/assets/app.js").text.startswith("console")
    assert client.get("/favicon.svg").text == "<svg/>"
    assert client.get("/api/summary").json()["store"]                        # API unchanged
    assert client.get("/api/no-such-thing").status_code == 404               # not the page
    assert client.get("/../../etc/passwd").status_code in (200, 404)
    assert "root:" not in client.get("/..%2F..%2Fetc%2Fpasswd").text          # never outside the folder
    assert client.get("/").headers["x-content-type-options"] == "nosniff"


def test_without_a_build_it_is_api_only(tmp_path):
    client = make_client(tmp_path, web_dir=str(tmp_path / "missing"))
    assert client.get("/").json()["docs"] == "/docs"
