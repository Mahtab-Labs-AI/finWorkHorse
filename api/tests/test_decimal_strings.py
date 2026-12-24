"""Money, prices, quantities, ratios and FX rates cross the API only as strings (ADR-0010)."""

import json
from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from api.schemas.decimals import FxRateStr, MoneyStr, PriceStr, QtyStr, RatioStr

# type, whole digits, decimal places: the NUMERIC precision in ADR-0010 section 2
TYPES = [
    pytest.param(MoneyStr, 14, 6, id="MoneyStr"),
    pytest.param(PriceStr, 12, 8, id="PriceStr"),
    pytest.param(QtyStr, 12, 8, id="QtyStr"),
    pytest.param(RatioStr, 10, 10, id="RatioStr"),
    pytest.param(FxRateStr, 12, 12, id="FxRateStr"),
]


def test_money_accepts_a_string_and_keeps_it_exact() -> None:
    assert TypeAdapter(MoneyStr).validate_json('"1.500000"') == Decimal("1.500000")


@pytest.mark.parametrize(("kind", "whole", "places"), TYPES)
def test_output_is_a_full_scale_string(kind: Any, whole: int, places: int) -> None:
    adapter = TypeAdapter(kind)
    largest = "9" * whole + "." + "9" * places

    assert json.loads(adapter.dump_json(adapter.validate_json('"-1.5"'))) == "-1.5".ljust(
        places + 3, "0"
    )
    assert json.loads(adapter.dump_json(adapter.validate_python(Decimal(largest)))) == largest
    assert json.loads(adapter.dump_json(Decimal("-0"))) == "0." + "0" * places


@pytest.mark.parametrize(("kind", "whole", "places"), TYPES)
def test_rejects_everything_but_plain_decimal_strings(kind: Any, whole: int, places: int) -> None:
    adapter = TypeAdapter(kind)
    too_precise = "0." + "0" * places + "1"
    too_large = "1" + "0" * whole
    bad_text = ["", " 1", "1\n", "1e3", "1_000", "1,000", "+1", ".5", "1.", "NaN", "Infinity", "٣"]

    bad_json: list[Any] = [1.5, 1, True, None, too_precise, too_large, *bad_text]
    bad_python: list[Any] = [1.5, 1, True, *map(Decimal, ["NaN", too_precise, too_large])]

    for value in bad_json:
        with pytest.raises(ValidationError):
            adapter.validate_json(json.dumps(value))
    for value in bad_python:
        with pytest.raises(ValidationError):
            adapter.validate_python(value)
