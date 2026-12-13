"""The 3-minute story, end to end, for real.

Priya in Finance built an invoice review app and an invoice agent with an AI
coding agent. This runs every step of taking them from her laptop to a
governed company cloud, and prints what each person would see.

    shipready demo            # run the story
    shipready demo --serve    # then keep the edge (8080) and IT console (8090) running
"""

from __future__ import annotations

import os
import shutil
import signal
import sys
import time
from pathlib import Path

import logging

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)

SAMPLES = Path(__file__).resolve().parents[1] / "samples" / "apps"


def step(n: int, title: str) -> None:
    print(f"\n\033[1m{n}. {title}\033[0m", flush=True)


def say(text: str, who: str = "") -> None:
    prefix = f"   {who}: " if who else "   "
    for i, line in enumerate(text.splitlines()):
        print((prefix if i == 0 else " " * len(prefix)) + line, flush=True)


def run(workdir: Path, serve: bool = False) -> dict:
    workdir = Path(workdir).resolve()
    if workdir.exists():
        shutil.rmtree(workdir)
    (workdir / "apps").mkdir(parents=True)
    os.environ["SHIPREADY_HOME"] = str(workdir / ".shipready")

    # Imported after SHIPREADY_HOME is set, so all state lands in the demo folder.
    from .cloud.deploy import Cloud
    from .cloud.idp import issue_token
    from .cloud.ops import OpsAgent
    from .finance.agent import InvoiceAgent, Ledger, build_gateway, score
    from .finance.data import generate
    from .mcp_server import request_data_access
    from .pipeline import make_ready
    from .scan import scan_app
    from .store import Store

    store = Store()
    app_dir = workdir / "apps" / "invoice_review"
    shutil.copytree(SAMPLES / "invoice_review", app_dir)
    results: dict = {}

    step(1, "Priya builds an invoice review app with her AI coding agent")
    found = scan_app(app_dir)
    say(f"It works on her laptop. Under the hood: {len(found)} problems, including "
        f"{sum(f.severity == 'critical' for f in found)} keys written into the code and no sign-in.")

    step(2, "She tells her agent: \"Make this ready to share with Finance\"")
    report = make_ready(app_dir, "invoice-review", "priya@company.com", share_with=["finance"])
    say(report.builder_text(), "shipready")
    say(f"({report.seconds}s, {len(report.fixed)} fixes kept, every one re-checked)")
    results["ready"] = {"fixed": len(report.fixed), "needs_person": len(report.needs_person),
                        "seconds": report.seconds, "ok": report.ok}
    ops_dir = workdir / "apps" / "vendor_tracker"
    shutil.copytree(SAMPLES / "vendor_tracker", ops_dir)
    ops_report = make_ready(ops_dir, "vendor-tracker", "rahul@company.com", share_with=["sales"])
    say(f"Meanwhile Rahul made his vendor tracker ready too: {len(ops_report.fixed)} fixes, "
        f"behaviour unchanged.", "shipready")

    step(3, "It ships to the company cloud")
    cloud = Cloud(store)
    v1 = cloud.deploy("invoice-review", actor="priya@company.com")
    say(v1.message, "deploy")
    cloud.deploy("vendor-tracker", actor="rahul@company.com")
    port = v1.port
    for who in ["priya@company.com", "rahul@company.com", None]:
        headers = {"Authorization": f"Bearer {issue_token(who)}"} if who else {}
        code = httpx.get(f"http://127.0.0.1:{port}/invoices", headers=headers).status_code
        label = {"priya@company.com": "Priya (Finance)", "rahul@company.com": "Rahul (Sales)", None: "A stranger"}[who]
        verdict = {200: "can open it", 403: "is turned away: not shared with Sales",
                   401: "is asked to sign in"}.get(code, str(code))
        say(f"{label} {verdict} ({code})")
    r = httpx.post(f"http://127.0.0.1:{port}/invoices/1/summary",
                   headers={"Authorization": f"Bearer {issue_token('priya@company.com')}"})
    spend = store.q("SELECT * FROM spend ORDER BY id DESC LIMIT 1")
    if spend:
        s = spend[0]
        say(f"AI summary asked for {s['requested_model']}; the gateway routed it to approved "
            f"{s['model']} and metered ${s['cost']:.6f} against the app's budget.")
    # A bad change: the next release crashes on start.
    src = (app_dir / "app.py").read_text()
    (app_dir / "app.py").write_text(src.replace("seed()\n", "seed()\nimport missing_billing_lib\n", 1))
    v2 = cloud.deploy("invoice-review", actor="priya@company.com")
    say(v2.message, "deploy")
    (app_dir / "app.py").write_text(src)
    results["deploy"] = {"v1": v1.ok, "v2_blocked": not v2.ok}

    step(4, "Her invoice agent goes to work")
    ds = generate(60)
    ledger = Ledger()
    gw = build_gateway(ds, ledger, store=store)
    gw.grant("invoice-agent", "priya@company.com", ["invoices:read", "invoices:approve"])
    out = InvoiceAgent().run(ds, gw, ledger)
    sc = score(out)
    unguarded = score(InvoiceAgent().run(generate(60), None, Ledger()))
    say(f"{sc['invoices']} invoices. Approved {sc['approved_ok']} correct ones. Stopped "
        f"{sc['caught'] - sc['held_for_person']} bad ones and sent {sc['held_for_person']} large ones to a person. "
        f"Wrong approvals: {sc['wrong_approvals']} (the same agent with no checkpoint: {unguarded['wrong_approvals']}).")
    shown = set()
    for inv, _, d in out:
        if d and d.outcome == "blocked" and inv.label not in shown and len(shown) < 3:
            shown.add(inv.label)
            say(d.reason, "blocked")
    denied = gw.call("invoice-agent", "invoices.delete", {"number": ds.invoices[0].number})
    say(denied.reason, "denied")
    results["agent"] = sc
    results["agent_without_checkpoint"] = unguarded

    step(5, "IT sees everything in one place")
    request_data_access("invoice-review", "Vendor master (SAP)", "vendors.bank:read",
                        "Show vendor bank details next to each invoice", "priya@company.com")
    waiting = store.q("SELECT COUNT(*) n FROM requests WHERE status='waiting'")[0]["n"]
    say(f"Review queue: {waiting} items (SAP access, large invoices, one file path to decide on).")
    html_path = workdir / "console.html"
    from .console.app import env as console_env, overview
    html_path.write_text(console_env.get_template("console.html").render(
        user={"name": "IT Admin", "email": "it-admin@company.com"}, **overview()))
    say(f"Console snapshot written to {html_path}")

    step(6, "2:14 a.m.: the app's process dies")
    prod = cloud.prod("invoice-review")
    if sys.platform == "win32":
        os.kill(prod["pid"], signal.SIGTERM)
    else:
        os.killpg(os.getpgid(prod["pid"]), signal.SIGKILL)
    time.sleep(0.5)
    inc = OpsAgent(store).check("invoice-review")
    say(inc.text() if inc else "No incident.", "ops-agent")
    results["incident"] = {"resolved": bool(inc and inc.resolved), "cause": inc.cause if inc else ""}
    html_path.write_text(console_env.get_template("console.html").render(
        user={"name": "IT Admin", "email": "it-admin@company.com"}, **overview()))

    if serve:
        import threading
        import uvicorn
        print("\nEdge:       http://127.0.0.1:8080  (sign in as Priya, then open invoice-review)")
        print("IT console: http://127.0.0.1:8090  (sign in as IT Admin)\nCtrl+C to stop.")
        threading.Thread(target=lambda: uvicorn.run("shipready.cloud.edge:app", port=8080,
                                                    log_level="warning"), daemon=True).start()
        try:
            uvicorn.run("shipready.console.app:app", port=8090, log_level="warning")
        finally:
            cloud.stop_all()
    else:
        cloud.stop_all()
    print()
    return results
