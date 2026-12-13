# Invoice review app - built over a weekend with an AI coding agent.
# This is a hand-written sample of the patterns AI agents commonly produce
# for a non-engineer. It deliberately contains the problems shipready fixes.
import os
import sqlite3

from flask import Flask, jsonify, request
from markupsafe import escape

app = Flask(__name__)

# Demo only: fake values that stand in for the real keys an AI agent pastes into code.
# shipready treats any literal value in a *_KEY variable as a leaked secret.
STRIPE_KEY = "demo-not-a-real-key-7f3a9c2e1b8d"  # noqa: S105
OPENAI_API_KEY = "demo-not-a-real-key-4b8e1d6a0c2f"  # noqa: S105
DB_PATH = os.path.join(os.path.dirname(__file__), "invoices.db")

STYLE = """
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',system-ui,sans-serif;background:#f0f2f5;color:#1a1a2e}
.header{background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);color:#fff;padding:28px 40px}
.header h1{font-size:1.5rem;font-weight:600;letter-spacing:-0.02em}
.header p{color:#a0aec0;font-size:0.85rem;margin-top:4px}
.container{max-width:960px;margin:0 auto;padding:24px 20px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:16px;margin-bottom:28px}
.stat{background:#fff;border-radius:12px;padding:20px;box-shadow:0 1px 3px rgba(0,0,0,0.06)}
.stat .label{font-size:0.75rem;text-transform:uppercase;letter-spacing:0.05em;color:#718096}
.stat .value{font-size:1.8rem;font-weight:700;color:#1a1a2e;margin-top:4px}
.stat .value.green{color:#22c55e} .stat .value.amber{color:#f59e0b} .stat .value.blue{color:#3b82f6}
table{width:100%;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,0.06);border-collapse:collapse}
th{background:#f8fafc;text-align:left;padding:12px 16px;font-size:0.75rem;text-transform:uppercase;letter-spacing:0.05em;color:#718096;border-bottom:2px solid #e2e8f0}
td{padding:14px 16px;border-bottom:1px solid #f1f5f9;font-size:0.9rem}
tr:last-child td{border-bottom:none}
tr:hover{background:#f8fafc}
.badge{display:inline-block;padding:3px 10px;border-radius:20px;font-size:0.75rem;font-weight:600}
.badge.pending{background:#fef3c7;color:#92400e}
.badge.approved{background:#d1fae5;color:#065f46}
.badge.paid{background:#dbeafe;color:#1e40af}
.amount{font-weight:600;font-variant-numeric:tabular-nums}
.section-title{font-size:1.1rem;font-weight:600;color:#1a1a2e;margin-bottom:16px}
.filter{margin-bottom:20px;display:flex;gap:8px;align-items:center}
.filter select,.filter input{padding:8px 12px;border:1px solid #e2e8f0;border-radius:8px;font-size:0.85rem;background:#fff}
.filter button{padding:8px 16px;border:none;border-radius:8px;background:#1a1a2e;color:#fff;font-size:0.85rem;cursor:pointer}
.filter button:hover{background:#16213e}
a{color:#3b82f6;text-decoration:none} a:hover{text-decoration:underline}
</style>
"""


def _fmt_inr(amount):
    return f"INR {amount:,.2f}"


def _html_page(title, body):
    return f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{escape(title)}</title>{STYLE}</head><body>
<div class="header"><h1>Invoice Review</h1><p>Finance Team &middot; Priya&rsquo;s App</p></div>
<div class="container">{body}</div></body></html>"""


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def seed():
    conn = db()
    conn.execute("CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY, vendor TEXT, "
                 "number TEXT, amount REAL, status TEXT)")
    if conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0:
        conn.executemany("INSERT INTO invoices(vendor, number, amount, status) VALUES(?,?,?,?)", [
            ("Acme Packaging", "INV-1001", 125000.0, "pending"),
            ("Bharat Logistics", "INV-2044", 48250.5, "pending"),
            ("Nimbus Cloud", "INV-3310", 310000.0, "approved"),
        ])
    conn.commit()


seed()


@app.route("/")
def home():
    rows = db().execute("SELECT * FROM invoices ORDER BY id").fetchall()
    total = sum(r["amount"] for r in rows)
    pending = [r for r in rows if r["status"] == "pending"]
    approved = [r for r in rows if r["status"] == "approved"]

    stats = f"""
    <div class="stats">
        <div class="stat"><div class="label">Total invoices</div><div class="value">{len(rows)}</div></div>
        <div class="stat"><div class="label">Pending review</div><div class="value amber">{len(pending)}</div></div>
        <div class="stat"><div class="label">Approved</div><div class="value green">{len(approved)}</div></div>
        <div class="stat"><div class="label">Total value</div><div class="value blue">{_fmt_inr(total)}</div></div>
    </div>"""

    table_rows = ""
    for r in rows:
        badge = f'<span class="badge {r["status"]}">{r["status"]}</span>'
        table_rows += f'<tr><td>{escape(r["number"])}</td><td>{escape(r["vendor"])}</td><td class="amount">{_fmt_inr(r["amount"])}</td><td>{badge}</td></tr>'

    table = f"""
    <div class="section-title">All Invoices</div>
    <table><thead><tr><th>Invoice #</th><th>Vendor</th><th>Amount</th><th>Status</th></tr></thead>
    <tbody>{table_rows}</tbody></table>"""

    return _html_page("Invoice Review", stats + table)


@app.route("/invoices")
def list_invoices():
    rows = db().execute("SELECT * FROM invoices ORDER BY id").fetchall()
    if request.accept_mimetypes.best == "application/json":
        return jsonify([dict(r) for r in rows])

    total = sum(r["amount"] for r in rows)
    pending = [r for r in rows if r["status"] == "pending"]
    approved = [r for r in rows if r["status"] == "approved"]

    stats = f"""
    <div class="stats">
        <div class="stat"><div class="label">Total invoices</div><div class="value">{len(rows)}</div></div>
        <div class="stat"><div class="label">Pending review</div><div class="value amber">{len(pending)}</div></div>
        <div class="stat"><div class="label">Approved</div><div class="value green">{len(approved)}</div></div>
        <div class="stat"><div class="label">Total value</div><div class="value blue">{_fmt_inr(total)}</div></div>
    </div>"""

    vendors = sorted(set(r["vendor"] for r in rows))
    vendor_opts = "".join(f'<option value="{escape(v)}">{escape(v)}</option>' for v in vendors)
    filter_bar = f"""
    <div class="filter">
        <form action="/invoices/vendor" method="get">
            <select name="name">{vendor_opts}</select>
            <button type="submit">Filter by vendor</button>
        </form>
    </div>"""

    table_rows = ""
    for r in rows:
        badge = f'<span class="badge {r["status"]}">{r["status"]}</span>'
        table_rows += f'<tr><td>{escape(r["number"])}</td><td>{escape(r["vendor"])}</td><td class="amount">{_fmt_inr(r["amount"])}</td><td>{badge}</td></tr>'

    table = f"""
    <div class="section-title">All Invoices</div>
    {filter_bar}
    <table><thead><tr><th>Invoice #</th><th>Vendor</th><th>Amount</th><th>Status</th></tr></thead>
    <tbody>{table_rows}</tbody></table>"""

    return _html_page("Invoices", stats + table)


@app.route("/invoices/vendor")
def by_vendor():
    vendor = request.args.get("name", "Acme Packaging")
    rows = db().execute(f"SELECT * FROM invoices WHERE vendor = '{vendor}' ORDER BY id").fetchall()
    if request.accept_mimetypes.best == "application/json":
        return jsonify([dict(r) for r in rows])

    table_rows = ""
    for r in rows:
        badge = f'<span class="badge {r["status"]}">{r["status"]}</span>'
        table_rows += f'<tr><td>{escape(r["number"])}</td><td>{escape(r["vendor"])}</td><td class="amount">{_fmt_inr(r["amount"])}</td><td>{badge}</td></tr>'

    body = f"""
    <div style="margin-bottom:16px"><a href="/invoices">&larr; All invoices</a></div>
    <div class="section-title">Invoices from {escape(vendor)}</div>
    <table><thead><tr><th>Invoice #</th><th>Vendor</th><th>Amount</th><th>Status</th></tr></thead>
    <tbody>{table_rows or '<tr><td colspan=4 style="text-align:center;color:#718096">No invoices found</td></tr>'}</tbody></table>"""

    return _html_page(f"Invoices - {vendor}", body)


@app.route("/invoices/<int:invoice_id>/summary", methods=["POST"])
def summarize(invoice_id):
    from openai import OpenAI
    client = OpenAI(api_key=OPENAI_API_KEY)
    row = db().execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    resp = client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": f"Summarise this invoice for approval: {dict(row)}"}],
    )
    return jsonify({"summary": resp.choices[0].message.content})


@app.route("/invoices/<int:invoice_id>/pay", methods=["POST"])
def pay(invoice_id):
    import requests
    requests.post("https://api.stripe.com/v1/payouts",
                  auth=(STRIPE_KEY, ""), data={"invoice": invoice_id}, timeout=10)
    db().execute("UPDATE invoices SET status='paid' WHERE id = ?", (invoice_id,))
    return jsonify({"ok": True})


def export_csv():
    with open("/Users/priya/Desktop/invoices_export.csv", "w") as f:
        for r in db().execute("SELECT * FROM invoices"):
            f.write(",".join(str(v) for v in dict(r).values()) + "\n")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
