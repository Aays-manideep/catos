"""The deploy zip: everything the app needs, nothing secret, Linux-style paths."""

import zipfile

import pytest

from tools import make_deploy_zip as mdz


@pytest.fixture
def project(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    for rel, text in {
        "main.py": "app = 1", "requirements.txt": "fastapi",
        "app/core/config.py": "x = 1", ".env": "KEY_VAULT_URL=x", ".env.example": "KEY_VAULT_URL=",
        ".venv/Lib/site.py": "", "data/metadata_catalog.db": "", "app/__pycache__/x.pyc": "",
        "snowflake_key.p8": "-----BEGIN PRIVATE KEY-----", "web/old.html": "stale build",
    }.items():
        f = backend / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    (backend / "startup.sh").write_bytes(b"#!/bin/bash\r\nset -e\r\n")   # bytes: same on Windows and Linux
    dist = tmp_path / "frontend" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>CatOS</title>")
    (dist / "assets" / "app.js").write_text("js")
    monkeypatch.setattr(mdz, "BACKEND", backend)
    return tmp_path, dist


def test_zip_has_the_app_and_page_and_nothing_secret(project):
    root, dist = project
    out = root / "catos.zip"
    names = mdz.build(out, dist)
    assert {"main.py", "startup.sh", "requirements.txt", "app/core/config.py", ".env.example",
            "web/index.html", "web/assets/app.js"} <= set(names)
    for never in (".env", "snowflake_key.p8", "data/metadata_catalog.db", ".venv/Lib/site.py",
                  "app/__pycache__/x.pyc", "web/old.html"):
        assert never not in names
    assert all("\\" not in n for n in zipfile.ZipFile(out).namelist())


def test_no_page_build_stops(project, tmp_path):
    root, _ = project
    with pytest.raises(SystemExit, match="npm run build"):
        mdz.build(root / "catos.zip", tmp_path / "nope")


def test_forbidden_catches_secrets_and_windows_paths():
    assert mdz.forbidden(["a/.env", "k.p8", "app\\core.py", ".venv/x", "data/x.db", "ok.py", ".env.example"]) == [
        "a/.env", "k.p8", "app\\core.py", ".venv/x", "data/x.db"]


def test_startup_script_gets_linux_line_endings(project):
    root, dist = project
    out = root / "catos.zip"
    mdz.build(out, dist)
    assert zipfile.ZipFile(out).read("startup.sh") == b"#!/bin/bash\nset -e\n"


def test_a_page_build_older_than_the_code_is_refused(project):
    import os
    root, dist = project
    src = dist.parent / "src"
    src.mkdir()
    (src / "App.tsx").write_text("new code")
    old = (dist / "index.html").stat().st_mtime - 3600            # the build is an hour older than the code
    os.utime(dist / "index.html", (old, old))
    with pytest.raises(SystemExit, match="npm run build"):
        mdz.build(root / "catos.zip", dist)
    os.utime(src / "App.tsx", (old - 60, old - 60))                # code older than the build: fine
    assert "web/index.html" in mdz.build(root / "catos.zip", dist)


def test_stale_page_uses_the_build_fingerprint_not_file_times(tmp_path):
    """Unzipping an update gives files the zip's (older) times, so a time check alone let an old page through.
    With the fingerprint the build writes, a changed file is caught whatever its time says."""
    import json, os
    from tools.make_deploy_zip import src_hash, stale_page
    fe = tmp_path / "frontend"
    (fe / "src").mkdir(parents=True)
    (fe / "dist").mkdir()
    (fe / "index.html").write_bytes(b"<html></html>\n")
    (fe / "src" / "a.tsx").write_bytes(b"export const a = 1;\r\n")      # Windows line ending
    (fe / "dist" / "index.html").write_text("built")
    (fe / "dist" / "build-stamp.json").write_text(json.dumps({"src_hash": src_hash(fe)}))
    assert stale_page(fe / "dist", fe / "src") is False
    # same code with Linux line endings: same fingerprint
    (fe / "src" / "a.tsx").write_bytes(b"export const a = 1;\n")
    assert stale_page(fe / "dist", fe / "src") is False
    # changed code, but given a time far in the past (as Expand-Archive does): still caught
    (fe / "src" / "a.tsx").write_bytes(b"export const a = 2;\n")
    os.utime(fe / "src" / "a.tsx", (1_000_000, 1_000_000))
    assert stale_page(fe / "dist", fe / "src") is True
    # a new file is caught too
    (fe / "src" / "a.tsx").write_bytes(b"export const a = 1;\n")
    (fe / "src" / "b.tsx").write_bytes(b"x")
    os.utime(fe / "src" / "b.tsx", (1_000_000, 1_000_000))
    assert stale_page(fe / "dist", fe / "src") is True
    # an unreadable stamp counts as stale (rebuild to be sure)
    (fe / "dist" / "build-stamp.json").write_text("{not json")
    assert stale_page(fe / "dist", fe / "src") is True
