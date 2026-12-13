"""Deterministic code changes that make an app safe to share.

Each fix is a libcst transformation, so the rest of the code keeps its exact
formatting and comments. Fixes never run blind: the pipeline re-scans and
re-checks the app's behaviour after every single fix and undoes any fix that
changes what the app does.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

import libcst as cst

from .scan import MODEL_CLIENTS, PLACEHOLDER, SECRET_NAME, SECRET_PATTERNS

# ---------------------------------------------------------------- helpers


def ensure_import(module: cst.Module, line: str) -> cst.Module:
    """Add `line` after the last top-level import, unless it's already there."""
    if line in module.code:
        return module
    m = re.match(r"from shipready\.runtime import (\w+)$", line)
    if m:
        name = m.group(1)
        body = list(module.body)
        for i, node in enumerate(body):
            if isinstance(node, cst.SimpleStatementLine) and isinstance(node.body[0], cst.ImportFrom):
                imp = node.body[0]
                if cst.Module([]).code_for_node(imp.module) == "shipready.runtime" and \
                        not isinstance(imp.names, cst.ImportStar):
                    if any(a.name.value == name for a in imp.names):
                        return module
                    names = list(imp.names)
                    names[-1] = names[-1].with_changes(comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" ")))
                    names.append(cst.ImportAlias(name=cst.Name(name)))
                    body[i] = node.with_changes(body=[imp.with_changes(names=names)])
                    return module.with_changes(body=body)
    stmt = cst.parse_statement(line + "\n")
    body = list(module.body)
    insert_at = 0
    for i, node in enumerate(body):
        if isinstance(node, cst.SimpleStatementLine) and any(
                isinstance(s, (cst.Import, cst.ImportFrom)) for s in node.body):
            insert_at = i + 1
        elif i == 0 and isinstance(node, cst.SimpleStatementLine) and isinstance(
                node.body[0], cst.Expr) and isinstance(node.body[0].value, cst.SimpleString):
            insert_at = 1  # module docstring
    body.insert(insert_at, stmt)
    return module.with_changes(body=body)


def _call_name(node: cst.Call) -> str:
    f = node.func
    if isinstance(f, cst.Name):
        return f.value
    if isinstance(f, cst.Attribute):
        return f.attr.value
    return ""


def _string_value(node: cst.BaseExpression) -> str | None:
    if isinstance(node, cst.SimpleString):
        return node.evaluated_value if isinstance(node.evaluated_value, str) else None
    return None


# ---------------------------------------------------------------- SR003 model gateway


class _ModelGateway(cst.CSTTransformer):
    PROVIDERS = ("openai", "anthropic")

    def __init__(self):
        self.changed = False

    def leave_Call(self, original, updated):
        if _call_name(updated) in MODEL_CLIENTS:
            self.changed = True
            return cst.parse_expression("gateway.client()")
        return updated

    def leave_SimpleStatementLine(self, original, updated):
        keep = []
        for s in updated.body:
            if isinstance(s, cst.Import) and all(
                    a.name.value in self.PROVIDERS for a in s.names if isinstance(a.name, cst.Name)):
                self.changed = True
                continue
            if isinstance(s, cst.ImportFrom) and isinstance(s.module, cst.Name) \
                    and s.module.value in self.PROVIDERS:
                self.changed = True
                continue
            keep.append(s)
        if not keep:
            return cst.RemoveFromParent()
        return updated.with_changes(body=keep)


def fix_model_gateway(src: str, **_) -> str | None:
    mod = cst.parse_module(src)
    t = _ModelGateway()
    new = mod.visit(t)
    if not t.changed:
        return None
    return ensure_import(new, "from shipready.runtime import gateway").code


# ---------------------------------------------------------------- SR001 secrets


class _Secrets(cst.CSTTransformer):
    def __init__(self, used_names: set[str]):
        self.used = used_names
        self.moved: dict[str, str] = {}
        self.removed: list[str] = []
        self._target: str | None = None

    def _vault_name(self, value: str, var: str | None) -> str | None:
        for _, pattern, default in SECRET_PATTERNS:
            if pattern.search(value):
                if var and var.upper() != "API_KEY" and SECRET_NAME.search(var):
                    return var.upper()
                return default
        if var and SECRET_NAME.search(var) and len(value) >= 8 \
                and not PLACEHOLDER.search(value) and " " not in value:
            return var.upper()
        return None

    def visit_Assign(self, node):
        t = node.targets[0].target
        self._target = t.value if isinstance(t, cst.Name) else None

    def leave_Assign(self, original, updated):
        self._target = None
        return updated

    def leave_SimpleStatementLine(self, original, updated):
        # Drop an unused provider key: the AI gateway holds model keys now.
        if len(updated.body) == 1 and isinstance(updated.body[0], cst.Assign):
            a = updated.body[0]
            t = a.targets[0].target
            val = _string_value(a.value)
            if isinstance(t, cst.Name) and val and t.value not in self.used and \
                    self._vault_name(val, t.value) in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
                self.removed.append(t.value)
                return cst.RemoveFromParent()
        return updated

    def leave_Arg(self, original, updated):
        if updated.keyword is not None:
            val = _string_value(updated.value)
            if val:
                name = self._vault_name(val, updated.keyword.value)
                if name:
                    self.moved[name] = val
                    return updated.with_changes(value=cst.parse_expression(f'vault.get("{name}")'))
        return updated

    def leave_SimpleString(self, original, updated):
        val = _string_value(updated)
        if not val:
            return updated
        name = self._vault_name(val, self._target)
        if not name:
            return updated
        provider_key = name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
        if provider_key and (self._target is None or self._target not in self.used):
            # Either an unused constant (dropped below) or a keyword argument (handled in leave_Arg).
            return updated
        if self._target is None and SECRET_NAME.search(name) is None:
            return updated
        self.moved[name] = val
        return cst.parse_expression(f'vault.get("{name}")')


def fix_secrets(src: str, store_secret: Callable[[str, str], None] | None = None, **_) -> str | None:
    mod = cst.parse_module(src)
    # Names read anywhere other than their own assignment.
    used = set(re.findall(r"\b([A-Z_][A-Z0-9_]*)\b", src))
    counts = {n: len(re.findall(rf"\b{n}\b", src)) for n in used}
    used = {n for n, c in counts.items() if c > 1}
    t = _Secrets(used)
    new = mod.visit(t)
    if not t.moved and not t.removed:
        return None
    if store_secret:
        for name, value in t.moved.items():
            store_secret(name, value)
    if t.moved:
        new = ensure_import(new, "from shipready.runtime import vault")
    return new.code


# ---------------------------------------------------------------- SR004 SQL


def _parts(expr: cst.BaseExpression) -> list | None:
    """Flatten an f-string or a + chain into text and expression parts."""
    if isinstance(expr, cst.FormattedString):
        out = []
        for p in expr.parts:
            if isinstance(p, cst.FormattedStringText):
                out.append(p.value)
            elif isinstance(p, cst.FormattedStringExpression):
                out.append(p.expression)
        return out
    if isinstance(expr, cst.BinaryOperation) and isinstance(expr.operator, cst.Add):
        left, right = _parts(expr.left), _parts(expr.right)
        return None if left is None or right is None else left + right
    s = _string_value(expr)
    if s is not None:
        return [s]
    if isinstance(expr, (cst.Name, cst.Attribute, cst.Call, cst.Subscript)):
        return [expr]
    return None


def _parameterise(expr: cst.BaseExpression, placeholder: str):
    parts = _parts(expr)
    if not parts or all(isinstance(p, str) for p in parts):
        return None
    sql, params = "", []
    for p in parts:
        if isinstance(p, str):
            sql += p
        else:
            # Drop quotes the AI put around the pasted value: '{x}' -> ?
            if sql.endswith(("'", '"')):
                sql = sql[:-1]
                params.append(("strip", p))
            else:
                params.append(("keep", p))
            sql += placeholder
    sql = re.sub(r"\?['\"]", "?", sql) if placeholder == "?" else re.sub(r"%s['\"]", "%s", sql)
    exprs = [p for _, p in params]
    tuple_src = "(" + ", ".join(cst.Module([]).code_for_node(e) for e in exprs) + ("," if len(exprs) == 1 else "") + ")"
    return cst.SimpleString(repr(sql)), cst.parse_expression(tuple_src)


_SQL_START = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|WITH|REPLACE)\b", re.I)


def _looks_like_sql(expr: cst.BaseExpression) -> bool:
    """True only when the text *starts* like a SQL statement, so HTML such as
    '<select name=...>' or prose that mentions 'update' is never rewritten."""
    parts = _parts(expr) or []
    first = next((p for p in parts if isinstance(p, str)), "")
    first = first.lstrip("'\"").lstrip()
    return bool(_SQL_START.match(first))


class _ExecutedNames(cst.CSTVisitor):
    """Variables passed straight to .execute(...): only these may be rewritten."""

    def __init__(self):
        self.names: set[str] = set()

    def visit_Call(self, node):
        if _call_name(node) in ("execute",) and node.args and isinstance(node.args[0].value, cst.Name):
            self.names.add(node.args[0].value.value)


class _SQL(cst.CSTTransformer):
    def __init__(self, placeholder: str, executed: set[str] | None = None):
        self.ph = placeholder
        self.changed = False
        self.var_params: dict[str, cst.BaseExpression] = {}
        self.executed = executed or set()

    def leave_Assign(self, original, updated):
        t = updated.targets[0].target
        if (isinstance(t, cst.Name) and t.value in self.executed
                and isinstance(updated.value, (cst.BinaryOperation, cst.FormattedString))):
            if _looks_like_sql(updated.value):
                res = _parameterise(updated.value, self.ph)
                if res:
                    self.var_params[t.value] = res[1]
                    self.changed = True
                    return updated.with_changes(value=res[0])
        return updated

    def leave_Call(self, original, updated):
        if _call_name(updated) not in ("execute",) or not updated.args or len(updated.args) > 1:
            return updated
        first = updated.args[0].value
        if isinstance(first, cst.Name) and first.value in self.var_params:
            self.changed = True
            return updated.with_changes(args=[updated.args[0], cst.Arg(self.var_params[first.value])])
        if isinstance(first, (cst.FormattedString, cst.BinaryOperation)):
            res = _parameterise(first, self.ph)
            if res:
                self.changed = True
                return updated.with_changes(args=[cst.Arg(res[0]), cst.Arg(res[1])])
        return updated


def fix_sql(src: str, **_) -> str | None:
    placeholder = "%s" if re.search(r"\b(psycopg|psycopg2|pymysql|mysql)\b", src) else "?"
    module = cst.parse_module(src)
    names = _ExecutedNames()
    module.visit(names)
    t = _SQL(placeholder, names.names)
    new = module.visit(t)
    return new.code if t.changed else None


# ---------------------------------------------------------------- SR005 debug


class _Debug(cst.CSTTransformer):
    changed = False

    def leave_Arg(self, original, updated):
        if updated.keyword is not None and updated.keyword.value == "debug" and \
                isinstance(updated.value, cst.Name) and updated.value.value == "True":
            self.changed = True
            return updated.with_changes(value=cst.Name("False"))
        return updated


def fix_debug(src: str, **_) -> str | None:
    t = _Debug()
    new = cst.parse_module(src).visit(t)
    return new.code if t.changed else None


# ---------------------------------------------------------------- SR002 sign-in, SR007 health


def _insert_after_app(src: str, app_var: str, call: str, import_name: str) -> str | None:
    mod = cst.parse_module(src)
    body = list(mod.body)
    for i, node in enumerate(body):
        if isinstance(node, cst.SimpleStatementLine) and isinstance(node.body[0], cst.Assign):
            a = node.body[0]
            t = a.targets[0].target
            if isinstance(t, cst.Name) and t.value == app_var and isinstance(a.value, cst.Call) \
                    and _call_name(a.value) in ("Flask", "FastAPI"):
                body.insert(i + 1, cst.parse_statement(f"{call}({app_var})\n"))
                new = mod.with_changes(body=body)
                return ensure_import(new, f"from shipready.runtime import {import_name}").code
    return None


def fix_sign_in(src: str, meta: dict | None = None, **_) -> str | None:
    if "protect(" in src:
        return None
    return _insert_after_app(src, (meta or {}).get("app_var", "app"), "protect", "protect")


def fix_health(src: str, meta: dict | None = None, **_) -> str | None:
    if "add_healthz(" in src:
        return None
    return _insert_after_app(src, (meta or {}).get("app_var", "app"), "add_healthz", "add_healthz")


# ---------------------------------------------------------------- SR006 dependencies


def fix_dependency(src: str, meta: dict | None = None, **_) -> str | None:
    meta = meta or {}
    pattern = re.compile(rf"^(\s*{re.escape(meta['package'])}\s*==\s*){re.escape(meta['version'])}",
                         re.I | re.M)
    new = pattern.sub(rf"\g<1>{meta['fixed']}", src)
    return new if new != src else None


FIXERS: dict[str, Callable[..., str | None]] = {
    "SR003": fix_model_gateway,
    "SR001": fix_secrets,
    "SR004": fix_sql,
    "SR005": fix_debug,
    "SR002": fix_sign_in,
    "SR007": fix_health,
    "SR006": fix_dependency,
}

# Order matters: route model calls first, so their keys become unused and are dropped
# instead of being stored; sign-in goes last among code changes.
FIX_ORDER = ["SR003", "SR001", "SR004", "SR005", "SR007", "SR002", "SR006"]


def apply_fix(root: Path, finding, store_secret=None) -> bool:
    path = Path(root) / finding.file
    src = path.read_text()
    new = FIXERS[finding.rule](src, meta=finding.meta, store_secret=store_secret)
    if new is None or new == src:
        return False
    path.write_text(new)
    return True
