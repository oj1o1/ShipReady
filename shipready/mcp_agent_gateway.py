"""Expose an app's actions to agents over MCP, through the agent gateway.

Any agent (Claude, an internal bot, another app) can use the invoice app's
actions, but only with its own identity and only the permissions it was
granted. Every call is checked and written to the audit log.

    SHIPREADY_AGENT=invoice-agent python -m shipready.mcp_agent_gateway
"""

from __future__ import annotations

import os

try:
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as _Server

from .finance.agent import Ledger, build_gateway, extract
from .finance.data import generate

AGENT = os.environ.get("SHIPREADY_AGENT", "invoice-agent")
DATA = generate()
LEDGER = Ledger()
GATEWAY = build_gateway(DATA, LEDGER)
if not GATEWAY.scopes(AGENT):
    GATEWAY.grant(AGENT, "priya@company.com", ["invoices:read", "invoices:approve"])

server = _Server("invoice-review-actions",
                 instructions="Actions of the invoice review app. Every call is checked and audited.")


def _say(d) -> str:
    return {"allowed": "Done: ", "blocked": "Blocked: ", "held": "Waiting for a person: ",
            "denied": "Not allowed: "}[d.outcome] + (str(d.result) if d.ok else d.reason)


@server.tool()
def list_invoice_queue() -> list[dict]:
    """Invoices waiting for review, with their documents."""
    return [{"number": i.number, "vendor": i.vendor, "document": i.document} for i in DATA.invoices]


@server.tool()
def approve_invoice(number: str, vendor: str) -> str:
    """Approve an invoice for payment. Checked against the PO, goods receipt, vendor bank and limits."""
    inv = next((i for i in DATA.invoices if i.number == number and i.vendor == vendor), None)
    if not inv:
        return "No such invoice in the queue."
    return _say(GATEWAY.call(AGENT, "invoices.approve", extract(inv.document)))


@server.tool()
def delete_invoice(number: str) -> str:
    """Delete an invoice."""
    return _say(GATEWAY.call(AGENT, "invoices.delete", {"number": number}))


if __name__ == "__main__":
    server.run()
