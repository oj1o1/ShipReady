"""A /healthz route the platform uses to decide whether a release is alive."""

from __future__ import annotations


def _has_route(app, path: str) -> bool:
    if hasattr(app, "url_map"):  # Flask
        return any(r.rule == path for r in app.url_map.iter_rules())
    return any(getattr(r, "path", None) == path for r in getattr(app, "routes", []))


def add_healthz(app):
    if _has_route(app, "/healthz"):
        return app
    if hasattr(app, "url_map"):  # Flask
        app.add_url_rule("/healthz", "shipready_healthz", lambda: {"status": "ok"})
    else:  # FastAPI / Starlette
        async def healthz():
            return {"status": "ok"}
        app.add_api_route("/healthz", healthz, methods=["GET"], include_in_schema=False)
    return app
