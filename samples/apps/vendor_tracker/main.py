# Vendor tracker - built by an ops manager with an AI coding agent.
# Hand-written sample of common AI-generated patterns (contains real problems on purpose).
import sqlite3
from pathlib import Path

from fastapi import FastAPI

app = FastAPI(title="Vendor tracker")

SENDGRID_API_KEY = "SG.FAKE_TEST_0.FAKE_TEST_0"
DB = Path(__file__).with_name("vendors.db")


def conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def seed():
    c = conn()
    c.execute("CREATE TABLE IF NOT EXISTS vendors (id INTEGER PRIMARY KEY, name TEXT, "
              "owner TEXT, status TEXT)")
    if c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == 0:
        c.executemany("INSERT INTO vendors(name, owner, status) VALUES(?,?,?)", [
            ("Acme Packaging", "Priya", "active"),
            ("Bharat Logistics", "Rahul", "onboarding"),
            ("Nimbus Cloud", "Arjun", "active"),
        ])
    c.commit()


seed()


@app.get("/vendors")
def vendors():
    return [dict(r) for r in conn().execute("SELECT * FROM vendors ORDER BY id")]


@app.get("/vendors/search")
def search(status: str = "active"):
    q = "SELECT * FROM vendors WHERE status = '" + status + "' ORDER BY id"
    return [dict(r) for r in conn().execute(q)]


@app.post("/vendors/{vendor_id}/notify")
def notify(vendor_id: int):
    import anthropic
    client = anthropic.Anthropic(api_key="demo-not-a-real-key-9c1e5f3a7b0d")
    v = dict(conn().execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone())
    msg = client.messages.create(model="claude-3-opus-latest", max_tokens=200,
                                 messages=[{"role": "user", "content": f"Write a status email for {v}"}])
    return {"email": msg.content[0].text, "sent_with": SENDGRID_API_KEY[:3]}
