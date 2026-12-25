"""tools/check_float_boundary.py catches a bad example of each rule (ADR-0010 section 10)."""

import subprocess
from pathlib import Path

import pytest

from tools.check_float_boundary import main, scan

ROOT = Path(__file__).parents[1]

# (bad code, the same thing done right)
RULES = [
    ("float(x)", "str(x)"),
    ("list(map(float, xs))", "isinstance(x, float)"),
    ("CONVERTERS = {'amount': float}", "CONVERTERS = {'amount': Decimal}"),
    ("import builtins\nbuiltins.float(x)", "import builtins\nbuiltins.int(x)"),
    ("x.__float__()", "x.__int__()"),
    ("p: Mapped[float | None]", "p: Mapped[Decimal | None]"),
    ("response.json()", "response.json(parse_float=Decimal)"),
    ("import json\njson.JSONDecoder()", "import json\njson.JSONDecoder(parse_float=Decimal)"),
    ("import statistics as s\ns.fmean(xs)", "import statistics as s\ns.stdev(xs)"),
    ("isinstance(float(x), int)", "isinstance(x, (int, float))"),
    ("f(kind=float)", "def f(x: float, *y: list[float]) -> float | None: ..."),
    ("from decimal import Decimal\nDecimal(0.1)", "from decimal import Decimal\nDecimal('0.1')"),
    ("import decimal as d\nd.Decimal(-0.1)", "import decimal as d\nd.Decimal(-1)"),
    ("Decimal.from_float(x)", "Decimal.from_tuple(x)"),
    ("import math as m\nm.sqrt(x)", "import math as m\nm.gcd(4, 6)"),
    ("from math import floor\nfloor(x)", "from math import isqrt\nisqrt(4)"),
    ("column.astype('float64')", "column.astype('string')"),
    ("import numpy as np\nnp.float64", "import numpy as np\nnp.int64"),
    ("x == 0.1", "x == 1"),
    ("0.5 != x", "x < 0.5"),
    ("x in (1, 0.5)", "x in (1, 2)"),
    ("rates[0.1]", "rates['0.1']"),
    ("rates.get(0.1)", "sleep(0.1)"),
    ("import pandas as pd\npd.read_sql(q, c)", "pd.read_sql(q, c, coerce_float=False)"),
    ("pd.DataFrame.from_records(r)", "pd.DataFrame.from_records(r, coerce_float=False)"),
    ("frame['pnl'].mean()", "import statistics\nstatistics.mean(xs)"),
    ("frame.std()", "frame.sum()"),
    ("import json\njson.loads(x)", "import json\njson.loads(x, parse_float=Decimal)"),
    ("from json import load\nload(x, parse_float=str)", "import json\njson.dumps(x)"),
    ("Numeric(20, 6, asdecimal=False)", "Numeric(20, 6, asdecimal=True)"),
    ("len(xs) / 2", "Decimal(len(xs)) / 2"),
    ("text('SELECT ln(amount)')", "text('SELECT max(amount)')"),
    ("sql = 'percentile_cont (0.5) WITHIN GROUP'", "'''Docstring: exp(x) and power(x, 2).'''"),
    ("sql = 'SELECT amount::float8'", "sql = 'SELECT amount::numeric'"),
    ("sql = f'SELECT {column}::double precision'", "sql = f'SELECT {column}::text'"),
    ("sql = f'CAST({column} AS DOUBLE PRECISION)'", "sql = f'CAST({column} AS numeric(20, 6))'"),
    ("from sqlalchemy import func\nfunc.power(x, 2)", "from sqlalchemy import func\nfunc.sum(x)"),
    ("import sqlalchemy as sa\nsa.cast(x, sa.Float)", "import sqlalchemy as sa\nsa.Numeric(20, 6)"),
    ("p: Annotated[Decimal, BeforeValidator(float)]", "p: Annotated[float, Field(gt=0)]"),
    (
        "def f(x: Annotated[str, V(lambda v: float(v))]): ...",
        "def f(x: Callable[[float], int]): ...",
    ),
    ("import json\nmap(json.loads, xs)", "import json\npartial(json.loads, parse_float=Decimal)"),
    ("context.create_decimal_from_float(x)", "context.create_decimal(x)"),
    ("text('SELECT float8(amount)')", "text('SELECT round(amount)')"),
    ("FEES = {0.1: 'low'}", "FEES = {'low': 0.1, **OTHER}"),
    ("rates.pop(0.1)", "rates.pop('0.1')"),
    ("rates.setdefault(0.1, x)", "rates.setdefault('0.1', x)"),
    ("-1 / 2", "-x / 2"),
    ("(len(xs) + 1) / 2", "(len(xs) + 1) // 2"),
    ("frame.astype({'amount': 'float64'})", "frame.astype({'float64': 'string'})"),
    ("read(f, dtype={'amount': 'float64'})", "read(f, dtype={'amount': 'string'})"),
    ("Decimal(value=0.1)", "Decimal(value='0.1')"),
    ("text('SELECT exp(rate)')", "Field(description='Buying power (cash plus margin)')"),
    ("sql = 'SELECT pow(x, 2)'", "raise ValueError('token exp (expiry) is in the past')"),
    ('sql = "CAST(x\\n AS real)"', 'sql = "CAST(x\\n AS numeric)"'),
    ("sql = 'SELECT float4(x)'", "sql = 'SELECT float_count'"),
    ("case = float()", "match x:\n    case float():\n        raise TypeError"),
    ("CONVERT = float", "type Seconds = float"),
    ("Decimal(raw or 0.0)", "Decimal(raw or '0')"),
    ("x == (0.1 if y else 1)", "x == (1 if y else 2)"),
    ("Decimal(1.0 * 2)", "Decimal(1 * 2)"),
    ("x not in [0.5]", "x not in [5]"),
    ("int(x) / 2", "int(x) // 2"),
    ("import json\njson.loads(x)", "from .json import loads\nloads(x)"),
    ("import pandas as pd\npd.read_sql_query(q, c)", "pd.read_sql_query(q, c, coerce_float=False)"),
    ("frame.median()", "frame.max()"),
    (
        "from sqlalchemy.dialects import postgresql as pg\npg.DOUBLE_PRECISION()",
        "from sqlalchemy.dialects import postgresql as pg\npg.JSONB()",
    ),
    ("import sqlalchemy as sa\nsa.REAL", "import sqlalchemy as sa\nsa.BigInteger"),
]


@pytest.mark.parametrize(("bad", "good"), RULES, ids=[bad.splitlines()[-1] for bad, _ in RULES])
def test_each_rule(bad: str, good: str) -> None:
    assert [line for line, _, _ in scan(bad)] == [bad.count("\n") + 1]
    assert scan(good) == []


def write(root: Path, path: str, source: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(source)


def test_a_planted_file_fails_in_any_folder_but_a_float_zone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for path in ("numeric.py", "returns/xirr.py", "risk/ratios.py", "tests/test_numeric.py"):
        write(tmp_path, f"analytics/{path}", "float(x)\n")
    for path in ("web/node_modules/tool.py", ".venv/lib.py"):
        write(tmp_path, path, "float(x)\n")
    write(tmp_path, "analytics/money.py", "")
    assert main(tmp_path, {}) == 0

    for path in ("analytics/returns/twr.py", "analytics/lots/risk/x.py", "brand_new/numeric.py"):
        write(tmp_path, path, "\nfloat(x)\n")
    capsys.readouterr()
    assert main(tmp_path, {}) == 1
    assert [line.split(": ")[0] for line in capsys.readouterr().out.splitlines()] == [
        "analytics/lots/risk/x.py:2",
        "analytics/returns/twr.py:2",
        "brand_new/numeric.py:2",
    ]


def test_an_allowed_use_passes_and_an_unused_entry_fails(tmp_path: Path) -> None:
    allowed = {("api/keys.py", "json.load"): "no amounts"}
    write(tmp_path, "api/keys.py", "import json\njson.load(x)\n")
    assert main(tmp_path, allowed) == 0
    write(tmp_path, "api/keys.py", "import json\njson.load(x)\nfloat(x)\n")
    assert main(tmp_path, allowed) == 1
    write(tmp_path, "api/keys.py", "")
    assert main(tmp_path, allowed) == 1


def test_a_byte_order_mark_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "bom.py").write_bytes(b"\xef\xbb\xbfx = 1\n")
    assert main(tmp_path, {}) == 0


def test_the_advice_for_a_json_method_can_be_followed() -> None:
    [(_, _, message)] = scan("request.json()")  # Starlette's takes no parse_float
    assert "json.loads(body, parse_float=Decimal)" in message


def test_an_empty_tree_fails(tmp_path: Path) -> None:
    assert main(tmp_path, {}) == 1


def test_make_lint_runs_the_scan_and_the_repo_passes() -> None:
    assert main() == 0
    command = ["make", "--dry-run", "lint-python"]
    recipe = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "tools.check_float_boundary" in recipe
