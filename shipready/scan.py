"""Find what keeps an AI-built app from being safe to share.

Python apps (Flask, FastAPI) are analysed with the standard-library AST, so
the scanner needs no network and no external tools. Each finding records the
rule, severity, file and line, plus the details a fix needs.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path

SECRET_PATTERNS = [
    ("Stripe live key", re.compile(r"sk_live_[0-9A-Za-z]{10,}"), "STRIPE_KEY"),
    ("Anthropic API key", re.compile(r"sk-ant-[0-9A-Za-z_-]{10,}"), "ANTHROPIC_API_KEY"),
    ("OpenAI API key", re.compile(r"sk-(proj-)?[0-9A-Za-z_-]{20,}"), "OPENAI_API_KEY"),
    ("SendGrid API key", re.compile(r"SG\.[\w-]{10,}\.[\w-]{10,}"), "SENDGRID_API_KEY"),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}"), "AWS_ACCESS_KEY_ID"),
    ("Slack token", re.compile(r"xox[bpas]-[\w-]{10,}"), "SLACK_TOKEN"),
    ("GitHub token", re.compile(r"ghp_[0-9A-Za-z]{30,}"), "GITHUB_TOKEN"),
]
SECRET_NAME = re.compile(r"(key|secret|token|password|passwd|pwd)", re.I)
PLACEHOLDER = re.compile(r"^(your|xxx|changeme|<|\$\{|example|test)", re.I)
MODEL_CLIENTS = {"OpenAI", "AsyncOpenAI", "AzureOpenAI", "Anthropic", "AsyncAnthropic"}
AUTH_MARKERS = {"protect", "login_required", "requires_auth", "auth_required",
                "HTTPBearer", "OAuth2PasswordBearer", "before_request"}
PERSONAL_PATH = re.compile(r"^(/Users/[^/]+/|/home/[^/]+/|[A-Za-z]:\\\\Users\\\\)")
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    line: int
    message: str
    fixable: bool = True
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _is_unsafe_sql(expr: ast.AST) -> bool:
    if isinstance(expr, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in expr.values)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Mod)):
        return True
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "format":
        return True
    return False


def detect_framework(tree: ast.AST) -> tuple[str | None, str | None]:
    """Return (framework, app variable name) if the module creates a web app."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            name = _call_name(node.value)
            if name in ("Flask", "FastAPI") and isinstance(node.targets[0], ast.Name):
                return name.lower(), node.targets[0].id
    return None, None


def scan_python(path: Path, rel: str) -> list[Finding]:
    src = path.read_text()
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [Finding("SR000", "high", rel, e.lineno or 1, f"File doesn't parse: {e.msg}", False)]
    out: list[Finding] = []
    framework, app_var = detect_framework(tree)

    # Map constant assignments so secrets get a sensible vault name.
    assigned_name: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            assigned_name[id(node.value)] = node.targets[0].id
        if isinstance(node, ast.keyword) and node.arg:
            assigned_name.setdefault(id(node.value), node.arg)

    for node in ast.walk(tree):
        # SR001 secrets in code, SR008 personal paths
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            for label, pattern, default_name in SECRET_PATTERNS:
                if pattern.search(value):
                    var = assigned_name.get(id(node))
                    vault_name = var.upper() if var and var.upper() != "API_KEY" and SECRET_NAME.search(var) else default_name
                    out.append(Finding("SR001", "critical", rel, node.lineno,
                                       f"{label} written into the code",
                                       meta={"vault_name": vault_name, "kind": label,
                                             "variable": var}))
                    break
            else:
                var = assigned_name.get(id(node))
                if (var and SECRET_NAME.search(var) and len(value) >= 8
                        and not PLACEHOLDER.search(value) and " " not in value):
                    out.append(Finding("SR001", "critical", rel, node.lineno,
                                       f"Secret-looking value assigned to {var}",
                                       meta={"vault_name": var.upper(), "kind": "secret",
                                             "variable": var}))
            if PERSONAL_PATH.search(value):
                out.append(Finding("SR008", "low", rel, node.lineno,
                                   f"Path on one person's computer: {value}", fixable=False))

        if isinstance(node, ast.Call):
            name = _call_name(node)
            # SR003 direct model provider clients
            if name in MODEL_CLIENTS:
                out.append(Finding("SR003", "medium", rel, node.lineno,
                                   f"Calls {name} directly instead of the company AI gateway",
                                   meta={"client": name}))
            # SR004 SQL built from strings
            if name in ("execute", "executemany") and node.args:
                arg = node.args[0]
                if _is_unsafe_sql(arg):
                    out.append(Finding("SR004", "high", rel, node.lineno,
                                       "SQL query built by pasting values into text"))
                elif isinstance(arg, ast.Name):
                    for parent in ast.walk(tree):
                        if (isinstance(parent, ast.Assign) and isinstance(parent.targets[0], ast.Name)
                                and parent.targets[0].id == arg.id and _is_unsafe_sql(parent.value)):
                            out.append(Finding("SR004", "high", rel, parent.lineno,
                                               "SQL query built by pasting values into text",
                                               meta={"via": arg.id}))
                            break
            # SR005 debug mode
            if name == "run":
                for kw in node.keywords:
                    if kw.arg == "debug" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        out.append(Finding("SR005", "medium", rel, node.lineno,
                                           "Debug mode is on (shows code and allows running commands)"))

    if framework:
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        calls = {_call_name(n) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        if not (AUTH_MARKERS & (names | attrs | calls)):
            out.append(Finding("SR002", "high", rel, 1,
                               f"{ {'flask': 'Flask', 'fastapi': 'FastAPI'}[framework]} app has no sign-in on any page",
                               meta={"framework": framework, "app_var": app_var}))
        if "/healthz" not in src and "add_healthz" not in src:
            out.append(Finding("SR007", "low", rel, 1, "No health check for the platform to watch",
                               meta={"framework": framework, "app_var": app_var}))
    return out


def _parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", v)[:3])


def scan_requirements(path: Path, rel: str) -> list[Finding]:
    advisories = json.loads(resources.files("shipready").joinpath("data/advisories.json").read_text())
    out = []
    for i, line in enumerate(path.read_text().splitlines(), start=1):
        m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*==\s*([0-9][^\s;#]*)", line)
        if not m:
            continue
        pkg, ver = m.group(1).lower(), m.group(2)
        for adv in advisories.get(pkg, []):
            if _parse_version(ver) < _parse_version(adv["fixed"]):
                out.append(Finding("SR006", adv["severity"], rel, i,
                                   f"{pkg} {ver} has a known vulnerability ({adv['id']}): {adv['summary']}",
                                   meta={"package": pkg, "version": ver, "fixed": adv["fixed"],
                                         "advisory": adv["id"]}))
    return out


def scan_app(root: Path) -> list[Finding]:
    root = Path(root)
    findings: list[Finding] = []
    for path in sorted(root.rglob("*.py")):
        if any(part.startswith(".") or part in ("venv", ".venv", "__pycache__") for part in path.parts):
            continue
        findings += scan_python(path, str(path.relative_to(root)))
    req = root / "requirements.txt"
    if req.exists():
        findings += scan_requirements(req, "requirements.txt")
    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.file, f.line))
    return findings


def entrypoint(root: Path) -> tuple[Path | None, str | None, str | None]:
    """Find the module that creates the web app: (path, framework, variable)."""
    for path in sorted(Path(root).rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        try:
            fw, var = detect_framework(ast.parse(path.read_text()))
        except SyntaxError:
            continue
        if fw:
            return path, fw, var
    return None, None, None
