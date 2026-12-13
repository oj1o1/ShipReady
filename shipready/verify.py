"""Prove an app still does what it did before shipready touched it.

Before any change, shipready records the app's behaviour: every GET page or
API it serves, with its status and response. After each fix it records again
and compares. Each run happens in a separate Python process on a fresh copy of
the app, so its data files and imports can't leak between runs.

After sign-in is added, the "after" run signs in as a verifier account, and
also checks that a stranger with no sign-in is now turned away.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKIP = {"/healthz", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


def _routes(app, framework: str) -> list[str]:
    if framework == "flask":
        return sorted({r.rule for r in app.url_map.iter_rules()
                       if "GET" in r.methods and not r.arguments
                       and r.endpoint != "static" and r.rule not in SKIP})
    out = []
    for r in app.routes:
        path = getattr(r, "path", "")
        methods = getattr(r, "methods", set()) or set()
        if "GET" in methods and "{" not in path and path not in SKIP:
            out.append(path)
    return sorted(set(out))


def _digest(resp_body: bytes) -> str:
    try:
        norm = json.dumps(json.loads(resp_body), sort_keys=True).encode()
    except (ValueError, UnicodeDecodeError):
        norm = resp_body
    return hashlib.sha256(norm).hexdigest()[:16]


def _runner(app_dir: str, entry: str, framework: str, var: str, token: str) -> dict:
    sys.path.insert(0, app_dir)
    os.chdir(app_dir)
    spec = importlib.util.spec_from_file_location("shipready_target", Path(app_dir) / entry)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app = getattr(mod, var)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if framework == "flask":
        client = app.test_client()
        get = lambda p, h: (lambda r: (r.status_code, r.data))(client.get(p, headers=h))
    else:
        from fastapi.testclient import TestClient
        client = TestClient(app)
        get = lambda p, h: (lambda r: (r.status_code, r.content))(client.get(p, headers=h))
    pages, strangers = {}, {}
    for path in _routes(app, framework):
        status, body = get(path, headers)
        pages[path] = [status, _digest(body)]
        if token:
            strangers[path] = get(path, {})[0]
    health = get("/healthz", {})[0]
    return {"pages": pages, "strangers": strangers, "health": health}


def snapshot(app_dir: Path, entry: str, framework: str, var: str,
             env: dict[str, str] | None = None, signed_in: bool = False) -> dict:
    """Run the app in a fresh process on a fresh copy and record its behaviour."""
    token = ""
    if signed_in:
        from .cloud.idp import issue_token
        token = issue_token("test-runner@shipready")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "app"
        shutil.copytree(app_dir, work, ignore=shutil.ignore_patterns("*.db", "__pycache__", ".shipready*"))
        child_env = {**os.environ, **(env or {})}
        child_env["PYTHONPATH"] = os.pathsep.join(
            [str(Path(__file__).resolve().parents[1]), child_env.get("PYTHONPATH", "")])
        code = ("import json,sys; from shipready.verify import _runner; "
                "print('SHIPREADY_JSON'+json.dumps(_runner(*sys.argv[1:])))")
        proc = subprocess.run(
            [sys.executable, "-c", code, str(work), entry, framework, var, token],
            capture_output=True, text=True, env=child_env, timeout=120)
        for line in proc.stdout.splitlines():
            if line.startswith("SHIPREADY_JSON"):
                return {"ok": True, **json.loads(line[len("SHIPREADY_JSON"):])}
        return {"ok": False, "error": (proc.stderr or proc.stdout)[-2000:]}


def same_behaviour(before: dict, after: dict) -> tuple[bool, str]:
    if not after.get("ok"):
        return False, "The app no longer starts: " + after.get("error", "")[-300:]
    for path, (status, digest) in before.get("pages", {}).items():
        got = after["pages"].get(path)
        if got is None:
            return False, f"The page {path} disappeared."
        if got != [status, digest]:
            return False, f"The page {path} now answers differently (was {status}, now {got[0]})."
    return True, "Every page answers exactly as before."


def strangers_blocked(after: dict) -> bool:
    s = after.get("strangers", {})
    return bool(s) and all(code in (401, 403) for code in s.values())
