"""The AI gateway: one place where every model call from every app goes.

IT sets provider keys once (in the vault, under the "__gateway__" scope) and a
budget per app. Apps never hold model keys. Requests for unapproved models are
routed to an approved one, and every call is metered and logged.

Provider: if IT has stored an ANTHROPIC_API_KEY and the `anthropic` package is
installed, calls go to Claude. Otherwise a deterministic local model answers,
so the whole platform runs offline (it says so in every reply).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from . import config
from .store import Store
from .vault import Vault


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Completion:
    text: str
    model: str
    requested_model: str
    tokens_in: int
    tokens_out: int
    cost: float
    routed: bool


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def month_spend(store: Store, app: str) -> float:
    start = time.time() - 30 * 86400
    rows = store.q("SELECT COALESCE(SUM(cost),0) AS s FROM spend WHERE app=? AND ts>=?", app, start)
    return float(rows[0]["s"])


class ModelGateway:
    def __init__(self, store: Store | None = None, vault: Vault | None = None):
        self.store = store or Store()
        self.vault = vault or Vault()
        self.policy = config.POLICY

    def _route(self, requested: str) -> tuple[str, bool]:
        if requested in self.policy.approved_models:
            return requested, False
        return self.policy.default_model, True

    def _call_provider(self, model: str, messages: list[dict], max_tokens: int) -> str:
        key = self.vault.get("__gateway__", "ANTHROPIC_API_KEY")
        if key:
            try:
                import anthropic  # optional dependency
                client = anthropic.Anthropic(api_key=key)
                system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
                convo = [m for m in messages if m.get("role") != "system"]
                resp = client.messages.create(model=model, max_tokens=max_tokens,
                                              system=system or None, messages=convo)
                return "".join(getattr(b, "text", "") for b in resp.content)
            except ImportError:
                pass
        last = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        return f"[local model, offline] Summary of request: {str(last)[:160]}"

    def complete(self, app: str, requested_model: str, messages: list[dict],
                 max_tokens: int = 512) -> Completion:
        model, routed = self._route(requested_model)
        prompt_text = " ".join(str(m.get("content", "")) for m in messages)
        tin = _estimate_tokens(prompt_text)
        price_in, price_out = self.policy.approved_models[model]
        worst_case = (tin * price_in + max_tokens * price_out) / 1_000_000
        budget = self.store.q("SELECT monthly_usd FROM budgets WHERE app=?", app)
        limit = budget[0]["monthly_usd"] if budget else self.policy.default_app_budget_usd
        if month_spend(self.store, app) + worst_case > limit:
            self.store.audit(app, "model.call", model, "blocked", "monthly budget reached")
            raise BudgetExceeded(
                f"{app} has used its ${limit:.2f} monthly AI budget. Ask IT to raise it.")
        text = self._call_provider(model, messages, max_tokens)
        tout = _estimate_tokens(text)
        cost = (tin * price_in + tout * price_out) / 1_000_000
        self.store.x(
            "INSERT INTO spend(ts, app, model, requested_model, tokens_in, tokens_out, cost) "
            "VALUES(?,?,?,?,?,?,?)", time.time(), app, model, requested_model, tin, tout, cost)
        self.store.audit(app, "model.call", model, "allowed",
                         {"requested": requested_model, "routed": routed, "cost_usd": round(cost, 6)})
        return Completion(text, model, requested_model, tin, tout, cost, routed)
