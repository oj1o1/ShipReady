"""Deploy: from the builder's folder to production, safely.

Every deploy goes through the same path:
  1. Harden gate: re-scan the exact code being shipped; anything serious that
     isn't fixed or accepted by a named person blocks the release.
  2. Staging: start the new release on its own port with only its own secrets.
  3. Health check: /healthz must answer, and the home page must not error.
  4. Promote: traffic switches to the new release; the old one is retired.
     If anything fails, the new release is stopped and the previous release
     keeps serving. Nobody has to notice.

Here the "company cloud" is processes on this machine. The same steps map onto
containers in the customer's AWS/GCP/Azure account in a real deployment.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import logging

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)

from .. import config
from ..scan import entrypoint, scan_app
from ..store import Store
from ..vault import Vault
from .idp import ensure_keys, issue_token

_PROCS: dict[int, subprocess.Popen] = {}
PKG_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class DeployResult:
    ok: bool
    app: str
    version: int
    message: str
    port: int | None = None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def is_alive(pid: int | None) -> bool:
    if not pid:
        return False
    proc = _PROCS.get(pid)
    if proc is not None:
        return proc.poll() is None
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop(pid: int | None) -> None:
    if not pid or not is_alive(pid):
        return
    proc = _PROCS.get(pid)
    if proc:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return
    try:
        if sys.platform == "win32":
            os.kill(pid, signal.SIGTERM)
        else:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass


def healthy(port: int, timeout: float = 12.0, pid: int | None = None) -> tuple[bool, str]:
    deadline = time.time() + timeout
    last = "no answer"
    while time.time() < deadline:
        if pid and not is_alive(pid):
            return False, "the app stopped while starting"
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2)
            if r.status_code == 200:
                token = issue_token("test-runner@shipready")
                home = httpx.get(f"http://127.0.0.1:{port}/", timeout=5,
                                 headers={"Authorization": f"Bearer {token}"})
                if home.status_code >= 500:
                    return False, f"the home page fails with error {home.status_code}"
                return True, "healthy"
            last = f"health check answered {r.status_code}"
        except httpx.HTTPError:
            last = "the app isn't answering"
        time.sleep(0.3)
    return False, last


class Cloud:
    def __init__(self, store: Store | None = None, vault: Vault | None = None):
        self.store = store or Store()
        self.vault = vault or Vault()
        self.root = config.home() / "releases"
        self.root.mkdir(exist_ok=True)

    # ------------------------------------------------------------ queries
    def releases(self, app: str) -> list[dict]:
        return self.store.q("SELECT * FROM releases WHERE app=? ORDER BY version", app)

    def prod(self, app: str) -> dict | None:
        rows = self.store.q("SELECT * FROM releases WHERE app=? AND stage='production' "
                            "ORDER BY version DESC LIMIT 1", app)
        return rows[0] if rows else None

    # ------------------------------------------------------------ process control
    def _env(self, app: str) -> dict[str, str]:
        info = self.store.app(app) or {}
        env = {k: v for k, v in os.environ.items() if not k.startswith("SHIPREADY_SECRET")}
        env.update(self.vault.env_for(app))           # this app's secrets only
        env["SHIPREADY_APP"] = app
        env["SHIPREADY_ALLOWED_GROUPS"] = ",".join(info.get("groups", []))
        env["SHIPREADY_IDP_PUBKEY"] = str(ensure_keys())
        env["SHIPREADY_HOME"] = str(config.home())
        env["PYTHONPATH"] = os.pathsep.join([str(PKG_ROOT), env.get("PYTHONPATH", "")])
        return env

    def start(self, release: dict, port: int) -> int:
        path = Path(release["path"])
        entry, framework, var = entrypoint(path)
        log = open(release["log"], "a")
        log.write(f"--- start v{release['version']} on port {port} at {time.ctime()}\n")
        log.flush()
        popen_kwargs: dict = {}
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            [sys.executable, "-m", "shipready.cloud.launch", str(path),
             str(entry.relative_to(path)), framework, var, str(port)],
            stdout=log, stderr=subprocess.STDOUT, env=self._env(release["app"]),
            **popen_kwargs)
        _PROCS[proc.pid] = proc
        self.store.x("UPDATE releases SET pid=?, port=? WHERE id=?", proc.pid, port, release["id"])
        return proc.pid

    # ------------------------------------------------------------ deploy
    def harden_gate(self, path: Path, app: str) -> list[str]:
        accepted = {json.loads(r["detail"] or "{}").get("ref") for r in self.store.q(
            "SELECT detail FROM requests WHERE app=? AND kind='finding' AND status='approved'", app)}
        blocking = []
        for f in scan_app(path):
            if f.severity in ("critical", "high") and f"{f.rule} {f.file}:{f.line}" not in accepted:
                blocking.append(f"{f.message} ({f.file}:{f.line})")
        return blocking

    def deploy(self, app: str, actor: str = "shipready") -> DeployResult:
        info = self.store.app(app)
        if not info:
            return DeployResult(False, app, 0, f"I don't know an app called {app}. Run make-ready first.")
        prev = self.prod(app)
        version = (max([r["version"] for r in self.releases(app)], default=0)) + 1
        dest = self.root / app / f"v{version}"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(info["path"], dest,
                        ignore=shutil.ignore_patterns(".shipready", "*.db", "__pycache__", ".git"))
        log = str(dest.parent / f"v{version}.log")
        rid = self.store.x(
            "INSERT INTO releases(app, version, stage, status, path, log, created) VALUES(?,?,?,?,?,?,?)",
            app, version, "staging", "starting", str(dest), log, time.time())
        release = self.store.q("SELECT * FROM releases WHERE id=?", rid)[0]

        blocking = self.harden_gate(dest, app)
        if blocking:
            self.store.x("UPDATE releases SET stage='blocked', status='failed policy' WHERE id=?", rid)
            self.store.audit(actor, "deploy", app, "blocked", {"version": version, "issues": blocking})
            return DeployResult(False, app, version,
                                "I held this release because it isn't safe yet: " + "; ".join(blocking))

        port = free_port()
        pid = self.start(release, port)
        ok, why = healthy(port, pid=pid)
        if not ok:
            stop(pid)
            from .ops import _tail, diagnose
            kind, cause = diagnose(_tail(log), is_alive(pid))
            if kind != "killed":
                why = cause
            self.store.x("UPDATE releases SET stage='rolled-back', status=? WHERE id=?", why, rid)
            kept = f" Version {prev['version']} is still serving, so nobody was affected." if prev else ""
            self.store.audit(actor, "deploy", app, "rolled back", {"version": version, "reason": why})
            return DeployResult(False, app, version,
                                f"Version {version} failed its health check ({why}), so I stopped it.{kept}")

        # Promote: switch traffic, retire the old release.
        self.store.x("UPDATE releases SET stage='production', status='serving' WHERE id=?", rid)
        if prev:
            stop(prev["pid"])
            self.store.x("UPDATE releases SET stage='retired', status='replaced' WHERE id=?", prev["id"])
        self.store.set_app(app, status="live")
        self.store.audit(actor, "deploy", app, "promoted", {"version": version, "port": port})
        return DeployResult(True, app, version,
                            f"Version {version} passed staging checks and is live.", port)

    def restart(self, release: dict) -> tuple[bool, str]:
        stop(release.get("pid"))
        port = release.get("port") or free_port()
        pid = self.start(release, port)
        return healthy(port, pid=pid)

    def rollback(self, app: str, actor: str = "shipready") -> tuple[bool, str]:
        current = self.prod(app)
        older = self.store.q(
            "SELECT * FROM releases WHERE app=? AND stage IN ('retired') AND version < ? "
            "ORDER BY version DESC LIMIT 1", app, current["version"] if current else 10**9)
        if not older:
            return False, "there's no earlier healthy version to go back to"
        target = older[0]
        port = free_port()
        pid = self.start(target, port)
        ok, why = healthy(port, pid=pid)
        if not ok:
            return False, f"version {target['version']} didn't come up either ({why})"
        if current:
            stop(current["pid"])
            self.store.x("UPDATE releases SET stage='rolled-back', status='replaced' WHERE id=?", current["id"])
        self.store.x("UPDATE releases SET stage='production', status='serving' WHERE id=?", target["id"])
        self.store.audit(actor, "rollback", app, "done", {"to_version": target["version"]})
        return True, f"rolled back to version {target['version']}"

    def stop_all(self) -> None:
        for r in self.store.q("SELECT pid FROM releases WHERE pid IS NOT NULL"):
            stop(r["pid"])
