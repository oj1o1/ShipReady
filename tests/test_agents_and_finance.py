import pytest

from shipready.agents import ActionGateway
from shipready.finance.agent import InvoiceAgent, Ledger, build_gateway, score
from shipready.finance.data import generate
from shipready.model_gateway import BudgetExceeded, ModelGateway
from shipready.store import Store


def test_checkpoint_stops_every_planted_error():
    ds = generate(80, seed=11)
    ledger = Ledger()
    gw = build_gateway(ds, ledger)
    gw.grant("invoice-agent", "priya@company.com", ["invoices:read", "invoices:approve"])
    s = score(InvoiceAgent().run(ds, gw, ledger))
    assert s["wrong_approvals"] == 0
    assert s["false_blocks"] == 0
    assert all(v["caught"] == v["planted"] for v in s["by_error"].values())


def test_same_agent_without_checkpoint_makes_wrong_approvals():
    s = score(InvoiceAgent().run(generate(80, seed=11), None, Ledger()))
    assert s["wrong_approvals"] > 0


def test_agent_cannot_use_an_action_it_was_not_granted():
    gw = build_gateway(generate(5), Ledger())
    gw.grant("invoice-agent", "priya@company.com", ["invoices:approve"])
    d = gw.call("invoice-agent", "invoices.delete", {"number": "X-1"})
    assert d.outcome == "denied"
    rows = Store().q("SELECT decision FROM audit WHERE action='agent.invoices.delete'")
    assert rows[-1]["decision"] == "denied"


def test_held_action_runs_only_after_a_person_approves():
    ran = []
    gw = ActionGateway("payouts")
    gw.register("pay", "payouts:create", lambda amount: ran.append(amount) or "paid",
                checks=[lambda p, c: ("hold", "large payout") if p["amount"] > 100 else ("pass", "")])
    gw.grant("bot", "it-admin@company.com", ["payouts:create"])
    d = gw.call("bot", "pay", {"amount": 500})
    assert d.outcome == "held" and ran == []
    d2 = gw.execute_approved(d.request_id, "arjun@company.com")
    assert d2.ok and ran == [500]


def test_model_gateway_routes_unapproved_models_and_enforces_budget():
    store = Store()
    store.x("INSERT INTO budgets(app, monthly_usd) VALUES('tiny', 0.0000001)")
    gw = ModelGateway(store)
    c = gw.complete("app-a", "gpt-4o", [{"role": "user", "content": "hi"}])
    assert c.routed and c.model == "claude-haiku-5-5"
    with pytest.raises(BudgetExceeded):
        gw.complete("tiny", "claude-haiku-5-5", [{"role": "user", "content": "hi"}])
