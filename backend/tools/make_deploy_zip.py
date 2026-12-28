"""
Build the zip that goes to Azure App Service (one app: the API also serves the page).

    cd frontend; npm run build; cd ..\\backend
    .\\.venv\\Scripts\\python -m tools.make_deploy_zip

It packs backend/ (without .env, the virtual environment, local data, caches and key files) plus the built
page from frontend/dist as web/, then opens the zip again and refuses to finish if anything secret-looking
is inside. Paths are written with "/" so Linux unpacks them correctly (Windows PowerShell's
Compress-Archive writes "\\", which App Service can't use).

Output: catos.zip in the project folder. Upload it with:
    az webapp deploy -g data-pulse-rg -n aays-meta-api --src-path catos.zip --type zip
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PROJECT = BACKEND.parent

SKIP_DIRS = {".venv", "venv", "data", "__pycache__", ".pytest_cache", "web", "node_modules", ".git", ".idea", ".vscode"}
SKIP_FILES = {".env"}
SKIP_SUFFIXES = {".p8", ".pem", ".key", ".pfx", ".db", ".sqlite", ".pyc", ".log", ".zip"}


def _skipped(rel: Path) -> bool:
    if any(part in SKIP_DIRS for part in rel.parts[:-1]):
        return True
    name = rel.name
    if name in SKIP_FILES or (name.startswith(".env") and name != ".env.example"):
        return True
    return rel.suffix.lower() in SKIP_SUFFIXES


def forbidden(names: list[str]) -> list[str]:
    """Anything in the zip that must never leave the laptop."""
    bad = []
    for n in names:
        parts = n.split("/")
        last = parts[-1]
        if (last == ".env" or (last.startswith(".env") and last != ".env.example")
                or Path(last).suffix.lower() in {".p8", ".pem", ".key", ".pfx", ".db", ".sqlite"}
                or ".venv" in parts or "\\" in n):
            bad.append(n)
    return bad


def src_hash(frontend: Path) -> str:
    """The same fingerprint frontend/scripts/stamp-build.mjs writes after `npm run build`: every file of src/
    plus index.html, by path and bytes (Windows line endings counted as Linux ones, so both agree)."""
    files = [f for f in (frontend / "src").rglob("*") if f.is_file()] + [frontend / "index.html"]
    h = hashlib.sha256()
    for rel in sorted(f.relative_to(frontend).as_posix() for f in files if f.is_file()):
        h.update((rel + "\n").encode())
        h.update((frontend / rel).read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\n")
    return h.hexdigest()


def stale_page(dist: Path, src: Path) -> bool:
    """True when the page code changed after the last `npm run build` (the build would ship an old page).
    With dist/build-stamp.json (written by the build): compare the code's fingerprint, which works whatever the
    file times say. Unzipping an update gives files the zip's times, so times alone can miss a stale build."""
    index = dist / "index.html"
    if not index.is_file() or not src.is_dir():
        return False
    stamp = dist / "build-stamp.json"
    if stamp.is_file():
        try:
            return json.loads(stamp.read_text(encoding="utf-8")).get("src_hash") != src_hash(src.parent)
        except (ValueError, OSError):
            return True
    newest = max((f.stat().st_mtime for f in src.rglob("*") if f.is_file()), default=0)
    return newest > index.stat().st_mtime


def build(out: Path, dist: Path, require_page: bool = True, src: Path | None = None) -> list[str]:
    if require_page and not (dist / "index.html").is_file():
        sys.exit(f"No built page at {dist}. Run `npm run build` in the frontend folder first.")
    src = src if src is not None else dist.parent / "src"
    if require_page and stale_page(dist, src):
        sys.exit("Stopped: the page code changed after the last build, so this zip would ship an old page.\n"
                 "Run `npm run build` in the frontend folder (check it ends with 'built in'), then try again.")
    names = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(BACKEND.rglob("*")):
            rel = f.relative_to(BACKEND)
            if f.is_file() and not _skipped(rel):
                name = rel.as_posix()
                if f.suffix == ".sh":   # Linux runs these: Windows line endings would break `bash startup.sh`
                    z.writestr(name, f.read_bytes().replace(b"\r", b""))
                else:
                    z.write(f, name)
                names.append(name)
        if dist.is_dir():
            for f in sorted(dist.rglob("*")):
                if f.is_file():
                    name = "web/" + f.relative_to(dist).as_posix()
                    z.write(f, name)
                    names.append(name)
    with zipfile.ZipFile(out) as z:                       # check what really went in
        inside = z.namelist()
    bad = forbidden(inside)
    if bad:
        out.unlink()
        sys.exit("Stopped: these must not be uploaded, so no zip was made:\n  " + "\n  ".join(bad))
    for must in ("main.py", "startup.sh", "requirements.txt"):
        if must not in inside:
            out.unlink()
            sys.exit(f"Stopped: {must} is missing from the zip.")
    return inside


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default=str(PROJECT / "catos.zip"))
    p.add_argument("--dist", default=str(PROJECT / "frontend" / "dist"))
    args = p.parse_args()
    out = Path(args.out)
    inside = build(out, Path(args.dist))
    page = sum(1 for n in inside if n.startswith("web/"))
    print(f"Made {out} ({out.stat().st_size / 1_048_576:.1f} MB): {len(inside) - page} API files + {page} page files.")
    print("Checked: no .env, no .venv, no key files, no local database inside.")


if __name__ == "__main__":
    main()
