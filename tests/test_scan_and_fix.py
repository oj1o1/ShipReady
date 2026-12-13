from pathlib import Path

from shipready.fix import fix_model_gateway, fix_secrets, fix_sign_in, fix_sql
from shipready.scan import scan_app


def rules(path):
    return {f.rule for f in scan_app(path)}


def test_scanner_finds_the_planted_problems(sample):
    found = rules(sample("invoice_review"))
    assert {"SR001", "SR002", "SR003", "SR004", "SR005", "SR006", "SR007", "SR008"} <= found


def test_sql_fstring_is_parameterised():
    src = 'def f(db, v):\n    return db.execute(f"SELECT * FROM t WHERE vendor = \'{v}\'")\n'
    out = fix_sql(src)
    assert "SELECT * FROM t WHERE vendor = ?" in out and "(v,)" in out


def test_sql_concatenation_via_variable_is_parameterised():
    src = ('def f(db, s):\n    q = "SELECT * FROM t WHERE status = \'" + s + "\' ORDER BY id"\n'
           '    return db.execute(q)\n')
    out = fix_sql(src)
    assert "status = ? ORDER BY id" in out and "execute(q, (s,))" in out


def test_secrets_move_to_vault_and_unused_model_keys_are_dropped():
    stored = {}
    stripe_key = chr(115) + chr(107) + "_live_" + "0000000000"
    openai_key = chr(115) + chr(107) + "-proj-" + "0" * 20
    src = (f'STRIPE_KEY = "{stripe_key}"\n'
           f'OPENAI_API_KEY = "{openai_key}"\n'
           'def pay():\n    return STRIPE_KEY\n')
    out = fix_secrets(src, store_secret=stored.__setitem__)
    assert 'vault.get("STRIPE_KEY")' in out
    assert stripe_key not in out and openai_key not in out
    assert "OPENAI_API_KEY" not in out          # unused once the gateway holds model keys
    assert stored == {"STRIPE_KEY": stripe_key}


def test_model_client_routes_through_gateway():
    src = 'def f():\n    import anthropic\n    c = anthropic.Anthropic(api_key="x")\n    return c\n'
    out = fix_model_gateway(src)
    assert "gateway.client()" in out and "import anthropic" not in out
    assert "from shipready.runtime import gateway" in out


def test_sign_in_added_right_after_app_is_created():
    src = "from flask import Flask\napp = Flask(__name__)\n\n@app.route('/')\ndef h():\n    return 'x'\n"
    out = fix_sign_in(src, meta={"app_var": "app"})
    lines = out.splitlines()
    assert lines[lines.index("app = Flask(__name__)") + 1] == "protect(app)"


def test_clean_app_has_no_findings(tmp_path):
    (tmp_path / "app.py").write_text(
        "from flask import Flask\nfrom shipready.runtime import protect, add_healthz, vault\n"
        "app = Flask(__name__)\nprotect(app)\nadd_healthz(app)\nKEY = vault.get('K')\n")
    assert scan_app(tmp_path) == []


def test_sql_fix_leaves_html_alone():
    """A <select> tag in an HTML f-string is not SQL and must not be rewritten."""
    from shipready.fix import fix_sql
    src = (
        'def page(opts, vendor, db):\n'
        '    html = f"<select name=\'v\'>{opts}</select>"\n'
        '    rows = db.execute(f"SELECT * FROM t WHERE v = \'{vendor}\'").fetchall()\n'
        '    return html, rows\n'
    )
    out = fix_sql(src)
    assert "<select name='v'>{opts}</select>" in out
    assert "'SELECT * FROM t WHERE v = ?', (vendor,)" in out
