"""
Small helpers the module routers share. Only routers import FastAPI; services never do.

    ctx  = Depends(get_ctx)        the running app's Context (settings, db, services)
    user = Depends(current_user)   who is signed in, with their roles
"""

from fastapi import Request

from app.core.auth import User, signed_in_email
from app.core.errors import Unauthorized


def get_ctx(request: Request):
    return request.app.state.ctx


def current_user(request: Request) -> User:
    ctx = request.app.state.ctx
    s = ctx.settings
    email = signed_in_email(request.headers, s.auth_mode, s.dev_default_user)
    if not email:
        if s.auth_mode in ("swa", "easyauth"):
            raise Unauthorized("You are not signed in. Open the app through its Azure address to sign in.")
        return User(email="")   # dev mode, nobody picked in "Acting as": no access
    return ctx.service("admin").load_user(email)
