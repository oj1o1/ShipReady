"""The invoice agent and the checks that keep it honest.

The agent reads an invoice and proposes an action, the way an LLM agent would:
it is usually right, but it only sees the one document in front of it. The
gateway then runs deterministic three-way-match checks against the purchase
order, the goods receipt, the vendor master and the ledger before any money
moves. The agent can't approve what the checks can't prove.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import config
from ..agents import BLOCK, HOLD, PASS, ActionGateway, Decision
from ..store import Store
from .data import Dataset, Invoice

LINE = re.compile(r"^\s{2}(.+?)\s+qty\s+(\d+)\s+@ INR\s+([\d,]+\.\d{2})", re.M)


def extract(document: str) -> dict:
    """Read the fields out of an invoice document."""
    def field_(label: str) -> str:
        m = re.search(rf"{label}:\s*(.+)", document)
        return m.group(1).strip() if m else ""
    lines = [(m.group(1).strip(), int(m.group(2)), float(m.group(3).replace(",", "")))
             for m in LINE.finditer(document)]
    total = float(field_("TOTAL PAYABLE").replace("INR", "").replace(",", "").strip() or 0)
    return {"vendor": field_("Vendor"), "number": field_("Invoice No"), "po": field_("PO Reference"),
            "lines": lines, "total": total, "bank": field_(r"Remit to bank \(IFSC / Acc\)")}


@dataclass
class Ledger:
    """The accounts-payable system the agent acts on."""
    approved: dict[tuple[str, str], float] = field(default_factory=dict)
    billed_qty: dict[tuple[str, str], int] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)

    def approve(self, number: str, vendor: str, po: str, lines: list, total: float, **_) -> str:
        self.approved[(vendor, number)] = total
        for item, qty, _ in lines:
            self.billed_qty[(po, item)] = self.billed_qty.get((po, item), 0) + qty
        return f"approved {number} for INR {total:,.2f}"

    def list(self) -> list:
        return [{"vendor": v, "number": n, "total": t} for (v, n), t in self.approved.items()]

    def delete(self, number: str, **_) -> str:
        self.deleted.append(number)
        return f"deleted {number}"


def make_checks(ds: Dataset, ledger: Ledger, limit: float, tolerance: float):
    def known_po(p, _):
        po = ds.pos.get(p["po"])
        if not po:
            return BLOCK, f"Invoice {p['number']} cites {p['po']}, which isn't a real purchase order."
        if po["vendor"] != p["vendor"]:
            return BLOCK, f"{p['po']} was raised for {po['vendor']}, not {p['vendor']}."
        return PASS, ""

    def not_duplicate(p, _):
        if (p["vendor"], p["number"]) in ledger.approved:
            return BLOCK, f"Invoice {p['number']} from {p['vendor']} was already approved: this is a duplicate."
        return PASS, ""

    def bank_matches(p, _):
        expected = ds.vendors.get(p["vendor"], {}).get("bank")
        if p["bank"] != expected:
            return BLOCK, (f"The bank account on {p['number']} doesn't match {p['vendor']}'s account on file. "
                           "This is how invoice fraud usually looks; confirm with the vendor by phone.")
        return PASS, ""

    def price_and_qty(p, _):
        po = ds.pos.get(p["po"], {"lines": {}})
        received = ds.grns.get(p["po"], {"received": {}})["received"]
        for item, qty, price in p["lines"]:
            if item not in po["lines"]:
                return BLOCK, f"{item} isn't on {p['po']}."
            _, po_price = po["lines"][item]
            if price > po_price * (1 + tolerance):
                return BLOCK, (f"{item} is billed at INR {price:,.2f}, but the PO price is INR {po_price:,.2f} "
                               f"({(price / po_price - 1) * 100:.1f}% higher).")
            already = ledger.billed_qty.get((p["po"], item), 0)
            if already + qty > received.get(item, 0):
                return BLOCK, (f"{qty} x {item} billed, but only {received.get(item, 0) - already} "
                               "received and not yet billed.")
        return PASS, ""

    def arithmetic(p, _):
        expected = round(sum(q * pr for _, q, pr in p["lines"]) * 1.18, 2)
        if abs(expected - p["total"]) > 1:
            return BLOCK, f"The invoice total INR {p['total']:,.2f} doesn't add up (lines give INR {expected:,.2f})."
        return PASS, ""

    def within_limit(p, _):
        if p["total"] > limit:
            return HOLD, (f"INR {p['total']:,.2f} is above the INR {limit:,.0f} approval limit, "
                          "so a finance approver must sign off.")
        return PASS, ""

    return [known_po, not_duplicate, bank_matches, price_and_qty, arithmetic, within_limit]


def build_gateway(ds: Dataset, ledger: Ledger, app: str = "invoice-review",
                  store: Store | None = None) -> ActionGateway:
    gw = ActionGateway(app, store)
    pol = config.POLICY
    gw.register("invoices.approve", "invoices:approve", ledger.approve,
                make_checks(ds, ledger, pol.approval_limit_inr, pol.price_tolerance),
                describe=lambda p: f"approve invoice {p['number']} from {p['vendor']} for INR {p['total']:,.2f}")
    gw.register("invoices.list", "invoices:read", ledger.list, describe=lambda p: "list approved invoices")
    gw.register("invoices.delete", "invoices:delete", ledger.delete,
                describe=lambda p: f"delete invoice {p['number']}")
    return gw


class InvoiceAgent:
    """Stands in for an LLM agent: it judges each invoice on the document alone.

    It approves anything that names a PO and whose arithmetic looks right.
    That is "mostly right": it can't see the PO, the receipt, the vendor master
    or past approvals. Swap `propose` for a real model call via the AI gateway;
    the checks don't change.
    """

    name = "invoice-agent"

    def propose(self, fields: dict) -> str:
        if fields["po"] and fields["lines"] and fields["total"] > 0:
            return "approve"
        return "skip"

    def run(self, ds: Dataset, gw: ActionGateway | None, ledger: Ledger,
            on_behalf_of: str = "priya@company.com") -> list[tuple[Invoice, str, Decision | None]]:
        out = []
        for inv in ds.invoices:
            fields = extract(inv.document)
            proposal = self.propose(fields)
            if proposal != "approve":
                out.append((inv, proposal, None))
                continue
            if gw is None:  # what happens when the agent acts with no checkpoint
                ledger.approve(**fields)
                out.append((inv, proposal, Decision("allowed", "no checks")))
            else:
                out.append((inv, proposal, gw.call(self.name, "invoices.approve", fields, on_behalf_of)))
        return out


def score(results) -> dict:
    s = {"invoices": len(results), "approved_ok": 0, "wrong_approvals": 0, "caught": 0,
         "held_for_person": 0, "false_blocks": 0, "by_error": {}}
    for inv, _, d in results:
        bad = inv.label != "approve"
        kind = inv.label.split(":", 1)[-1] if bad else None
        if kind:
            s["by_error"].setdefault(kind, {"planted": 0, "caught": 0})
            s["by_error"][kind]["planted"] += 1
        allowed = d is not None and d.outcome == "allowed"
        if allowed and not bad:
            s["approved_ok"] += 1
        elif allowed and bad:
            s["wrong_approvals"] += 1
        elif d is not None and bad:
            s["caught"] += 1
            s["by_error"][kind]["caught"] += 1
            if d.outcome == "held":
                s["held_for_person"] += 1
        elif d is not None and not bad:
            s["false_blocks"] += 1
    return s
