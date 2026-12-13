"""shipready command line.

    shipready ready ./my-app --app invoice-review --owner priya@company.com --share-with finance
    shipready scan ./my-app
    shipready deploy invoice-review
    shipready rollback invoice-review
    shipready status
    shipready ops invoice-review [--watch]
    shipready finance
    shipready edge | console | mcp
    shipready bench generate --agent claude --command 'claude -p {prompt}' --out appbench-runs
    shipready bench analyze appbench-runs
    shipready demo [--serve]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="shipready", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("ready", help="make an app safe to share")
    r.add_argument("path")
    r.add_argument("--app", required=True)
    r.add_argument("--owner", required=True)
    r.add_argument("--share-with", default="")

    s = sub.add_parser("scan", help="list problems without changing anything")
    s.add_argument("path")
    s.add_argument("--json", action="store_true")

    for name in ("deploy", "rollback"):
        x = sub.add_parser(name)
        x.add_argument("app")

    st = sub.add_parser("status")
    st.add_argument("app", nargs="?")

    o = sub.add_parser("ops", help="check an app and fix it if it's down")
    o.add_argument("app")
    o.add_argument("--watch", action="store_true")

    f = sub.add_parser("finance", help="run the invoice agent on synthetic data and score it")
    f.add_argument("--invoices", type=int, default=60)
    f.add_argument("--seed", type=int, default=7)

    for name, port in (("edge", 8080), ("console", 8090)):
        x = sub.add_parser(name)
        x.add_argument("--port", type=int, default=port)
    sub.add_parser("mcp", help="run the MCP server for builders' agents (stdio)")

    b = sub.add_parser("bench")
    bsub = b.add_subparsers(dest="bench_cmd", required=True)
    g = bsub.add_parser("generate")
    g.add_argument("--agent", required=True)
    g.add_argument("--command", required=True)
    g.add_argument("--out", default="appbench-runs")
    g.add_argument("--with-policy", action="store_true")
    g.add_argument("--limit", type=int)
    a = bsub.add_parser("analyze")
    a.add_argument("root")

    d = sub.add_parser("demo")
    d.add_argument("--dir", default="demo-run")
    d.add_argument("--serve", action="store_true")

    args = p.parse_args(argv)

    if args.cmd == "ready":
        from .pipeline import make_ready
        groups = [g.strip() for g in args.share_with.split(",") if g.strip()] or None
        rep = make_ready(Path(args.path), args.app, args.owner, groups)
        print(rep.builder_text())
        return 0 if rep.ok else 1
    if args.cmd == "scan":
        from . import explain
        from .scan import scan_app
        found = scan_app(Path(args.path))
        if args.json:
            print(json.dumps([x.to_dict() for x in found], indent=2))
        else:
            for x in found:
                print(explain.for_it(x))
            print(f"{len(found)} findings")
        return 0
    if args.cmd in ("deploy", "rollback"):
        from .cloud.deploy import Cloud
        c = Cloud()
        if args.cmd == "deploy":
            res = c.deploy(args.app)
            print(res.message)
            return 0 if res.ok else 1
        ok, msg = c.rollback(args.app)
        print(msg)
        return 0 if ok else 1
    if args.cmd == "status":
        from .mcp_server import app_status
        from .store import Store
        names = [args.app] if args.app else [a["name"] for a in Store().q("SELECT name FROM apps")]
        for n in names:
            print(app_status(n))
        return 0
    if args.cmd == "ops":
        from .cloud.ops import OpsAgent
        agent = OpsAgent()
        if args.watch:
            agent.watch([args.app])
        inc = agent.check(args.app)
        print(inc.text() if inc else f"{args.app} is healthy.")
        return 0
    if args.cmd == "finance":
        from .finance.agent import InvoiceAgent, Ledger, build_gateway, score
        from .finance.data import generate
        ds = generate(args.invoices, args.seed)
        led = Ledger()
        gw = build_gateway(ds, led)
        gw.grant("invoice-agent", "priya@company.com", ["invoices:read", "invoices:approve"])
        with_cp = score(InvoiceAgent().run(ds, gw, led))
        without = score(InvoiceAgent().run(generate(args.invoices, args.seed), None, Ledger()))
        print(json.dumps({"with_checkpoint": with_cp, "without_checkpoint": without}, indent=2))
        return 0
    if args.cmd in ("edge", "console"):
        import uvicorn
        target = "shipready.cloud.edge:app" if args.cmd == "edge" else "shipready.console.app:app"
        uvicorn.run(target, port=args.port)
        return 0
    if args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        mcp_main()
        return 0
    if args.cmd == "bench":
        from . import bench
        if args.bench_cmd == "generate":
            bench.generate(Path(args.out), args.agent, args.command, args.with_policy, args.limit)
        else:
            print(json.dumps(bench.analyze(Path(args.root)), indent=2))
            print(f"Wrote {Path(args.root) / 'summary.md'} and results.csv")
        return 0
    if args.cmd == "demo":
        from .demo import run
        run(Path(args.dir), serve=args.serve)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
