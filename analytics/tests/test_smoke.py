"""Smoke test: the Python packages import, and analytics stays pure (AGENTS.md rule 7)."""

import importlib
import subprocess
import sys

# Modules that analytics must never pull in: web, database and network libraries.
FORBIDDEN_IN_ANALYTICS = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "alembic",
    "psycopg",
    "redis",
    "arq",
    "httpx",
    "httpx2",
    "requests",
    "aiohttp",
    "urllib3",
    "socket",
    "urllib.request",
    "http.client",
)


def test_packages_import_and_analytics_is_pure() -> None:
    # A fresh interpreter, so the result doesn't depend on what earlier tests already imported.
    code = (
        "import sys, analytics; "
        f"print(','.join(sorted(m for m in {FORBIDDEN_IN_ANALYTICS!r} if m in sys.modules)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "", f"importing analytics loaded {result.stdout.strip()}"

    # A bare folder imports as a namespace package with no __file__; require real packages.
    for name in ("analytics", "api", "workers"):
        assert importlib.import_module(name).__file__ is not None
