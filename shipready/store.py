"""The control plane's state: apps, findings, releases, the review queue,
the audit log, model spend and incidents. One SQLite file, so IT can read
everything in one place and nothing leaves the company's machine."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS apps (
  name TEXT PRIMARY KEY, owner TEXT, path TEXT, framework TEXT,
  groups TEXT DEFAULT '[]', status TEXT DEFAULT 'new', created REAL);
CREATE TABLE IF NOT EXISTS findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, app TEXT, rule TEXT, severity TEXT,
  file TEXT, line INTEGER, message TEXT, status TEXT, detail TEXT, created REAL);
CREATE TABLE IF NOT EXISTS releases (
  id INTEGER PRIMARY KEY AUTOINCREMENT, app TEXT, version INTEGER, stage TEXT,
  status TEXT, port INTEGER, pid INTEGER, path TEXT, log TEXT, created REAL);
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, app TEXT, summary TEXT,
  detail TEXT, status TEXT DEFAULT 'waiting', requested_by TEXT,
  decided_by TEXT, created REAL, decided REAL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, action TEXT,
  target TEXT, decision TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS spend (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, model TEXT,
  requested_model TEXT, tokens_in INTEGER, tokens_out INTEGER, cost REAL);
CREATE TABLE IF NOT EXISTS budgets (app TEXT PRIMARY KEY, monthly_usd REAL);
CREATE TABLE IF NOT EXISTS agents (
  name TEXT PRIMARY KEY, owner TEXT, app TEXT, scopes TEXT, created REAL);
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT, app TEXT, opened REAL, resolved REAL,
  alarm TEXT, cause TEXT, fix TEXT, status TEXT, timeline TEXT);
"""


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or (config.home() / "state.db")
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def q(self, sql: str, *args: Any) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def x(self, sql: str, *args: Any) -> int:
        with self.conn() as c:
            cur = c.execute(sql, args)
            return cur.lastrowid or 0

    # ---- apps -------------------------------------------------------------
    def upsert_app(self, name: str, owner: str, path: str, framework: str) -> None:
        self.x(
            "INSERT INTO apps(name, owner, path, framework, created) VALUES(?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET owner=excluded.owner, path=excluded.path, "
            "framework=excluded.framework",
            name, owner, path, framework, time.time(),
        )
        if not self.q("SELECT 1 FROM budgets WHERE app=?", name):
            self.x("INSERT INTO budgets(app, monthly_usd) VALUES(?,?)",
                   name, config.POLICY.default_app_budget_usd)

    def app(self, name: str) -> dict | None:
        rows = self.q("SELECT * FROM apps WHERE name=?", name)
        if not rows:
            return None
        row = rows[0]
        row["groups"] = json.loads(row["groups"] or "[]")
        return row

    def set_app(self, name: str, **fields: Any) -> None:
        for key, value in fields.items():
            if key == "groups":
                value = json.dumps(list(value))
            self.x(f"UPDATE apps SET {key}=? WHERE name=?", value, name)

    # ---- findings ---------------------------------------------------------
    def clear_findings(self, app: str) -> None:
        self.x("DELETE FROM findings WHERE app=?", app)

    def add_finding(self, app: str, f: dict, status: str, detail: str = "") -> None:
        self.x(
            "INSERT INTO findings(app, rule, severity, file, line, message, status, detail, created) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            app, f["rule"], f["severity"], f["file"], f["line"], f["message"], status,
            detail, time.time(),
        )

    # ---- review queue -----------------------------------------------------
    def request(self, kind: str, app: str, summary: str, detail: dict | None = None,
                requested_by: str = "") -> int:
        rid = self.x(
            "INSERT INTO requests(kind, app, summary, detail, requested_by, created) "
            "VALUES(?,?,?,?,?,?)",
            kind, app, summary, json.dumps(detail or {}), requested_by, time.time(),
        )
        self.audit(requested_by or "shipready", f"request.{kind}", app, "waiting", summary)
        return rid

    def decide(self, rid: int, approve: bool, by: str) -> dict:
        status = "approved" if approve else "denied"
        self.x("UPDATE requests SET status=?, decided_by=?, decided=? WHERE id=?",
               status, by, time.time(), rid)
        row = self.q("SELECT * FROM requests WHERE id=?", rid)[0]
        self.audit(by, f"request.{row['kind']}", row["app"], status, row["summary"])
        return row

    # ---- audit ------------------------------------------------------------
    def audit(self, actor: str, action: str, target: str, decision: str,
              detail: str | dict = "") -> None:
        if isinstance(detail, dict):
            detail = json.dumps(detail)
        self.x("INSERT INTO audit(ts, actor, action, target, decision, detail) VALUES(?,?,?,?,?,?)",
               time.time(), actor, action, target, decision, detail)
