"""The only place Decimal becomes float, and float becomes a Ratio (ADR-0010 section 4).

Only the float zones may import this module; the import contract in pyproject.toml enforces it.
"""

import math
from collections.abc import Sequence
from decimal import Decimal

import numpy as np
from numpy.typing import NDArray

from analytics.money import Ratio, quantize

# Ratios are stored as NUMERIC(20,10), which leaves 10 integer digits.
_RATIO_LIMIT = 1e10


def to_float(value: Decimal) -> float:
    return float(value)


def to_float_array(values: Sequence[Decimal]) -> NDArray[np.float64]:
    return np.array([float(value) for value in values], dtype=np.float64)


def ratio_from_float(x: float, places: int = 10) -> Ratio | None:
    """A rounded Ratio, or None (a data gap) if x is NaN, infinite or too large to store."""
    if not math.isfinite(x) or abs(x) >= _RATIO_LIMIT:
        return None
    # Through the shortest repr: Decimal(x) would raise under the FloatOperation trap.
    return Ratio(quantize(Decimal(repr(float(x))), places))
