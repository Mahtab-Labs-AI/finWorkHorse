"""What an audit entry may hold (#236). Nothing here needs a database."""

import json
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from api.audit import Value, to_json

ID = UUID("0193f3a0-0000-7000-8000-00000000000a")


@pytest.mark.parametrize(
    ("value", "stored"),
    [
        (Decimal("500.000000"), "500.000000"),
        (Decimal("-0.10"), "-0.10"),
        (Decimal("1E+3"), "1000"),
        (Decimal("0.00000001"), "0.00000001"),
        (None, None),  # Unknown P&L: never zero
        (9_999_999, 9_999_999),
        (True, True),
        (ID, str(ID)),
        (date(2026, 2, 2), "2026-02-02"),
        ("SPECIFIC_ID", "SPECIFIC_ID"),
        ("401k", "401k"),
        (["name", "note"], ["name", "note"]),
    ],
)
def test_what_is_stored(value: Value, stored: object) -> None:
    text = to_json({"field": value})
    assert text is not None
    # parse_float: money that was written as a JSON number would come back as a Decimal
    assert json.loads(text, parse_float=Decimal) == {"field": stored}


def test_nothing_before_or_after_is_not_an_empty_object() -> None:
    assert to_json(None) is None


@pytest.mark.parametrize("value", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_an_amount_must_be_finite(value: str) -> None:
    with pytest.raises(ValueError, match="realized_pnl"):
        to_json({"realized_pnl": Decimal(value)})


@pytest.mark.parametrize("value", [0.1, b"x", {"a": 1}, [1], [["a"]]])
def test_other_types_are_refused(value: Value) -> None:
    with pytest.raises(TypeError, match="realized_pnl"):
        to_json({"realized_pnl": value})


@pytest.mark.parametrize("value", [12345678, 10_000_000, -1])
def test_a_whole_number_must_look_like_a_count(value: int) -> None:
    with pytest.raises(ValueError, match="row_count") as error:
        to_json({"row_count": value})
    assert str(value) not in str(error.value)


PRIVATE = [
    "person@example.test",
    "DIVIDEND PAID XYZ",
    "12345678",
    "X12345678",
    "1234-5678",
    "123",
    "Zoë",
    "",
    "code\n",
    "x" * 41,
    "Zk3_" * 10 + "Zk3",  # As long as our session tokens
]


@pytest.mark.parametrize("text", PRIVATE)
def test_free_text_is_refused_and_not_repeated(text: str) -> None:
    fields: list[dict[str, Value]] = [{"label": text}, {"label": ["name", text]}, {text: 1}]
    for values in fields:
        with pytest.raises(ValueError, match="short code") as error:
            to_json(values)
        assert not text or text not in str(error.value)
