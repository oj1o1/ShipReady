"""shipready-mcp: the tools a builder's own AI agent calls.

Add it to Claude Code, Codex or OpenCode, and the builder can just say
"make this ready to share with Finance". The agent calls these tools instead
of guessing, copying keys or opening the app to the world.

    claude mcp add shipready -- python -m shipready.mcp_server
"""

from __future__ import annotations

import tempfile
from pathlib import Path

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import explain
from .cloud.deploy import Cloud
from .pipeline import make_ready
from .scan import scan_app
from .store import Store

server = _Server(
    "shipready",
    instructions=(
        "Use these tools to make apps safe to share inside the company. Never write secrets, "
        "passwords or API keys into code; never call model providers directly; never open an app "
        "to everyone without asking the user. Explain results to the user in plain words."),
)

AUTH_PATTERNS = {
    "flask": "from flask import Flask\nfrom shipready.runtime import protect, add_healthz\n\n"
             "app = Flask(__name__)\nprotect(app)       # company sign-in on every page\n"
             "add_healthz(app)   # lets the platform check the app is alive\n",
    "fastapi": "from fastapi import FastAPI\nfrom shipready.runtime import protect, add_healthz\n\n"
               "app = FastAPI()\nprotect(app)\nadd_healthz(app)\n",
}


@server.tool()
def make_ready_to_share(app_folder: str, app_name: str, owner_email: str, share_with: str = "") -> str:
    """Make an app safe to share: fix secrets, sign-in, unsafe queries, model calls and old
    libraries, and prove the app still works. share_with: comma-separated groups, e.g. "finance"."""
    groups = [g.strip() for g in share_with.split(",") if g.strip()] or None
    return make_ready(Path(app_folder), app_name, owner_email, groups).builder_text()


@server.tool()
def deploy_app(app_name: str) -> str:
    """Ship the app to the company cloud: staging first, then live if it passes its checks."""
    return Cloud().deploy(app_name, actor="builder-agent").message


@server.tool()
def share_app(app_name: str, groups: str, requested_by: str) -> str:
    """Choose who can open the app. Sharing with "everyone" needs IT approval."""
    store = Store()
    wanted = [g.strip() for g in groups.split(",") if g.strip()]
    if "everyone" in wanted:
        rid = store.request("share", app_name, f"Share {app_name} with everyone", {"groups": wanted},
                            requested_by=requested_by)
        return f"Sharing with the whole company needs IT's OK. I've sent the request (#{rid})."
    store.set_app(app_name, groups=wanted)
    store.audit(requested_by, "app.share", app_name, "allowed", {"groups": wanted})
    return f"{app_name} is now shared with: {', '.join(wanted)}."


@server.tool()
def get_auth_pattern(framework: str = "flask") -> str:
    """The one correct way to add company sign-in and a health check."""
    return AUTH_PATTERNS.get(framework.lower(), AUTH_PATTERNS["flask"])


@server.tool()
def check_code(code: str, filename: str = "app.py") -> str:
    """Check a piece of code for problems before writing it to disk."""
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, filename).write_text(code)
        findings = scan_app(Path(tmp))
    if not findings:
        return "No problems found."
    return "\n".join("- " + explain.for_builder(f, fixed=False, reason="fix this before saving.")
                     for f in findings)


@server.tool()
def request_data_access(app_name: str, source: str, scope: str, reason: str, requested_by: str) -> str:
    """Ask IT for access to a company system (e.g. source="SAP", scope="orders:read").
    The app never gets raw credentials; IT approves once and the platform connects it."""
    rid = Store().request("data-access", app_name, f"{source} {scope} for {app_name}",
                          {"source": source, "scope": scope, "reason": reason}, requested_by=requested_by)
    return f"Request #{rid} sent to IT: {source} ({scope}). You'll be told when it's approved."


@server.tool()
def request_model_access(app_name: str, model: str, reason: str, requested_by: str) -> str:
    """Ask IT to approve a model that isn't on the approved list."""
    rid = Store().request("model-access", app_name, f"Use {model} in {app_name}",
                          {"model": model, "reason": reason}, requested_by=requested_by)
    return f"Request #{rid} sent to IT. Until then, calls are routed to an approved model."


@server.tool()
def app_status(app_name: str) -> str:
    """Where the app stands: findings, release, and anything waiting on a person."""
    store = Store()
    app = store.app(app_name)
    if not app:
        return f"I don't know an app called {app_name}."
    fixed = store.q("SELECT COUNT(*) n FROM findings WHERE app=? AND status='fixed'", app_name)[0]["n"]
    waiting = store.q("SELECT summary FROM requests WHERE app=? AND status='waiting'", app_name)
    prod = Cloud(store).prod(app_name)
    live = f"version {prod['version']} is live" if prod else "not live yet"
    lines = [f"{app_name}: {live}; {fixed} problems fixed; shared with "
             f"{', '.join(app['groups']) or 'nobody yet'}."]
    lines += [f"Waiting on a person: {w['summary']}" for w in waiting]
    return "\n".join(lines)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
