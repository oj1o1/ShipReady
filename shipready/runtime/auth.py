"""Company sign-in for any Flask or FastAPI app, in one line: protect(app).

Every request must carry a token from the company identity provider, and the
user must be in a group the app is shared with. Apps are private by default:
if no groups are configured, nobody gets in. /healthz stays open so the
platform can check the app is alive.
"""

from __future__ import annotations

import os
from pathlib import Path

OPEN_PATHS = {"/healthz"}


def _public_key() -> bytes:
    path = os.environ.get("SHIPREADY_IDP_PUBKEY")
    if path:
        return Path(path).read_bytes()
    from .. import config
    from ..cloud.idp import ensure_keys
    return ensure_keys(config.home()).read_bytes()


def _allowed_groups() -> set[str]:
    raw = os.environ.get("SHIPREADY_ALLOWED_GROUPS", "")
    return {g.strip() for g in raw.split(",") if g.strip()}


def check(auth_header: str | None, cookie: str | None) -> tuple[int, dict | str]:
    """Return (200, user) or (status, plain-English reason)."""
    from ..cloud.idp import verify_token

    token = None
    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    elif cookie:
        token = cookie
    if not token:
        return 401, "Please sign in with your company account."
    try:
        user = verify_token(token, _public_key())
    except Exception:
        return 401, "Your sign-in has expired or isn't valid. Please sign in again."
    groups = set(user.get("groups", []))
    if "*" in groups or groups & _allowed_groups():
        return 200, user
    return 403, "This app hasn't been shared with you. Ask its owner for access."


def protect(app):
    if hasattr(app, "before_request"):  # Flask
        from flask import g, jsonify, request

        @app.before_request
        def _shipready_sign_in():
            if request.path in OPEN_PATHS:
                return None
            status, result = check(request.headers.get("Authorization"),
                                   request.cookies.get("shipready_session"))
            if status != 200:
                return jsonify({"error": result}), status
            g.user = result
            return None

        return app

    # FastAPI / Starlette
    from starlette.responses import JSONResponse

    @app.middleware("http")
    async def _shipready_sign_in(request, call_next):
        if request.url.path in OPEN_PATHS:
            return await call_next(request)
        status, result = check(request.headers.get("authorization"),
                               request.cookies.get("shipready_session"))
        if status != 200:
            return JSONResponse({"error": result}, status_code=status)
        request.state.user = result
        return await call_next(request)

    return app
