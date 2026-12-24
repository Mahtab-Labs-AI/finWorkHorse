"""A filter that is misread shows one account's label over another's figures, so bad ones fail."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.schemas.common import PortfolioFilters

ID = "0193f3a0-0000-7000-8000-000000000001"


@pytest.mark.parametrize(
    "query",
    [
        f"accounts[]={ID}",
        "form=2024-01-01",
        f"accounts={ID}&account_group={ID}",
        "from=2025-01-01&to=2024-01-01",
    ],
)
def test_bad_filters_are_refused(query: str) -> None:
    assert TestClient(app).get(f"/api/v1/performance/summary?{query}").status_code == 422


def test_filters_can_be_built_in_python_by_field_name() -> None:
    assert PortfolioFilters(from_=date(2024, 1, 1)).from_ == date(2024, 1, 1)
