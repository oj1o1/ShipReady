import os
import signal
import time

import httpx

from shipready.cloud.deploy import Cloud
from shipready.cloud.idp import issue_token
from shipready.cloud.ops import OpsAgent, diagnose
from shipready.pipeline import make_ready


def test_runtime_sign_in_and_groups(sample):
    app = sample("invoice_review")
    make_ready(app, "invoice-review", "priya@company.com", share_with=["finance"])
    cloud = Cloud()
    try:
        res = cloud.deploy("invoice-review")
        assert res.ok, res.message
        url = f"http://127.0.0.1:{res.port}/invoices"
        ok = lambda who: httpx.get(url, headers={"Authorization": f"Bearer {issue_token(who)}"}).status_code
        assert ok("priya@company.com") == 200
        assert ok("rahul@company.com") == 403
        assert httpx.get(url).status_code == 401
    finally:
        cloud.stop_all()


def test_bad_release_is_rolled_back_and_ops_agent_restarts(sample):
    app = sample("invoice_review")
    make_ready(app, "invoice-review", "priya@company.com", share_with=["finance"])
    cloud = Cloud()
    try:
        assert cloud.deploy("invoice-review").ok
        src = (app / "app.py").read_text()
        (app / "app.py").write_text(src.replace("seed()\n", "seed()\nimport not_installed_lib\n", 1))
        bad = cloud.deploy("invoice-review")
        assert not bad.ok and "Version 1 is still serving" in bad.message
        assert cloud.prod("invoice-review")["version"] == 1

        prod = cloud.prod("invoice-review")
        if hasattr(os, "killpg"):
            os.killpg(os.getpgid(prod["pid"]), signal.SIGKILL)
        else:
            os.kill(prod["pid"], signal.SIGTERM)
        time.sleep(0.5)
        inc = OpsAgent().check("invoice-review")
        assert inc and inc.resolved
    finally:
        cloud.stop_all()


def test_harden_gate_blocks_unsafe_code(sample):
    app = sample("vendor_tracker")
    from shipready.store import Store
    Store().upsert_app("raw-app", "rahul@company.com", str(app), "fastapi")
    res = Cloud().deploy("raw-app")
    assert not res.ok and "isn't safe yet" in res.message


def test_diagnosis_reads_the_log():
    kind, cause = diagnose("Traceback...\nshipready.runtime.vault.SecretNotBound: Secret STRIPE_KEY isn't bound", True)
    assert kind == "secret" and "STRIPE_KEY" in cause
    assert diagnose("", False)[0] == "killed"


def test_edge_checks_identity_and_sharing(sample):
    from fastapi.testclient import TestClient
    import importlib
    import shipready.cloud.edge as edge
    importlib.reload(edge)  # bind the edge to this test's state folder
    app = sample("invoice_review")
    make_ready(app, "invoice-review", "priya@company.com", share_with=["finance"])
    cloud = Cloud()
    try:
        assert cloud.deploy("invoice-review").ok
        client = TestClient(edge.app)
        assert client.get("/apps/invoice-review/invoices", follow_redirects=False).status_code in (302, 307)
        client.post("/login", data={"email": "priya@company.com", "next": "/"})
        r = client.get("/apps/invoice-review/invoices")
        assert r.status_code == 200 and "Acme Packaging" in r.text
        other = TestClient(edge.app)
        other.post("/login", data={"email": "rahul@company.com", "next": "/"})
        assert other.get("/apps/invoice-review/invoices").status_code == 403
    finally:
        cloud.stop_all()
