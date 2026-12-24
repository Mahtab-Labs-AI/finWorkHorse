"""Decimal values that cross the API only as strings (ADR-0010 section 4 rule 7).

A JSON number loses digits in JavaScript, so these types refuse one on input and never publish one.
Too many digits is an error, not silent rounding: quantize a computed value before building a model.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

from pydantic import GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic_core import CoreSchema, core_schema


@dataclass(frozen=True)
class DecimalString:
    """Reads a plain decimal string, or a Decimal from Python code, and writes a full-scale one."""

    whole: int
    places: int

    @property
    def pattern(self) -> str:
        return rf"^-?[0-9]{{1,{self.whole}}}(\.[0-9]{{1,{self.places}}})?$"

    def _check(self, value: Any) -> Any:
        if isinstance(value, Decimal):
            return value
        if isinstance(value, str) and re.fullmatch(self.pattern.strip("^$"), value):
            return value
        raise ValueError(
            f"must be a decimal string with at most {self.whole} whole digits"
            f" and {self.places} decimal places, such as '1.5'"
        )

    def _write(self, value: Decimal) -> str:
        return f"{value if value else Decimal(0):.{self.places}f}"

    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        number = core_schema.decimal_schema(
            max_digits=self.whole + self.places, decimal_places=self.places, allow_inf_nan=False
        )
        writer = core_schema.plain_serializer_function_ser_schema(self._write)
        return core_schema.no_info_before_validator_function(
            self._check, number, serialization=writer
        )

    def __get_pydantic_json_schema__(
        self, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> dict[str, Any]:
        return {"type": "string", "format": "decimal", "pattern": self.pattern}


# Digits match the NUMERIC types in ADR-0010 section 2.
MoneyStr = Annotated[Decimal, DecimalString(14, 6)]
PriceStr = Annotated[Decimal, DecimalString(12, 8)]
QtyStr = Annotated[Decimal, DecimalString(12, 8)]
RatioStr = Annotated[Decimal, DecimalString(10, 10)]
FxRateStr = Annotated[Decimal, DecimalString(12, 12)]
