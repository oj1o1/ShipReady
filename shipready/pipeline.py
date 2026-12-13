"""make_ready: take an app from "works on my laptop" to "safe to share".

    snapshot behaviour -> scan -> fix one thing -> re-scan + re-check -> keep or undo

The LLM-free core: every fix is deterministic, and a fix is kept only if the
problem is gone AND the app still behaves exactly as before. Whatever can't be
fixed safely goes to a person, with a plain-English reason.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import explain
from .fix import FIX_ORDER, apply_fix
from .scan import Finding, entrypoint, scan_app
from .store import Store
from .vault import Vault
from .verify import same_behaviour, snapshot, strangers_blocked


@dataclass
class Report:
    app: str
    ok: bool
    fixed: list[dict] = field(default_factory=list)
    needs_person: list[dict] = field(default_factory=list)
    verified: str = ""
    question: str | None = None
    seconds: float = 0.0
    before: dict = field(default_factory=dict)

    def builder_text(self) -> str:
        lines = []
        if not self.ok:
            return "I couldn't get this app ready: " + self.verified
        lines.append(f"Your app '{self.app}' is ready to share. Here's what I did:")
        for f in self.fixed:
            lines.append("  ✓ " + f["say"])
        for f in self.needs_person:
            lines.append("  • " + f["say"])
        lines.append("  ✓ " + self.verified)
        if self.question:
            lines.append("")
            lines.append(self.question)
        return "\n".join(lines)


def make_ready(app_dir: Path, app: str, owner: str, share_with: list[str] | None = None,
               store: Store | None = None, vault: Vault | None = None) -> Report:
    t0 = time.time()
    app_dir = Path(app_dir).resolve()
    store = store or Store()
    vault = vault or Vault()
    entry, framework, var = entrypoint(app_dir)
    if not entry:
        return Report(app, False, verified="I couldn't find a Flask or FastAPI app in this folder.")
    rel_entry = str(entry.relative_to(app_dir))
    store.upsert_app(app, owner, str(app_dir), framework)
    store.clear_findings(app)

    backup = app_dir / ".shipready" / "original"
    if not backup.exists():
        shutil.copytree(app_dir, backup, ignore=shutil.ignore_patterns(".shipready", "*.db", "__pycache__"))

    env = {"SHIPREADY_APP": app, **vault.env_for(app)}
    before = snapshot(app_dir, rel_entry, framework, var, env=env, signed_in=True)
    if not before.get("ok"):
        return Report(app, False, verified="the app doesn't start on its own yet. "
                      "Ask your AI agent to fix this error first:\n" + before.get("error", "")[-600:])

    report = Report(app, True, before=before)
    skipped: set[tuple] = set()
    for rule in FIX_ORDER:
        while True:
            targets = [f for f in scan_app(app_dir)
                       if f.rule == rule and f.fixable and (f.rule, f.file, f.line, f.message) not in skipped]
            if not targets:
                break
            f = targets[0]
            path = app_dir / f.file
            saved = path.read_text()
            staged: dict[str, str] = {}
            changed = apply_fix(app_dir, f, store_secret=lambda n, v: staged.__setitem__(n, v))
            if not changed:
                skipped.add((f.rule, f.file, f.line, f.message))
                _needs_person(report, store, app, f, "I couldn't find a safe automatic fix.")
                continue
            trial_env = {**env, **staged}
            after = snapshot(app_dir, rel_entry, framework, var, env=trial_env, signed_in=True)
            ok, why = same_behaviour(before, after)
            if ok and rule == "SR002" and not strangers_blocked(after):
                ok, why = False, "Sign-in was added but strangers could still open pages."
            if not ok:
                path.write_text(saved)
                skipped.add((f.rule, f.file, f.line, f.message))
                _needs_person(report, store, app, f, f"my fix would have changed the app ({why})")
                continue
            for name, value in staged.items():
                vault.put(app, name, value)
            env = trial_env
            say = explain.for_builder(f)
            report.fixed.append({"rule": f.rule, "file": f.file, "line": f.line, "say": say,
                                 "it": explain.for_it(f)})
            store.add_finding(app, f.to_dict(), "fixed", say)
            store.audit("shipready", "fix." + f.rule, app, "applied", explain.for_it(f))

    for f in scan_app(app_dir):
        if (f.rule, f.file, f.line, f.message) in skipped:
            continue
        reason = ("ask your AI agent to save the file inside the app's own folder, or ask IT to accept it."
                  if f.rule == "SR008" else "someone who knows the app should decide this.")
        _needs_person(report, store, app, f, reason)

    final = snapshot(app_dir, rel_entry, framework, var, env=env, signed_in=True)
    ok, why = same_behaviour(before, final)
    report.ok = ok
    pages = len(before.get("pages", {}))
    report.verified = (f"I checked all {pages} pages before and after: they answer exactly as before"
                       + (", and strangers without sign-in are turned away." if strangers_blocked(final) else ".")
                       ) if ok else why
    if share_with:
        store.set_app(app, groups=share_with, status="ready")
    else:
        store.set_app(app, status="ready")
        report.question = "Who should be able to open this app? (for example: finance, or everyone)"
    report.seconds = round(time.time() - t0, 1)
    out = app_dir / ".shipready"
    out.mkdir(exist_ok=True)
    (out / "report.json").write_text(json.dumps(report.__dict__, indent=2, default=str))
    (out / "report.txt").write_text(
    report.builder_text(),
    encoding="utf-8"
)
    store.audit(owner, "app.make_ready", app, "ready" if ok else "failed",
                {"fixed": len(report.fixed), "needs_person": len(report.needs_person),
                 "seconds": report.seconds})
    return report


def _needs_person(report: Report, store: Store, app: str, f: Finding, reason: str) -> None:
    say = explain.for_builder(f, fixed=False, reason=reason)
    report.needs_person.append({"rule": f.rule, "file": f.file, "line": f.line, "say": say,
                                "it": explain.for_it(f)})
    store.add_finding(app, f.to_dict(), "needs-person", reason)
    store.request("finding", app, f"{f.message} ({f.file}:{f.line})",
                  {"rule": f.rule, "reason": reason, "ref": f"{f.rule} {f.file}:{f.line}",
                   "ask": "Approve to accept this risk, or deny and ask the builder to change it."},
                  requested_by="shipready")
