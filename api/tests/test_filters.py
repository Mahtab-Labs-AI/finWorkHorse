"""A filter that is misread shows one account's label over another's figures, so bad ones fail."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.schemas.common import PortfolioFilters

ID = "0193f3a0-0000-7000-8000-000000000001"
OTHER_ID = "0193f3a0-0000-7000-8000-000000000002"


@pytest.mark.parametrize(
    "query",
    [
        f"accounts[]={ID}",
        "form=2024-01-01",
        f"accounts={ID}&account_group={ID}",
        "from=2025-01-01&to=2024-01-01",
        f"account_group={ID}&account_group={OTHER_ID}",
        "from=2024-01-01&from=2025-01-01",
    ],
)
def test_bad_filters_are_refused(signed_in: TestClient, query: str) -> None:
    assert signed_in.get(f"/api/v1/performance/summary?{query}").status_code == 422


def test_node_and_nodes_together_are_refused(signed_in: TestClient) -> None:
    assert signed_in.get("/api/v1/performance/series?node=x&nodes=a").status_code == 422


@pytest.mark.parametrize(
    "query",
    [
        "allocation/history?interval=yearly",
        "lots?limit=0",
        "transactions?limit=501",
        "transactions?cursor=a&cursor=b",
    ],
)
def test_bad_list_and_interval_parameters_are_refused(signed_in: TestClient, query: str) -> None:
    assert signed_in.get(f"/api/v1/{query}").status_code == 422


@pytest.mark.parametrize(
    "query",
    [
        "summary?from=2024-01-01&to=2025-01-01",
        f"summary?accounts={ID}&accounts={OTHER_ID}",
        "summary?group_path=asset_class&group_path=sector",
        "series?nodes=a&nodes=b",
        "series?node=x",
    ],
)
def test_good_filters_reach_the_stub(signed_in: TestClient, query: str) -> None:
    assert signed_in.get(f"/api/v1/performance/{query}").status_code == 501


def test_filters_can_be_built_in_python_by_field_name() -> None:
    assert PortfolioFilters(from_=date(2024, 1, 1)).from_ == date(2024, 1, 1)
