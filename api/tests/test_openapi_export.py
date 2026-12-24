"""The contract file the web client is generated from matches the app (#47)."""

from pathlib import Path

import pytest

from api import openapi


def test_the_committed_contract_is_current() -> None:
    assert openapi.PATH.read_text() == openapi.render(), "Run `make openapi` and commit the result"


def test_main_writes_the_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openapi, "PATH", tmp_path / "openapi.json")
    openapi.main()
    assert openapi.PATH.read_text() == openapi.render()
