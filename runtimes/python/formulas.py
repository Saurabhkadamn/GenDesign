"""Safe engineering formulas: parameters, unit suffixes and dependency order.

Nothing here calls eval(). A formula is parsed to a Python AST and only the
listed arithmetic, comparisons and functions are interpreted.
"""

from __future__ import annotations

import ast
import math
import re

LENGTH = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "um": 0.001, "in": 25.4, "ft": 304.8}
ANGLE = {"deg": 1.0, "rad": 180.0 / math.pi}
_UNIT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(mm|cm|um|m|in|ft|deg|rad)\b")
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

FUNCTIONS = {
    "min": min, "max": max, "abs": abs, "round": round, "sqrt": math.sqrt,
    "floor": math.floor, "ceil": math.ceil, "exp": math.exp, "log": math.log,
    "hypot": math.hypot,
    # Angles in this product are always degrees, for the user and in formulas.
    "sin": lambda a: math.sin(math.radians(a)),
    "cos": lambda a: math.cos(math.radians(a)),
    "tan": lambda a: math.tan(math.radians(a)),
    "asin": lambda v: math.degrees(math.asin(v)),
    "acos": lambda v: math.degrees(math.acos(v)),
    "atan": lambda v: math.degrees(math.atan(v)),
    "atan2": lambda y, x: math.degrees(math.atan2(y, x)),
}
CONSTANTS = {"pi": math.pi, "true": True, "false": False}
RESERVED = set(FUNCTIONS) | set(CONSTANTS) | {"if", "else", "and", "or", "not"}


class FormulaError(ValueError):
    pass


def _prepare(source):
    if not isinstance(source, str) or not source.strip():
        raise FormulaError("Enter a number or a formula.")
    if len(source) > 500:
        raise FormulaError("The formula is longer than 500 characters.")
    text = _UNIT.sub(lambda m: f"({m[1]}*{({**LENGTH, **ANGLE})[m[2]]!r})", source.strip())
    text = text.replace("^", "**")
    try:
        return ast.parse(text, mode="eval").body
    except SyntaxError:
        raise FormulaError(f"This formula cannot be read: {source}") from None


def names_in(source):
    """Parameter names a formula depends on (function names excluded)."""
    if isinstance(source, bool) or isinstance(source, (int, float)):
        return set()
    tree = _prepare(source)
    called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - called - set(CONSTANTS)


def evaluate(source, values=None, functions=None):
    if isinstance(source, bool):
        return source
    if isinstance(source, (int, float)):
        if not math.isfinite(source):
            raise FormulaError("A value must be a finite number.")
        return source
    values = values or {}
    functions = {**FUNCTIONS, **(functions or {})}

    def visit(node):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str)):
                return node.value
            raise FormulaError("Only numbers and names can be used in a formula.")
        if isinstance(node, ast.Name):
            if node.id in values:
                return values[node.id]
            if node.id in CONSTANTS:
                return CONSTANTS[node.id]
            raise FormulaError(f"Unknown parameter: {node.id}")
        if isinstance(node, ast.UnaryOp):
            value = visit(node.operand)
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return value
            if isinstance(node.op, ast.Not):
                return not value
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(left, str) or isinstance(right, str):
                raise FormulaError("Text cannot be used in arithmetic.")
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
                if right == 0:
                    raise FormulaError("The formula divides by zero.")
                if isinstance(node.op, ast.Div):
                    return left / right
                return left // right if isinstance(node.op, ast.FloorDiv) else left % right
            if isinstance(node.op, ast.Pow):
                if abs(right) > 64:
                    raise FormulaError("The exponent is too large.")
                return left ** right
        if isinstance(node, ast.BoolOp):
            results = [visit(v) for v in node.values]
            return all(results) if isinstance(node.op, ast.And) else any(results)
        if isinstance(node, ast.Compare):
            left = visit(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = visit(comparator)
                # Engineering comparisons must not fail on the last float bit.
                slack = 1e-9 * max(1.0, abs(left), abs(right))
                known = {ast.Lt: left < right - slack, ast.LtE: left <= right + slack,
                         ast.Gt: left > right + slack, ast.GtE: left >= right - slack,
                         ast.Eq: abs(left - right) <= slack, ast.NotEq: abs(left - right) > slack}
                if type(op) not in known:
                    raise FormulaError("This comparison is not supported.")
                if not known[type(op)]:
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return visit(node.body) if visit(node.test) else visit(node.orelse)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if node.func.id not in functions:
                raise FormulaError(f"Unknown function: {node.func.id}")
            function = functions[node.func.id]
            if getattr(function, "takes_names", False):  # gap(cover, housing): these are parts, not parameters
                return function(*[a.id if isinstance(a, ast.Name) else visit(a) for a in node.args])
            return function(*[visit(a) for a in node.args])
        raise FormulaError("This formula uses something that is not supported.")

    try:
        value = visit(_prepare(source))
    except FormulaError:
        raise
    except (TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise FormulaError(f"{source}: {exc}") from None
    if isinstance(value, complex) or isinstance(value, float) and not math.isfinite(value):
        raise FormulaError(f"{source} does not give a finite number.")
    return value


def solve_parameters(parameters):
    """Evaluate every parameter in dependency order; report the loop if there is one."""
    table = {}
    for item in parameters:
        name = item["name"]
        if not NAME.match(name) or name in RESERVED:
            raise FormulaError(f"'{name}' cannot be used as a parameter name.")
        if name in table:
            raise FormulaError(f"Two parameters are both named '{name}'.")
        table[name] = item["value"]
    done, trail = {}, []

    def visit(name, needed_by=None):
        if name in done:
            return
        if name not in table:
            raise FormulaError(f"Parameter '{needed_by}' uses '{name}', which does not exist.")
        if name in trail:
            raise FormulaError("These parameters depend on each other in a loop: "
                               + " -> ".join([*trail[trail.index(name):], name]))
        trail.append(name)
        for dependency in sorted(names_in(table[name])):
            visit(dependency, name)
        trail.pop()
        try:
            done[name] = evaluate(table[name], done)
        except FormulaError as exc:
            raise FormulaError(f"Parameter '{name}': {exc}") from None

    for name in table:
        visit(name)
    return done
