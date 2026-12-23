"""Fault rules written in a plain text file, for any vehicle with a DBC file.

    [[rule]]
    name = "cell_overtemp"
    when = "TempMax >= 60"
    hold = 0.2            # seconds it must last
    severity = "stop"     # or "warn"
"""
from __future__ import annotations

import ast
import operator
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cantools

_MATH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_COMPARE = {ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Eq: operator.eq, ast.NotEq: operator.ne}


class RuleError(ValueError):
    """The rules file has a mistake. The message says what and where."""


@dataclass(frozen=True)
class Rule:
    name: str
    severity: str
    needs: tuple[str, ...]
    test: Callable[[dict], bool]
    hold: float
    when: str = ""


def _build(node: ast.AST) -> Callable[[dict], float]:
    """Turn a small, safe part of Python's expression grammar into a function."""
    if isinstance(node, ast.BoolOp):
        parts = [_build(v) for v in node.values]
        every = all if isinstance(node.op, ast.And) else any
        return lambda s: every(p(s) for p in parts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub)):
        inner = _build(node.operand)
        return (lambda s: not inner(s)) if isinstance(node.op, ast.Not) else (lambda s: -inner(s))
    if isinstance(node, ast.BinOp) and type(node.op) in _MATH:
        left, right, op = _build(node.left), _build(node.right), _MATH[type(node.op)]
        return lambda s: op(left(s), right(s))
    if isinstance(node, ast.Compare) and all(type(o) in _COMPARE for o in node.ops):
        values, ops = [_build(node.left), *map(_build, node.comparators)], [_COMPARE[type(o)] for o in node.ops]
        return lambda s: all(op(values[i](s), values[i + 1](s)) for i, op in enumerate(ops))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "abs" and len(node.args) == 1 and not node.keywords:
        inner = _build(node.args[0])
        return lambda s: abs(inner(s))
    if isinstance(node, ast.Name):
        return lambda s, n=node.id: s[n]
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return lambda s, v=node.value: v
    raise RuleError("use only signal names, numbers, + - * /, comparisons, and, or, not, abs()")


def compile_rule(raw: dict, signals: set[str]) -> Rule:
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        raise RuleError("every rule needs a name")
    try:
        unknown_keys = set(raw) - {"name", "when", "hold", "severity"}
        if unknown_keys:
            raise RuleError(f"unknown setting {', '.join(sorted(unknown_keys))}")
        if raw.get("severity", "warn") not in ("warn", "stop"):
            raise RuleError('severity must be "warn" or "stop"')
        hold = raw.get("hold", 0)
        if isinstance(hold, bool) or not isinstance(hold, (int, float)) or not 0 <= hold <= 3600:
            raise RuleError("hold must be a number of seconds")
        try:
            tree = ast.parse(str(raw["when"]), mode="eval").body
        except (SyntaxError, KeyError):
            raise RuleError("'when' is missing or can't be read") from None
        if not isinstance(tree, (ast.Compare, ast.BoolOp)) and not (isinstance(tree, ast.UnaryOp) and isinstance(tree.op, ast.Not)):
            raise RuleError("'when' must compare something, such as TempMax >= 60")
        test = _build(tree)
        needs = tuple(sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - {"abs"}))
        missing = [n for n in needs if n not in signals]
        if missing or not needs:
            raise RuleError(f"the DBC file has no signal called {', '.join(missing)}" if missing else "'when' must name a signal")
    except RuleError as error:
        raise RuleError(f"rule {name!r}: {error}") from None
    return Rule(name, raw.get("severity", "warn"), needs, test, float(hold), raw["when"])


def load_rules(path: str | Path, db: cantools.database.Database) -> tuple[Rule, ...]:
    try:
        raw = tomllib.loads(Path(path).read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise RuleError(f"{path}: {error}") from None
    signals = {s.name for m in db.messages for s in m.signals}
    rules = tuple(compile_rule(r, signals) for r in raw.get("rule", []))
    names = [r.name for r in rules]
    if not rules or len(set(names)) != len(names):
        raise RuleError(f"{path}: add at least one [[rule]], each with its own name")
    return rules
