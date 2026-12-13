from shipready.pipeline import make_ready
from shipready.scan import scan_app
from shipready.store import Store
from shipready.vault import Vault


def test_make_ready_fixes_and_preserves_behaviour(sample):
    app = sample("vendor_tracker")
    report = make_ready(app, "vendor-tracker", "rahul@company.com", share_with=["sales"])
    assert report.ok
    assert "strangers without sign-in are turned away" in report.verified
    left = [f for f in scan_app(app) if f.severity in ("critical", "high")]
    assert left == []
    assert Vault().get("vendor-tracker", "SENDGRID_API_KEY").startswith("SG.")
    assert "SG.FAKE" not in (app / "main.py").read_text()
    assert Store().app("vendor-tracker")["groups"] == ["sales"]


def test_fix_that_would_change_behaviour_is_undone(tmp_path):
    app = tmp_path / "search_app"
    app.mkdir()
    # Parameterising a LIKE pattern naively would break this page, so the fix must be rolled back.
    (app / "app.py").write_text(
        "import sqlite3\nfrom flask import Flask, jsonify, request\napp = Flask(__name__)\n"
        "def db():\n    c = sqlite3.connect(':memory:')\n"
        "    c.execute('CREATE TABLE t (name TEXT)')\n    c.execute(\"INSERT INTO t VALUES ('acme')\")\n"
        "    return c\n\n@app.route('/find')\ndef find():\n    q = request.args.get('q', 'ac')\n"
        "    rows = db().execute(\"SELECT name FROM t WHERE name LIKE '%\" + q + \"%'\").fetchall()\n"
        "    return jsonify(rows)\n")
    report = make_ready(app, "search", "priya@company.com", share_with=["finance"])
    assert report.ok
    sql_items = [n for n in report.needs_person if n["rule"] == "SR004"]
    assert sql_items and "would have changed the app" in sql_items[0]["say"]
    assert "LIKE '%\" + q" in (app / "app.py").read_text()  # original query kept
    assert Store().q("SELECT COUNT(*) n FROM requests WHERE status='waiting'")[0]["n"] >= 1
