"""Money types, rounding, allocation and the pinned decimal context (ADR-0010 sections 3 to 5)."""

import csv
import decimal
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path

import pytest

from analytics import money
from analytics.money import Money, Qty, Ratio, allocate, install_context

GOLDEN = Path(__file__).parents[2] / "fixtures" / "golden" / "money" / "allocation.csv"
ROWS = list(csv.DictReader(GOLDEN.read_text().splitlines()))


@pytest.fixture
def pinned_context() -> Iterator[None]:
    """install_context(), undone afterwards: DefaultContext is shared by the whole process."""
    default, names = decimal.DefaultContext, ("prec", "rounding", "traps")
    original = default.copy()  # kept alive: its traps mapping is a view into it
    saved = {name: getattr(original, name) for name in names}
    with decimal.localcontext():
        install_context()
        yield
    for name, value in saved.items():
        setattr(default, name, value)


@pytest.mark.parametrize("row", ROWS, ids=lambda row: f"{row['case']}-{row['lots']}")
def test_allocation_golden(row: dict[str, str]) -> None:
    total, whole = Money(Decimal(row["total"])), Qty(Decimal(row["whole"]))
    qtys = [Qty(Decimal(q)) for q in row["qtys"].split()]
    pieces = allocate(total, qtys, whole)
    assert [str(piece) for piece in pieces] == row["expected"].split()
    if sum(qtys) == whole:
        assert sum(pieces) == total


@pytest.mark.parametrize(
    ("qtys", "whole"),
    [(["0"], "1"), (["-1"], "1"), (["1", "1"], "1.5"), ([], "0"), (["1"], "Infinity")],
)
def test_allocate_rejects_bad_quantities(qtys: list[str], whole: str) -> None:
    with pytest.raises(ValueError):
        allocate(Money(Decimal(1)), [Qty(Decimal(q)) for q in qtys], Qty(Decimal(whole)))


@pytest.mark.parametrize(
    ("quantize", "places"),
    [
        (money.quantize_money, 6),
        (money.quantize_price, 8),
        (money.quantize_qty, 8),
        (money.quantize_ratio, 10),
        (money.quantize_fx_rate, 12),
    ],
)
def test_quantize_scales_and_half_even_ties(
    quantize: Callable[[Decimal], Decimal | Ratio], places: int
) -> None:
    zeros = "0" * (places - 1)
    # Ties go to the even digit; a wide integer part must not hit the precision limit.
    for given, expected in [("1.{}25", "1.{}2"), ("1.{}35", "1.{}4"), ("-1.{}25", "-1.{}2")]:
        result = quantize(Decimal(given.format(zeros)))
        assert str(getattr(result, "value", result)) == expected.format(zeros)
    wide = quantize(Decimal("9" * 20))
    assert str(getattr(wide, "value", wide)) == "9" * 20 + "." + "0" * places


@pytest.mark.parametrize("bad", ["NaN", "Infinity"])
def test_non_finite_money_is_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        money.quantize_money(Decimal(bad))
    with pytest.raises(ValueError):
        allocate(Money(Decimal(bad)), [Qty(Decimal(1))], Qty(Decimal(2)))


def test_money_plus_ratio_is_a_type_error() -> None:
    amount, ratio = Money(Decimal("100")), Ratio(Decimal("0.1"))
    # mypy strict reports unused ignores, so each one also proves the line is a type error.
    with pytest.raises(TypeError):
        _ = amount + ratio  # type: ignore[operator]
    with pytest.raises(TypeError):
        _ = ratio + amount  # type: ignore[operator]
    with pytest.raises(TypeError):
        _ = amount * ratio  # type: ignore[operator]


def test_ratio_arithmetic_apply_and_frozen() -> None:
    a, b = Ratio(Decimal("0.5")), Ratio(Decimal("0.25"))
    assert (a + b, a - b, a * b, a / b, -a) == tuple(
        Ratio(Decimal(x)) for x in ("0.75", "0.25", "0.125", "2", "-0.5")
    )
    assert b < a and max(a, b) == a
    assert a.apply(Money(Decimal("10.01"))) == Decimal("5.005")
    with pytest.raises(FrozenInstanceError):
        a.value = Decimal(1)  # type: ignore[misc]


def test_ratio_is_not_a_decimal_and_rejects_bad_values() -> None:
    assert not issubclass(Ratio, Decimal)
    with pytest.raises(TypeError):
        Ratio(0.1)  # type: ignore[arg-type]
    for bad in ("NaN", "Infinity"):
        with pytest.raises(ValueError):
            Ratio(Decimal(bad))


@pytest.mark.usefixtures("pinned_context")
def test_install_context_blocks_decimal_from_float() -> None:
    def check() -> tuple[int, str]:
        with pytest.raises(decimal.FloatOperation):
            Decimal(0.1)  # noqa: RUF032
        context = decimal.getcontext()
        return context.prec, context.rounding

    assert check() == (28, decimal.ROUND_HALF_EVEN)
    with ThreadPoolExecutor(1) as pool:  # new threads copy DefaultContext
        assert pool.submit(check).result() == (28, decimal.ROUND_HALF_EVEN)
