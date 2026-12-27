"""Money types, rounding and allocation (ADR-0010 sections 3 and 5). Standard library only."""

import decimal
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import NewType

Money = NewType("Money", Decimal)
Price = NewType("Price", Decimal)
Qty = NewType("Qty", Decimal)
FxRate = NewType("FxRate", Decimal)

# Wide enough that a money x quantity product of two NUMERIC(20, x) values is exact.
_WIDE = 60


@dataclass(frozen=True, slots=True, order=True)
class Ratio:
    """A return, rate or statistic. Not a Decimal, so adding it to money is a TypeError."""

    value: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.value, Decimal):
            raise TypeError(f"Ratio needs a Decimal, not {type(self.value).__name__}")
        if not self.value.is_finite():
            raise ValueError("Ratio must be finite; a missing value is None")

    def __add__(self, other: "Ratio") -> "Ratio":
        return Ratio(self.value + other.value) if isinstance(other, Ratio) else NotImplemented

    def __sub__(self, other: "Ratio") -> "Ratio":
        return Ratio(self.value - other.value) if isinstance(other, Ratio) else NotImplemented

    def __mul__(self, other: "Ratio") -> "Ratio":
        return Ratio(self.value * other.value) if isinstance(other, Ratio) else NotImplemented

    def __truediv__(self, other: "Ratio") -> "Ratio":
        return Ratio(self.value / other.value) if isinstance(other, Ratio) else NotImplemented

    def __neg__(self) -> "Ratio":
        return Ratio(-self.value)

    def apply(self, amount: Decimal) -> Decimal:
        """Money x ratio, unrounded, for descriptive figures only: never store it as a balance."""
        return amount * self.value


def quantize(value: Decimal, places: int) -> Decimal:
    """Round half-even to a storage scale, whatever the caller's context is."""
    if not value.is_finite():
        raise ValueError("value must be finite; a missing value is None")
    with decimal.localcontext(prec=_WIDE):
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)


def quantize_money(value: Decimal) -> Money:
    return Money(quantize(value, 6))


def quantize_price(value: Decimal) -> Price:
    return Price(quantize(value, 8))


def quantize_qty(value: Decimal) -> Qty:
    return Qty(quantize(value, 8))


def quantize_fx_rate(value: Decimal) -> FxRate:
    return FxRate(quantize(value, 12))


def quantize_ratio(value: Decimal) -> Ratio:
    return Ratio(quantize(value, 10))


def allocate(total: Money, qtys: Sequence[Qty], whole: Qty) -> list[Money]:
    """Split `total` (at money scale) by quantity, in order: a lot's closes, or a sell's lots.

    Each piece is a share of the original total, so it doesn't depend on the pieces before it. The
    piece that completes `whole` takes the remainder, so a full split sums exactly to `total`.
    Earlier pieces that round up can leave a remainder of the wrong sign, at any total: the lot
    engine caps each piece at what is left (ADR-0010 section 5).
    """
    if not whole.is_finite() or whole <= 0 or any(q <= 0 for q in qtys):
        raise ValueError("quantities must be positive and finite")
    pieces: list[Money] = []
    with decimal.localcontext(prec=_WIDE):
        remainder, left = quantize_money(total), Decimal(whole)
        for q in qtys:
            left -= q
            if left < 0:
                raise ValueError("quantities add up to more than the whole")
            piece = quantize_money(total * q / whole) if left else remainder
            remainder = Money(remainder - piece)
            pieces.append(piece)
    return pieces


def scale_qty(qty: Qty, after: Qty, before: Qty) -> Qty:
    """What `qty` becomes in a split that turns `before` shares into `after`."""
    with decimal.localcontext(prec=_WIDE):
        return quantize_qty(qty * after / before)


def install_context() -> None:
    """Pin decimal's behaviour for this thread and every new one. Call once, at startup."""
    for context in (decimal.DefaultContext, decimal.getcontext()):
        context.prec = 28
        context.rounding = ROUND_HALF_EVEN
        for signal in (decimal.FloatOperation, decimal.InvalidOperation, decimal.DivisionByZero):
            context.traps[signal] = True
