"""The ops agent: watches every live app and fixes it when it breaks.

On an alarm it reads the app's log, works out the cause, applies the smallest
fix that can work (restart, re-bind a secret, roll back), checks the app is
healthy again, and writes the whole incident down in plain English.

Diagnosis is rule-based on purpose: an ops agent that guesses can make an
outage worse. Each rule names the evidence it found in the log.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..store import Store
from ..vault import Vault
from .deploy import Cloud, healthy, is_alive


@dataclass
class Incident:
    app: str
    alarm: str
    cause: str = ""
    fix: str = ""
    resolved: bool = False
    timeline: list[tuple[str, str]] = field(default_factory=list)

    def log(self, text: str) -> None:
        self.timeline.append((time.strftime("%H:%M:%S"), text))

    def text(self) -> str:
        lines = [f"Incident on {self.app}: {self.alarm}"]
        lines += [f"  {t}  {msg}" for t, msg in self.timeline]
        lines.append(f"  Status: {'resolved' if self.resolved else 'needs a person'}")
        return "\n".join(lines)


def _tail(path: str, n: int = 60) -> str:
    p = Path(path)
    if not p.exists():
        return ""
    return "\n".join(p.read_text(errors="replace").splitlines()[-n:])


DIAGNOSES = [
    (re.compile(r"SecretNotBound: Secret (\w+)"), "secret",
     "the app needs the secret {0}, but it isn't bound to this app"),
    (re.compile(r"(ModuleNotFoundError|ImportError): (.+)"), "dependency",
     "a library the app needs is missing ({1})"),
    (re.compile(r"Address already in use"), "port", "another program took the app's network port"),
    (re.compile(r"(sqlite3\.OperationalError|OperationalError): (.+)"), "database",
     "the app's database failed ({1})"),
    (re.compile(r"(\w+Error): (.+)\s*$", re.M), "crash", "the app crashed with {0}: {1}"),
]


def diagnose(log_tail: str, process_alive: bool) -> tuple[str, str]:
    """Return (kind, plain-English cause)."""
    for pattern, kind, template in DIAGNOSES:
        matches = list(pattern.finditer(log_tail))
        if matches:
            return kind, template.format(*[g.strip() for g in matches[-1].groups()])
    if not process_alive:
        return "killed", "the app's process stopped without an error (it was killed or ran out of memory)"
    return "hang", "the app is running but not answering"


class OpsAgent:
    def __init__(self, store: Store | None = None, vault: Vault | None = None):
        self.store = store or Store()
        self.vault = vault or Vault()
        self.cloud = Cloud(self.store, self.vault)

    def check(self, app: str) -> Incident | None:
        prod = self.cloud.prod(app)
        if not prod:
            return None
        try:
            ok = httpx.get(f"http://127.0.0.1:{prod['port']}/healthz", timeout=2).status_code == 200
        except httpx.HTTPError:
            ok = False
        if ok:
            return None
        return self.handle(app, prod)

    def handle(self, app: str, prod: dict) -> Incident:
        inc = Incident(app, f"health check failing on version {prod['version']}")
        inc.log("Alarm: health check failed.")
        alive = is_alive(prod["pid"])
        tail = _tail(prod["log"])
        inc.log("Read the last 60 log lines" + ("" if alive else "; the process is not running."))
        kind, cause = diagnose(tail, alive)
        inc.cause = cause
        inc.log(f"Root cause: {cause}.")

        if kind == "secret":
            name = re.search(r"Secret (\w+)", tail).group(1)
            if self.vault.get(app, name) is None:
                self.store.request("secret", app, f"Bind secret {name} to {app}",
                                   {"secret": name}, requested_by="ops-agent")
                inc.log(f"Asked IT to bind {name}; trying the previous version meanwhile.")
                ok, why = self.cloud.rollback(app, actor="ops-agent")
                inc.fix = why
            else:
                inc.log(f"{name} is in the vault; restarting with it bound.")
                ok, why = self.cloud.restart(prod)
                inc.fix = f"restarted version {prod['version']} with {name} bound"
        elif kind in ("killed", "hang", "port"):
            ok, why = self.cloud.restart(prod)
            inc.fix = f"restarted version {prod['version']}"
            inc.log(f"Restarted version {prod['version']}.")
            if not ok:
                ok, why = self.cloud.rollback(app, actor="ops-agent")
                inc.fix = why
        else:  # crash, dependency, database: the release itself is bad
            ok, why = self.cloud.rollback(app, actor="ops-agent")
            inc.fix = why
            inc.log(f"Rolled back: {why}.")

        if ok:
            inc.resolved = True
            inc.log("Verified: health check passes again.")
        else:
            inc.log(f"Couldn't fix it automatically ({why}). Paging the app owner.")
            self.store.request("incident", app, f"{app} is down: {cause}", {"tried": inc.fix},
                               requested_by="ops-agent")
        self.store.x(
            "INSERT INTO incidents(app, opened, resolved, alarm, cause, fix, status, timeline) "
            "VALUES(?,?,?,?,?,?,?,?)", app, time.time(), time.time() if ok else None, inc.alarm,
            inc.cause, inc.fix, "resolved" if ok else "open", json.dumps(inc.timeline))
        self.store.audit("ops-agent", "incident", app, "resolved" if ok else "escalated",
                         {"cause": cause, "fix": inc.fix})
        return inc

    def watch(self, apps: list[str], interval: float = 5.0, rounds: int | None = None):
        n = 0
        while rounds is None or n < rounds:
            for app in apps:
                inc = self.check(app)
                if inc:
                    print(inc.text(), flush=True)
            n += 1
            time.sleep(interval)
