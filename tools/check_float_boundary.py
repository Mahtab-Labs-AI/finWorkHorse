"""Fail on float use outside the float zones (ADR-0010 sections 1, 4 and 10): `make lint-python`.

It reads syntax, not types. It can't see that `a / b` divides two ints, or that a variable holds a
float; mypy and the trap set by analytics.money.install_context() cover part of that.
"""

import ast
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# ADR-0010 section 1; adding a zone needs a change there. Every other folder is a money zone.
FLOAT_ZONES = ("analytics/numeric.py", "analytics/returns/xirr.py", "analytics/risk/")
# (file, name) -> why no amount can pass through it. An entry that matches nothing fails the check.
ALLOWED = {
    ("api/auth/id_token.py", "json.load"): "sign-in provider documents: URLs and public keys",
}

INTEGER_MATH = {f"math.{name}" for name in ("comb", "factorial", "gcd", "isqrt", "lcm", "perm")}
FROM_SQL = {"read_sql", "read_sql_query", "read_sql_table", "from_records"}
JSON_READERS = {"json.load", "json.loads", "json.JSONDecoder"}
# The rest of the statistics module keeps Decimals.
FLOAT_STATISTICS = {
    f"statistics.{name}"
    for name in ("correlation", "covariance", "fmean", "geometric_mean", "kde", "linear_regression")
}
TYPE_CHECKS = {"isinstance", "issubclass"}
REDUCTIONS = {"mean", "median", "std", "var"}
SQL_TYPES = {"Float", "FLOAT", "REAL", "Double", "DOUBLE", "DOUBLE_PRECISION"}
SQL_CALL = r"(?:ln|exp|pow|power|percentile_cont)"
SQL_FLOAT = r"(?:float\d?|real|double\s+precision)\b"
SQL = re.compile(
    rf"\b{SQL_CALL}\s*\(|::\s*{SQL_FLOAT}|\bcast\s*\(.*?\bas\s+{SQL_FLOAT}",
    re.IGNORECASE | re.DOTALL,
)
Finding = tuple[int, str, str]  # line, name, message


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Local name -> full name, for every import in the file."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update({a.asname: a.name for a in node.names if a.asname})
        elif isinstance(node, ast.ImportFrom):
            names.update({a.asname or a.name: f"{node.module}.{a.name}" for a in node.names})
    return names


def _is_float(node: ast.AST) -> bool:
    """A float literal, or arithmetic on one."""
    if isinstance(node, ast.UnaryOp):
        return _is_float(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_float(node.left) or _is_float(node.right)
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return any(map(_is_float, node.elts))
    return isinstance(node, ast.Constant) and isinstance(node.value, float)


def _is_int(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        return isinstance(node.func, ast.Name) and node.func.id in ("int", "len")
    return isinstance(node, ast.Constant) and isinstance(node.value, int)


def _floats(node: ast.AST | None) -> list[ast.AST]:
    """Every use of the name float under this node."""
    under = ast.walk(node) if node else ()
    return [n for n in under if isinstance(n, ast.Name) and n.id == "float"]


class _Scan:
    def __init__(self, tree: ast.AST) -> None:
        self.tree, self.aliases = tree, _aliases(tree)

    def name(self, node: ast.AST) -> str:
        """The full dotted name, with ? for a part that is not a name."""
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        return f"{self.name(node.value)}.{node.attr}" if isinstance(node, ast.Attribute) else "?"

    def findings(self) -> Iterator[Finding]:
        # Docstrings, the pieces of an f-string that is checked as a whole, and float as a type.
        skip: set[ast.AST] = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                skip.add(node.value)
            elif isinstance(node, ast.JoinedStr):
                skip.update(part for part in node.values if isinstance(part, ast.Constant))
            elif isinstance(node, ast.Call) and self.name(node.func) in TYPE_CHECKS:
                skip.update(name for types in node.args[1:] for name in _floats(types))
            for field in ("annotation", "returns"):
                skip.update(_floats(getattr(node, field, None)))
        for node in ast.walk(self.tree):
            if node not in skip:
                for name, message in self.check(node):
                    yield getattr(node, "lineno", 0), name, message

    def check(self, node: ast.AST) -> Iterator[tuple[str, str]]:
        if isinstance(node, ast.Call):
            yield from self.check_call(node)
        elif isinstance(node, ast.Name | ast.Attribute):
            name = self.name(node)
            last = name.rpartition(".")[2]
            if name in ("float", "builtins.float") or last == "__float__":
                yield name, "only analytics/numeric.py turns a Decimal into a float"
            elif name in FLOAT_STATISTICS:
                yield name, "this function always returns a float"
            elif name.startswith("math.") and name not in INTEGER_MATH:
                yield name, "math functions turn a Decimal into a float"
            elif last == "from_float":
                yield name, 'build a Decimal from a string, such as Decimal("0.1")'
            elif re.fullmatch(r".+\.float\d+", name):
                yield name, "NumPy floats belong in the float zones"
            elif name.startswith("sqlalchemy.") and last in SQL_TYPES:
                yield name, "a float database type; use Numeric"
            elif re.search(rf"(^|\.)func\.{SQL_CALL}$", name):
                yield name, "this SQL function returns double precision"
        elif isinstance(node, ast.Compare):
            exact = any(isinstance(op, ast.Eq | ast.NotEq | ast.In | ast.NotIn) for op in node.ops)
            if exact and any(map(_is_float, [node.left, *node.comparators])):
                yield "float comparison", "comparing a Decimal with a float is silently wrong"
        elif isinstance(node, ast.Subscript) and _is_float(node.slice):
            yield "float lookup", "a float key never matches the Decimal it looks like"
        elif isinstance(node, ast.Subscript) and self.name(node.value).endswith("Mapped"):
            if _floats(node.slice):
                yield "Mapped[float]", "SQLAlchemy reads this column as a float"
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            if _is_int(node.left) and _is_int(node.right):
                yield "int / int", "dividing two ints makes a float"
        elif isinstance(node, ast.Constant | ast.JoinedStr):
            parts = node.values if isinstance(node, ast.JoinedStr) else [node]
            text = "".join(
                str(p.value) if isinstance(p, ast.Constant) and isinstance(p.value, str) else "?"
                for p in parts
            )
            if match := SQL.search(text):
                yield "SQL float", f"{match[0]!r} makes SQL return a float"

    def check_call(self, call: ast.Call) -> Iterator[tuple[str, str]]:
        name = self.name(call.func)
        last = name.rpartition(".")[2]
        options = {keyword.arg: keyword.value for keyword in call.keywords}
        values = [*call.args, *options.values()]
        if last == "Decimal" and any(map(_is_float, call.args)):
            yield name, 'build a Decimal from a string, such as Decimal("0.1")'
        elif last == "get" and call.args and _is_float(call.args[0]):
            yield "float lookup", "a float key never matches the Decimal it looks like"
        elif last == "astype" or "dtype" in options:
            dtypes = [v.value for v in values if isinstance(v, ast.Constant)]
            if any(re.fullmatch(r"float\d*|double|f[248]", str(dtype)) for dtype in dtypes):
                yield last, "a float dtype"
        if last in FROM_SQL and not self.is_false(options.get("coerce_float")):
            yield name, "pass coerce_float=False, or Decimals become floats"
        if last in REDUCTIONS and "." in name and not name.startswith("statistics."):
            yield name, "pandas returns a float for this"
        parser = self.name(options.get("parse_float", call)).rpartition(".")[2]
        reads_json = name in JSON_READERS or (last == "json" and "." in name)
        if reads_json and parser != "Decimal":
            yield name, "pass parse_float=Decimal, or JSON numbers become floats"
        if self.is_false(options.get("asdecimal")):
            yield "asdecimal", "asdecimal=False returns floats"

    @staticmethod
    def is_false(node: ast.AST | None) -> bool:
        return isinstance(node, ast.Constant) and node.value is False


def scan(source: str) -> list[Finding]:
    return sorted(set(_Scan(ast.parse(source)).findings()))


def money_zone_files(root: Path) -> Iterator[Path]:
    """Every Python file in a top-level folder, except the web app, tests and the float zones."""
    for folder in sorted(root.iterdir()):
        if folder.is_dir() and folder.name != "web" and not folder.name.startswith("."):
            for path in sorted(folder.rglob("*.py")):
                relative = path.relative_to(root)
                if "tests" not in relative.parts and not str(relative).startswith(FLOAT_ZONES):
                    yield relative


def main(root: Path = ROOT, allowed: Mapping[tuple[str, str], str] = ALLOWED) -> int:
    problems, used, files = [], set(), 0
    for path in money_zone_files(root):
        files += 1
        for line, name, message in scan((root / path).read_text(encoding="utf-8")):
            if (str(path), name) in allowed:
                used.add((str(path), name))
            else:
                problems.append(f"{path}:{line}: {name}: {message} (ADR-0010)")
    problems += [
        f"{path}: unused allowlist entry for {name}" for path, name in allowed.keys() - used
    ]
    if not files:
        problems.append("no Python files found")
    print("\n".join(problems) or f"Float boundary: {files} files, no floats in the money zones")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
