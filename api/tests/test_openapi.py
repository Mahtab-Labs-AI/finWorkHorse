"""The OpenAPI document is the contract the web client is generated from (#44)."""

import importlib
import pkgutil
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

import api.schemas
from api.main import app
from api.schemas.decimals import MoneyStr

STUBS = {
    "/api/v1/performance/summary": "PerformanceSummary",
    "/api/v1/performance/series": "PerformanceSeries",
    "/api/v1/holdings/tree": "HoldingsTree",
    "/api/v1/allocation/history": "AllocationHistory",
    "/api/v1/lots": "LotPage",
    "/api/v1/transactions": "TransactionPage",
}
# The only fields that may be an integer or plain text. Anything else must be a decimal string, a
# date, an id or a fixed set of values, so a money or ratio field can't slip in under a new name.
INTEGERS = {
    *("limit", "missing_mark_count", "stale_mark_count", "xirr_days"),
    *("idle_seconds", "seconds_left"),
}
TEXT = {
    *("currency", "data_sources", "detail", "field", "group_path", "id", "label", "node", "nodes"),
    *("cursor", "dimension", "name", "next_cursor", "occ_symbol", "ticker", "underlying_ticker"),
    *("amr", "csrf_token", "provider", "providers"),
}
FASTAPI_SCHEMAS = {"HTTPValidationError", "ValidationError"}


def _bad(node: dict[str, Any], name: str, path: str) -> Iterator[str]:
    """Yield every place under a JSON schema where a number could get in or out."""
    for child, schema in node.get("properties", {}).items():
        yield from _bad(schema, child, f"{path}.{child}")
    if node.get("additionalProperties") is True:
        yield f"{path}: any extra field"
    nested = [
        part for key in ("anyOf", "oneOf", "allOf", "prefixItems") for part in node.get(key, [])
    ]
    nested += [node[key] for key in ("items", "additionalProperties") if key in node]
    nested += node.get("patternProperties", {}).values()
    for schema in nested:
        if isinstance(schema, dict):
            yield from _bad(schema, name, path)
    if nested or "properties" in node or "$ref" in node:
        return
    kind = node.get("type")
    typed = node.get("format") in {"decimal", "date", "uuid"} or "enum" in node or "const" in node
    if kind == "string":
        allowed = typed or name in TEXT
    else:
        allowed = kind in {"null", "boolean"} or (kind == "integer" and name in INTEGERS)
    if not allowed:
        yield f"{path}: {kind}"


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
                    found += _bad(content["schema"], "detail", path)

    assert found == []


def test_no_number_in_any_schema_model_as_input_or_output() -> None:
    models = _schema_models()

    assert models
    assert [problem for model in models for problem in _bad_in_model(model)] == []


@pytest.mark.parametrize(
    "bad_type",
    [
        *(float, int, Decimal, str, Any, float | None, MoneyStr | float),
        *(list[float], list[str], dict[str, float], tuple[float, float]),
        *(dict, dict[str, Any]),
    ],
)
def test_the_check_catches_a_bad_field(bad_type: Any) -> None:
    bad = type("Bad", (BaseModel,), {"__annotations__": {"basis": bad_type}})

    assert _bad_in_model(bad)


def test_the_check_catches_a_model_that_allows_extra_fields() -> None:
    class Open(BaseModel):
        model_config = ConfigDict(extra="allow")

        cost_total: MoneyStr

    assert _bad_in_model(Open)


def test_the_check_accepts_a_money_string() -> None:
    class Good(BaseModel):
        cost_total: MoneyStr | None

    assert _bad_in_model(Good) == []


@pytest.mark.parametrize(("path", "model"), STUBS.items())
def test_stub_publishes_its_model_and_returns_501(
    signed_in: TestClient, path: str, model: str
) -> None:
    responses = app.openapi()["paths"][path]["get"]["responses"]

    assert responses["200"]["content"]["application/json"]["schema"]["$ref"].endswith(f"/{model}")
    assert "501" in responses
    assert signed_in.get(path).status_code == 501
    assert TestClient(app).get(path).status_code == 401
