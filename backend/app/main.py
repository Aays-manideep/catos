"""
Builds the web app from the enabled modules.

    uvicorn main:app --reload        (main.py at the project root just imports this)

Each module (app/<name>/__init__.py) brings its tables, service and routes. This file only
wires them together and adds what every module shares: /api/summary, /health and the page.
"""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import JSONResponse

from app.core.auth import AUTH_MODES, User, require
from app.core.connectors.registry import available_sources
from app.core.database import Database, make_database
from app.core.errors import AppError, NotFound
from app.core.modules import build_context
from app.core.secrets import load_secrets
from app.core.web import current_user, get_ctx

log = logging.getLogger("uvicorn.error")   # shows up in the uvicorn terminal


def _core_router(with_page: bool = False) -> APIRouter:
    router = APIRouter(tags=["system"])

    @router.get("/health")
    def health():
        return {"status": "ok"}

    @router.get("/api/summary")
    def summary(user: User = Depends(current_user), ctx=Depends(get_ctx)):
        require(user, "catalog.view")
        out = {"modules": [{"name": m.name, "title": m.title} for m in ctx.modules.values() if m.router],
               "source_types": available_sources(),
               "max_schemas_per_product": ctx.settings.max_schemas_per_product,
               "store": ctx.db.describe()}   # e.g. "Azure SQL server/database" (names only, no secrets)
        for module in ctx.modules.values():
            if module.summary:
                out.update(module.summary(ctx))
        return out

    if not with_page:
        @router.get("/", include_in_schema=False)
        def root():
            # The page is the React app in ../frontend (Azure Static Web Apps; `npm run dev` on a laptop).
            return {"app": "metadata platform API", "docs": "/docs", "health": "/health"}

    return router


def web_folder(settings) -> Optional[Path]:
    """
    The built React app, when this API should serve the page too ("one app" hosting: a single App Service,
    no Static Web App, so it fits the free plan). WEB_DIR in .env, else backend/web if the deploy put it there.
    None = API only (the page is on Static Web Apps, or `npm run dev` on a laptop).
    """
    folder = Path(getattr(settings, "web_dir", None) or Path(__file__).resolve().parent.parent / "web")
    return folder if (folder / "index.html").is_file() else None


def _serve_page(app: FastAPI, folder: Path) -> None:
    """The React files under /, and index.html for every other page URL (the app routes in the browser)."""
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    root = folder.resolve()
    if (root / "assets").is_dir():   # hashed file names: safe to cache for a long time
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.middleware("http")
    async def headers(request, call_next):   # what staticwebapp.config.json sets on Static Web Apps
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        # no other site may show CatOS inside a frame (clickjacking), plugins are off, and browsers stay on HTTPS
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'; object-src 'none'; base-uri 'self'")
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str):
        if path.split("/")[0] in ("api", ".auth", "docs", "openapi.json", "health"):
            raise NotFound(f"Nothing at /{path}")
        file = (root / path).resolve()
        if path and file.is_file() and root in file.parents:
            return FileResponse(file)
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})


def check_sign_in(settings, environ=os.environ) -> None:
    """The "Acting as" switcher lets anyone pick who they are, so it must never run on Azure."""
    if settings.auth_mode not in AUTH_MODES:
        raise RuntimeError(f"AUTH_MODE must be one of {', '.join(AUTH_MODES)}, not '{settings.auth_mode}'")
    if settings.auth_mode == "dev" and environ.get("WEBSITE_SITE_NAME"):   # set by Azure App Service
        raise RuntimeError("AUTH_MODE=dev is for your laptop only. On Azure set AUTH_MODE=swa (page on Static Web "
                           "Apps) or AUTH_MODE=easyauth (one App Service with sign-in turned on).")


def sign_in_off_reason(settings, environ=os.environ) -> Optional[str]:
    """
    AUTH_MODE=easyauth trusts the x-ms-client-principal headers. App Service removes those headers from
    incoming requests only while its sign-in is turned on. If the code is deployed before sign-in is on (or
    sign-in is switched off later), anyone could send the headers and pretend to be an admin. App Service tells
    the app whether sign-in is on with WEBSITE_AUTH_ENABLED, so we check it and serve nothing until it is.
    """
    if settings.auth_mode != "easyauth" or not environ.get("WEBSITE_SITE_NAME"):
        return None                                   # laptop, or Static Web Apps in front
    if str(environ.get("WEBSITE_AUTH_ENABLED", "")).strip().lower() == "true":
        return None
    return ("Sign-in isn't turned on for this app yet, so CatOS serves nothing. Turn it on in App Service > "
            "Authentication (Microsoft, Require authentication), then restart the app.")


def create_app(settings=None, db: Optional[Database] = None, modules: Optional[str] = None,
               start_background: bool = True) -> FastAPI:
    """settings/db/modules default to .env. Tests pass their own (e.g. a temporary database)."""
    if settings is None:
        from app.core.config import settings
    check_sign_in(settings)
    load_secrets(settings)          # Key Vault -> settings (no secrets in .env)
    db = db or make_database(settings)
    ctx = build_context(settings, db, modules or settings.modules)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        log.info("Metadata store: %s", db.describe())
        log.info("Modules: %s", ", ".join(ctx.modules))
        if start_background:
            for m in ctx.modules.values():
                if m.on_startup:
                    m.on_startup(ctx)
        yield
        for m in reversed(list(ctx.modules.values())):
            if m.on_shutdown:
                m.on_shutdown(ctx)

    app = FastAPI(
        title=settings.app_name,
        description="Connects data sources, scans their metadata on a schedule, has people review it, "
                    "and serves it as a catalog with data products. Built from modules: "
                    + ", ".join(m.title for m in ctx.modules.values()) + ".",
        version="0.3.0",
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    locked = sign_in_off_reason(settings)
    if locked:
        log.error(locked)

        @app.middleware("http")
        async def closed_until_sign_in(request, call_next):   # nothing but /health until sign-in is on
            if request.url.path == "/health":
                return await call_next(request)
            return JSONResponse(status_code=503, content={"detail": locked})

    @app.exception_handler(AppError)
    async def app_error(request, exc: AppError):
        return JSONResponse(status_code=exc.status, content={"detail": exc.message})

    folder = web_folder(settings)
    app.include_router(_core_router(with_page=folder is not None))
    for m in ctx.modules.values():
        if m.router:
            app.include_router(m.router())
    if folder:
        _serve_page(app, folder)      # last, so /api routes always win
        log.info("Serving the page from %s", folder)
    return app
