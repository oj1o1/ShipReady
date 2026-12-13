"""IT console: one page with control, visibility and trust across every app.

    uvicorn shipready.console.app:app --port 8090
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..cloud.deploy import Cloud
from ..cloud.idp import USERS, ensure_keys, issue_token, verify_token
from ..model_gateway import month_spend
from ..store import Store

app = FastAPI(title="shipready IT console")
env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"),
                  autoescape=select_autoescape())
store = Store()


def _user(request: Request) -> dict | None:
    try:
        return verify_token(request.cookies.get("shipready_session", ""), ensure_keys().read_bytes())
    except Exception:
        return None


def _ago(ts: float | None) -> str:
    if not ts:
        return ""
    s = int(time.time() - ts)
    return f"{s}s ago" if s < 60 else f"{s // 60}m ago" if s < 3600 else f"{s // 3600}h ago"


def overview() -> dict:
    cloud = Cloud(store)
    apps = []
    for row in store.q("SELECT name FROM apps ORDER BY name"):
        a = store.app(row["name"])
        f = {r["status"]: r["n"] for r in store.q(
            "SELECT status, COUNT(*) n FROM findings WHERE app=? GROUP BY status", a["name"])}
        budget = store.q("SELECT monthly_usd FROM budgets WHERE app=?", a["name"])
        prod = cloud.prod(a["name"])
        apps.append({**a, "fixed": f.get("fixed", 0), "open": f.get("needs-person", 0),
                     "live": f"v{prod['version']}" if prod else "not live",
                     "spend": month_spend(store, a["name"]),
                     "budget": budget[0]["monthly_usd"] if budget else 0})
    queue = []
    for r in store.q("SELECT * FROM requests WHERE status='waiting' ORDER BY created DESC"):
        d = json.loads(r["detail"] or "{}")
        why = d.get("why") or d.get("reason") or ""
        queue.append({**r, "why": "; ".join(why) if isinstance(why, list) else why, "ago": _ago(r["created"])})
    agent_log = []
    for r in store.q("SELECT * FROM audit WHERE action LIKE 'agent.%' AND action != 'agent.grant' "
                     "ORDER BY id DESC LIMIT 40"):
        d = json.loads(r["detail"] or "{}") if r["detail"].startswith("{") else {}
        agent_log.append({**r, "what": d.get("what", ""), "why": d.get("why", ""), "ago": _ago(r["ts"])})
    incidents = [{**i, "timeline": json.loads(i["timeline"] or "[]"), "ago": _ago(i["opened"])}
                 for i in store.q("SELECT * FROM incidents ORDER BY id DESC LIMIT 10")]
    audit = [{**r, "ago": _ago(r["ts"])} for r in store.q("SELECT * FROM audit ORDER BY id DESC LIMIT 30")]
    agents = [{**a, "scopes": json.loads(a["scopes"])} for a in store.q("SELECT * FROM agents ORDER BY name")]
    totals = {
        "apps": len(apps), "live": sum(1 for a in apps if a["live"] != "not live"),
        "fixed": sum(a["fixed"] for a in apps), "waiting": len(queue),
        "blocked": store.q("SELECT COUNT(*) n FROM audit WHERE action LIKE 'agent.%' "
                           "AND decision IN ('blocked','denied')")[0]["n"],
        "spend": sum(a["spend"] for a in apps),
    }
    return {"apps": apps, "queue": queue, "agent_log": agent_log, "incidents": incidents,
            "audit": audit, "agents": agents, "totals": totals}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/login")
    if "it" not in user.get("groups", []):
        return HTMLResponse("<p>The IT console is for the IT team.</p>", status_code=403)
    return env.get_template("console.html").render(user=user, **overview())


@app.get("/login", response_class=HTMLResponse)
def login_page():
    opts = "".join(f"<button name=email value='{e}'>{u['name']}</button>"
                   for e, u in USERS.items() if "it" in u["groups"])
    return f"<form method=post style='font-family:system-ui;margin:60px'><h3>IT sign-in</h3>{opts}</form>"


@app.post("/login")
def login(email: str = Form(...)):
    r = RedirectResponse("/", status_code=303)
    r.set_cookie("shipready_session", issue_token(email), httponly=True, samesite="lax")
    return r


@app.post("/requests/{rid}")
def decide(rid: int, request: Request, decision: str = Form(...)):
    user = _user(request)
    if not user or "it" not in user.get("groups", []):
        return RedirectResponse("/login", status_code=303)
    store.decide(rid, decision == "approve", user["email"])
    return RedirectResponse("/", status_code=303)
