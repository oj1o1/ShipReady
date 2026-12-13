"""The edge: every app lives at /apps/<name>/ behind company sign-in.

The edge checks the user's company identity and that the app is shared with
one of their groups, before any request reaches the app. It then forwards the
user's token, so the app's own sign-in check passes too (defence in depth).

    uvicorn shipready.cloud.edge:app --port 8080
"""

from __future__ import annotations

import html

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ..store import Store
from .deploy import Cloud
from .idp import USERS, ensure_keys, issue_token, verify_token

app = FastAPI(title="shipready edge")
store = Store()

PAGE = """<!doctype html><html><head><meta charset=utf-8><title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:640px;margin:60px auto;color:#1f2933}}
a,button{{color:#1f3a5f}} li{{margin:8px 0}} button{{padding:8px 14px;margin:4px;border:1px solid #1f3a5f;
background:#fff;border-radius:6px;cursor:pointer}} .muted{{color:#667}}</style></head><body>{body}</body></html>"""


def _user(request: Request) -> dict | None:
    token = request.cookies.get("shipready_session")
    if not token:
        return None
    try:
        return verify_token(token, ensure_keys().read_bytes())
    except Exception:
        return None


def _can_open(user: dict, app_row: dict) -> bool:
    return bool(set(user.get("groups", [])) & set(app_row.get("groups", [])))


@app.get("/login", response_class=HTMLResponse)
def login_page(next: str = "/"):
    buttons = "".join(
        f'<button name="email" value="{html.escape(e)}">{html.escape(u["name"])} '
        f'<span class=muted>({", ".join(u["groups"])})</span></button><br>'
        for e, u in USERS.items() if not e.endswith("@shipready"))
    body = (f"<h2>Sign in with your company account</h2><p class=muted>Local identity provider "
            f"(stands in for Okta / Entra ID).</p><form method=post action='/login'>"
            f"<input type=hidden name=next value='{html.escape(next)}'>{buttons}</form>")
    return PAGE.format(title="Sign in", body=body)


@app.post("/login")
def login(email: str = Form(...), next: str = Form("/")):
    resp = RedirectResponse(next if next.startswith("/") else "/", status_code=303)
    resp.set_cookie("shipready_session", issue_token(email), httponly=True, samesite="lax")
    store.audit(email, "sign-in", "edge", "allowed")
    return resp


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/login")
    apps = [a for a in store.q("SELECT * FROM apps ORDER BY name")]
    items = []
    for a in apps:
        a = store.app(a["name"])
        if _can_open(user, a):
            items.append(f'<li><a href="/apps/{a["name"]}/">{html.escape(a["name"])}</a> '
                         f'<span class=muted>owner {html.escape(a["owner"] or "")}</span></li>')
    body = (f"<h2>Apps for {html.escape(user['name'])}</h2><ul>{''.join(items) or '<li>No apps shared with you yet.</li>'}</ul>")
    return PAGE.format(title="Company apps", body=body)


@app.api_route("/apps/{name}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(name: str, path: str, request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse(f"/login?next=/apps/{name}/{path}")
    row = store.app(name)
    if not row:
        return JSONResponse({"error": "No app with that name."}, status_code=404)
    if not _can_open(user, row):
        store.audit(user["email"], "open-app", name, "denied", "not shared with user's groups")
        return JSONResponse({"error": "This app hasn't been shared with you. Ask its owner for access."},
                            status_code=403)
    prod = Cloud(store).prod(name)
    if not prod:
        return JSONResponse({"error": "This app isn't live yet."}, status_code=503)
    url = f"http://127.0.0.1:{prod['port']}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in ("host", "cookie", "content-length")}
    headers["Authorization"] = f"Bearer {request.cookies.get('shipready_session')}"
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.request(request.method, url, params=request.query_params,
                                 content=await request.body(), headers=headers)
    return Response(r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type"))
