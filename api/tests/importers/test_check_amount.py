"""check_amount (FR-44, #52): quantity x price against the broker's amount."""

from decimal import Decimal

import pytest

from api.importers.reader import NeedsReviewError, check_amount


def matches(before_fees: str, qty: str, price: str, multiplier: str = "1") -> bool:
    try:
        check_amount(Decimal(before_fees), Decimal(qty), Decimal(price), Decimal(multiplier))
    except NeedsReviewError as error:
        assert error.reason == "amount_mismatch"
        return False
    return True


@pytest.mark.parametrize(
    ("before_fees", "expected"),
    [("-20.01", True), ("-20.010001", False), ("-19.99", True), ("-19.989999", False)],
)
def test_one_cent_is_allowed_and_more_is_not(before_fees: str, expected: bool) -> None:
    assert matches(before_fees, "2", "10") is expected


def test_half_a_cent_rounds_away_from_zero() -> None:
    assert matches("-10.14", "1", "10.125")
    assert matches("10.14", "-1", "10.125")
    assert not matches("-10.11", "1", "10.125")


def test_the_direction_must_match() -> None:
    assert not matches("20", "2", "10")
    assert not matches("-20", "-2", "10")


def test_check_amount_uses_the_multiplier() -> None:
    assert matches("600", "-2", "3.00", "100")
    assert not matches("600", "-2", "3.00")


def test_a_large_trade_is_checked_exactly() -> None:
    # The product is 1E-16 under half a cent. Decimal's usual 28 digits would round it up to one.
    qty, price = "10499999.99999999", "10000000.00000001"
    assert matches("-104999999999999.99", qty, price)
    assert not matches("-105000000000000.02", qty, price)
