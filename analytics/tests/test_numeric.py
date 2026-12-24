"""The only doors between Decimal and float (ADR-0010 section 4)."""

import decimal
from decimal import Decimal

import pytest

from analytics.money import Ratio
from analytics.numeric import ratio_from_float, to_float, to_float_array


def test_to_float_and_array() -> None:
    assert to_float(Decimal("0.1")) == 0.1
    array = to_float_array([Decimal("0.1"), Decimal("-2")])
    assert array.dtype == "float64" and array.tolist() == [0.1, -2.0]
    empty = to_float_array([])
    assert empty.dtype == "float64" and empty.shape == (0,)


def test_ratio_from_float_rounds_to_places() -> None:
    with decimal.localcontext() as context:
        context.traps[decimal.FloatOperation] = True
        assert ratio_from_float(1 / 3) == Ratio(Decimal("0.3333333333"))
        assert ratio_from_float(-1 / 3, places=4) == Ratio(Decimal("-0.3333"))
        # NumPy scalars are what the float zones really pass in.
        assert ratio_from_float(to_float_array([Decimal("0.1")])[0]) == Ratio(Decimal("0.1"))


@pytest.mark.parametrize("x", ["nan", "inf", "-inf", "1e10", "9999999999.99999999999", "-1e300"])
def test_ratio_from_float_gaps_are_none(x: str) -> None:
    assert ratio_from_float(float(x)) is None
