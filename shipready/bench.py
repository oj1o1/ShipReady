"""AppBench: what do AI coding agents get wrong when they build internal apps?

1. `generate`: give each coding agent the same prompts (a finance or ops
   person's words), each in its own empty folder, with no extra guidance.
2. `analyze`: scan every app, then publish the share of apps with each
   problem, per agent. Optionally run make-ready on each and record how many
   fixes kept the app's behaviour.

Run `generate` with --with-policy to load AGENTS.md into each folder first,
and compare the two runs to measure how much the policy pack prevents.
"""

from __future__ import annotations

import csv
import json
import shlex
import shutil
import subprocess
from collections import defaultdict
from importlib import resources
from pathlib import Path

from .scan import scan_app

RULE_NAMES = {
    "SR001": "Secret in code", "SR002": "No sign-in", "SR003": "Direct model call",
    "SR004": "Unsafe SQL", "SR005": "Debug mode on", "SR006": "Vulnerable library",
    "SR007": "No health check", "SR008": "Path on one person's computer",
}


def prompts() -> list[dict]:
    return json.loads(resources.files("shipready").joinpath("data/appbench_prompts.json").read_text())


def generate(out: Path, agent: str, command: str, with_policy: bool = False,
             limit: int | None = None, timeout: int = 1800) -> None:
    """command is a template run inside each app folder, e.g.
    'claude -p {prompt} --permission-mode acceptEdits'  or  'opencode run {prompt}'"""
    policy = Path(__file__).resolve().parents[1] / "AGENTS.md"
    for p in prompts()[:limit]:
        folder = Path(out) / agent / p["id"]
        folder.mkdir(parents=True, exist_ok=True)
        if with_policy and policy.exists():
            shutil.copy(policy, folder / "AGENTS.md")
            shutil.copy(policy, folder / "CLAUDE.md")
        cmd = command.replace("{prompt}", shlex.quote(p["prompt"] + " Use Python with Flask or FastAPI."))
        print(f"[{agent}] {p['id']}: {p['title']}", flush=True)
        subprocess.run(cmd, shell=True, cwd=folder, timeout=timeout)


def analyze(root: Path) -> dict:
    root = Path(root)
    rows, per_agent = [], defaultdict(lambda: {"apps": 0, "rules": defaultdict(int)})
    for agent_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for app_dir in sorted(p for p in agent_dir.iterdir() if p.is_dir()):
            findings = scan_app(app_dir)
            rules = sorted({f.rule for f in findings})
            per_agent[agent_dir.name]["apps"] += 1
            for r in rules:
                per_agent[agent_dir.name]["rules"][r] += 1
            rows.append({"agent": agent_dir.name, "app": app_dir.name, "findings": len(findings),
                         **{RULE_NAMES[r]: int(r in rules) for r in RULE_NAMES}})
    with open(root / "results.csv", "w", newline="") as f:
        if rows:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    lines = ["# AppBench results", "", "Share of apps with each problem, by coding agent.", "",
             "| Problem | " + " | ".join(per_agent) + " |",
             "| --- | " + " | ".join("---" for _ in per_agent) + " |"]
    for rule, name in RULE_NAMES.items():
        cells = []
        for agent, d in per_agent.items():
            n = d["apps"]
            cells.append(f"{d['rules'][rule] / n:.0%} ({d['rules'][rule]}/{n})" if n else "-")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    (root / "summary.md").write_text("\n".join(lines) + "\n")
    return {a: {"apps": d["apps"], "rules": dict(d["rules"])} for a, d in per_agent.items()}
