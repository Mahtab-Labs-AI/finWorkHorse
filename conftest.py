"""Every test runs with the pinned decimal context (ADR-0010 section 3)."""

import decimal
from collections.abc import Iterator

import pytest

from analytics.money import install_context


def pytest_configure() -> None:
    install_context()  # before collection, so module-level Decimals are covered too


@pytest.fixture
def unpinned_context() -> Iterator[None]:
    """Let one test build Decimals from floats: for float-zone tests, and tests of the pinning."""
    with decimal.localcontext():
        for context in (decimal.DefaultContext, decimal.getcontext()):
            context.traps[decimal.FloatOperation] = False
        yield
    install_context()
