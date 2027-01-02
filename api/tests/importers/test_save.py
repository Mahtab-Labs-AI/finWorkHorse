"""What saving an import does without a database (#297). The rest: owner/test_save_import.py."""

from unittest.mock import MagicMock

from api.importers.save import find_securities
from api.importers.schwab import read_schwab
from api.tests.importers.test_schwab import BUY, changed, file


def test_tickers_are_locked_in_one_order() -> None:
    """Otherwise two imports could each wait for a ticker that the other one has."""
    conn = MagicMock()
    conn.execute.return_value = []
    parsed = read_schwab(
        file(*(changed(BUY, symbol=symbol) for symbol in ("BIRX", "ALDX", "GUMX")))
    )
    find_securities(conn, parsed)
    tickers = [call.args[1]["ticker"] for call in conn.execute.call_args_list]
    assert tickers == ["ALDX", "BIRX", "GUMX"]
