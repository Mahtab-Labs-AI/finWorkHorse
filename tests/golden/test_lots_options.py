"""Long and short option lots (#62). See fixtures/lots/options/README.md."""

from pathlib import Path

import pytest

from tests.golden import test_lots_stored as stored

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "options"
CASES = ["OP01", "OP07", "OP13", "OP14", "OP15", "OP16", "OP17", "OP18", "OP19", "OP20", "OP21"]


@pytest.mark.parametrize("case", CASES)
def test_options_golden(case: str) -> None:
    stored.test_stored_golden(case, FIXTURES)
