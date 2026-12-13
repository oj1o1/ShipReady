"""The agent gateway: every action an agent takes goes through one checkpoint.

    identity -> scope -> checks -> (person, if needed) -> action -> audit

* Identity: each agent is registered with a name, an owner and the app it works for.
* Scope: an agent can only call actions it was granted (e.g. invoices:approve, but never delete).
* Checks: deterministic functions that look at the proposed action and the real
  data before anything happens. A check can pass, block, or hold the action for a person.
* Audit: every call is written down: who asked, what the agent tried, what happened and why.

The rule from IntentLock: the agent (often an LLM) proposes; checks decide.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .store import Store

PASS, BLOCK, HOLD = "pass", "block", "hold"
Check = Callable[[dict, dict], tuple[str, str]]


@dataclass
class Action:
    name: str
    scope: str
    fn: Callable[..., Any]
    checks: list[Check] = field(default_factory=list)
    describe: Callable[[dict], str] = lambda p: json.dumps(p)


@dataclass
class Decision:
    outcome: str            # allowed | blocked | held | denied
    reason: str
    result: Any = None
    request_id: int | None = None

    @property
    def ok(self) -> bool:
        return self.outcome == "allowed"


class ActionGateway:
    def __init__(self, app: str, store: Store | None = None):
        self.app = app
        self.store = store or Store()
        self.actions: dict[str, Action] = {}

    # ---- setup -------------------------------------------------------------
    def register(self, name: str, scope: str, fn: Callable[..., Any],
                 checks: list[Check] | None = None,
                 describe: Callable[[dict], str] | None = None) -> None:
        self.actions[name] = Action(name, scope, fn, checks or [], describe or (lambda p: json.dumps(p)))

    def grant(self, agent: str, owner: str, scopes: list[str]) -> None:
        self.store.x(
            "INSERT INTO agents(name, owner, app, scopes, created) VALUES(?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET scopes=excluded.scopes, owner=excluded.owner",
            agent, owner, self.app, json.dumps(scopes), time.time())
        self.store.audit(owner, "agent.grant", agent, "allowed", {"scopes": scopes, "app": self.app})

    def scopes(self, agent: str) -> set[str]:
        rows = self.store.q("SELECT scopes FROM agents WHERE name=?", agent)
        return set(json.loads(rows[0]["scopes"])) if rows else set()

    # ---- the checkpoint -----------------------------------------------------
    def call(self, agent: str, action: str, params: dict, on_behalf_of: str = "",
             context: dict | None = None) -> Decision:
        context = context or {}
        act = self.actions.get(action)
        what = act.describe(params) if act else f"{action} {params}"
        if act is None:
            return self._log(agent, action, what, Decision("denied", f"There's no action called {action}."))
        if act.scope not in self.scopes(agent):
            return self._log(agent, action, what, Decision(
                "denied", f"{agent} isn't allowed to {what}: it was never given "
                          f"the '{act.scope}' permission."))
        holds = []
        for check in act.checks:
            status, reason = check(params, context)
            if status == BLOCK:
                return self._log(agent, action, what, Decision("blocked", reason))
            if status == HOLD:
                holds.append(reason)
        if holds:
            rid = self.store.request(
                "agent-action", self.app, f"{agent} wants to {what}",
                {"agent": agent, "action": action, "params": params, "why": holds,
                 "on_behalf_of": on_behalf_of}, requested_by=agent)
            return self._log(agent, action, what, Decision("held", "; ".join(holds), request_id=rid))
        result = act.fn(**params)
        return self._log(agent, action, what, Decision("allowed", "all checks passed", result))

    def execute_approved(self, request_id: int, approver: str) -> Decision:
        """Run an action a person approved from the review queue."""
        row = self.store.decide(request_id, True, approver)
        detail = json.loads(row["detail"])
        act = self.actions[detail["action"]]
        result = act.fn(**detail["params"])
        return self._log(approver, detail["action"], act.describe(detail["params"]),
                         Decision("allowed", f"approved by {approver}", result))

    def _log(self, actor: str, action: str, what: str, d: Decision) -> Decision:
        self.store.audit(actor, f"agent.{action}", self.app, d.outcome, {"what": what, "why": d.reason})
        return d
