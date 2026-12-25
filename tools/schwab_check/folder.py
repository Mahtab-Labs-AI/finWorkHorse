"""The private folder with Schwab's files."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from api.importers.reader import ImportFileError

# Never names the average cost list: the output is public, and that the list exists is private.
UNUSABLE = "A file in the folder can't be used. See the guide."


@dataclass(frozen=True, slots=True)
class Exports:
    transactions: list[bytes] = field(repr=False)
    realized: bytes = field(repr=False)
    positions: bytes = field(repr=False)
    average_cost: bytes = field(repr=False)  # Empty without a list


def read_folder(name: str) -> Exports:
    folder = Path(name).resolve()
    if any((each / ".git").exists(follow_symlinks=False) for each in (folder, *folder.parents)):
        raise ImportFileError("The folder is inside a git repo or worktree. Move it out.")
    if not folder.is_dir():
        raise ImportFileError("There is no such folder.")
    transactions = []
    for path in sorted(folder.iterdir()):
        if re.fullmatch(r"transactions(-[0-9]+)?\.csv", path.name):
            transactions.append(_read(path))
        elif path.name.lower().startswith("transactions"):  # It would be missed silently
            raise ImportFileError(
                "Name the transactions files transactions.csv, or transactions-1.csv and so on."
            )
        elif path.name.lower().startswith(("realized", "positions")):
            if path.name not in ("realized.csv", "positions.csv"):
                raise ImportFileError("Only one realized.csv and one positions.csv can be read.")
        elif path.name.lower().startswith("average") and path.name != "average_cost.txt":
            raise ImportFileError(UNUSABLE)
    if not transactions:
        raise ImportFileError("The folder has no transactions.csv.")
    average_cost = folder / "average_cost.txt"
    return Exports(
        transactions=transactions,
        realized=_read(folder / "realized.csv"),
        positions=_read(folder / "positions.csv"),
        average_cost=_read(average_cost) if average_cost.exists(follow_symlinks=False) else b"",
    )


def _read(path: Path) -> bytes:
    if not path.exists(follow_symlinks=False):
        raise ImportFileError(f"The folder has no {path.name}.")
    if path.is_symlink() or not path.is_file():  # A link could lead into a repo
        raise ImportFileError(UNUSABLE)
    return path.read_bytes()
