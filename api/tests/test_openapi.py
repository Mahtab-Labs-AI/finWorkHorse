"""The OpenAPI document is the contract the web client is generated from (#44)."""

import importlib
import pkgutil
import re
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

import api.schemas
from api.main import app
from api.schemas.decimals import MoneyStr

STUBS = {
    "/api/v1/performance/summary": "PerformanceSummary",
    "/api/v1/performance/series": "PerformanceSeries",
}
INTEGERS = {"missing_mark_count", "stale_mark_count"}
# A field with one of these words in its name holds money, a price, a quantity, a rate or a ratio.
DECIMAL_WORDS = re.compile(
    r"(^|_)(amount|change|contributions|cost|drawdown|fees?|income|index|multiplier|pnl|price"
    r"|proceeds|qty|quantity|rate|ratio|return|strike|twr|value|weight|xirr)(_|$)"
)
FASTAPI_SCHEMAS = {"HTTPValidationError", "ValidationError"}


def _bad(node: dict[str, Any], name: str, path: str) -> Iterator[str]:
    """Yield every place under a JSON schema where a number could get in or out."""
    for child, schema in node.get("properties", {}).items():
        yield from _bad(schema, child, f"{path}.{child}")
    nested = [*node.get("anyOf", []), *node.get("oneOf", []), *node.get("allOf", [])]
    nested += [node[key] for key in ("items", "additionalProperties") if key in node]
    for schema in nested:
        if isinstance(schema, dict):
            yield from _bad(schema, name, path)
    if nested or "properties" in node or "$ref" in node:
        return
    kind = node.get("type")
    needs_decimal = DECIMAL_WORDS.search(name) and not name.endswith(("_date", "_count"))
    if kind is None or kind == "number" or (kind == "integer" and name not in INTEGERS):
        yield f"{path}: {kind}"
    elif needs_decimal and kind != "null" and node.get("format") != "decimal":
        yield f"{path}: plain {kind}"


def _bad_in_model(model: type[BaseModel]) -> list[str]:
    found: list[str] = []
    for mode in ("validation", "serialization"):
        schema = model.model_json_schema(mode=mode)
        for name, part in {model.__name__: schema, **schema.get("$defs", {})}.items():
            found += _bad(part, "", f"{mode} {name}")
    return found


def _schema_models() -> list[type[BaseModel]]:
    modules = [
        importlib.import_module(f"api.schemas.{module.name}")
        for module in pkgutil.iter_modules(api.schemas.__path__)
    ]
    return [
        item
        for module in modules
        for item in vars(module).values()
        if isinstance(item, type) and issubclass(item, BaseModel) and item is not BaseModel
    ]


def test_no_number_in_the_openapi_document() -> None:
    document = app.openapi()
    found: list[str] = []
    for name, schema in document["components"]["schemas"].items():
        if name not in FASTAPI_SCHEMAS:
            found += _bad(schema, "", name)
    for path, operations in document["paths"].items():
        for operation in operations.values():
            for parameter in operation.get("parameters", []):
                found += _bad(parameter["schema"], parameter["name"], path)
            for body in [operation.get("requestBody", {}), *operation["responses"].values()]:
                for content in body.get("content", {}).values():
                    found += _bad(content["schema"], "", path)

    assert found == []


def test_no_number_in_any_schema_model_as_input_or_output() -> None:
    models = _schema_models()

    assert models
    assert [problem for model in models for problem in _bad_in_model(model)] == []


@pytest.mark.parametrize(
    "bad_type",
    [float, int, Decimal, str, Any, float | None, list[float], dict[str, float], MoneyStr | float],
)
def test_the_check_catches_a_bad_money_field(bad_type: Any) -> None:
    bad = type("Bad", (BaseModel,), {"__annotations__": {"cost_total": bad_type}})

    assert _bad_in_model(bad)


def test_the_check_accepts_a_money_string() -> None:
    class Good(BaseModel):
        cost_total: MoneyStr | None

    assert _bad_in_model(Good) == []


@pytest.mark.parametrize(("path", "model"), STUBS.items())
def test_stub_publishes_its_model_and_returns_501(path: str, model: str) -> None:
    responses = app.openapi()["paths"][path]["get"]["responses"]

    assert responses["200"]["content"]["application/json"]["schema"]["$ref"].endswith(f"/{model}")
    assert "501" in responses
    assert TestClient(app).get(path).status_code == 501
