"""Smoke test: the Python packages import, and analytics stays pure (AGENTS.md rule 7)."""

import importlib
import sys

# Top-level modules that analytics must never pull in: web, database and network libraries.
FORBIDDEN_IN_ANALYTICS = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "alembic",
    "httpx",
    "requests",
    "aiohttp",
    "urllib3",
    "arq",
    "redis",
    "psycopg",
)


def test_packages_import_and_analytics_is_pure() -> None:
    for name in FORBIDDEN_IN_ANALYTICS:
        sys.modules.pop(name, None)

    analytics = importlib.import_module("analytics")

    loaded = sorted(name for name in FORBIDDEN_IN_ANALYTICS if name in sys.modules)
    assert loaded == [], f"importing analytics loaded {loaded}"
    # A bare folder imports as a namespace package with no __file__; require a real package.
    assert analytics.__file__ is not None

    for name in ("api", "workers"):
        assert importlib.import_module(name).__file__ is not None
