"""The private folder with Schwab's files."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from api.importers.reader import ImportFileError

# details.csv is our own output (#206)
KNOWN = {"realized.csv", "positions.csv", "average_cost.txt", "ticker_changes.txt", "details.csv"}
# Never names one of the two lists: the output is public, and that a list exists is private.
UNUSABLE = "A file in the folder can't be used. See the guide."


@dataclass(frozen=True, slots=True)
class Exports:
    transactions: list[bytes] = field(repr=False)
    # Never printed: the number in a name could be a date or an account number
    names: list[str] = field(repr=False)
    realized: bytes | None = field(repr=False)
    positions: bytes = field(repr=False)
    average_cost: bytes = field(repr=False)  # Empty without a list
    ticker_changes: bytes = field(repr=False)  # The same


def read_folder(name: str) -> Exports:
    folder = Path(name).resolve()
    if any((each / ".git").exists(follow_symlinks=False) for each in (folder, *folder.parents)):
        raise ImportFileError("The folder is inside a git repo or worktree. Move it out.")
    if not folder.is_dir():
        raise ImportFileError("There is no such folder.")
    transactions: dict[tuple[int, str], Path] = {}
    for path in sorted(folder.iterdir()):  # A file that would be missed silently is refused
        name = path.name.lower()
        if match := re.fullmatch(r"transactions(?:-([0-9]+))?\.csv", path.name):
            transactions[int(match[1] or 0), path.name] = path
        elif path.name in KNOWN or name.startswith("."):
            continue
        elif name.startswith("transactions"):
            raise ImportFileError(
                "Name the transactions files transactions.csv, or transactions-1.csv and so on."
            )
        elif name.startswith(("realized", "positions")):
            raise ImportFileError("Only one realized.csv and one positions.csv can be read.")
        else:
            raise ImportFileError(
                "The folder has a file or folder that the program doesn't use. "
                "Rename it or move it out."
            )
    if not transactions:
        raise ImportFileError("The folder has no transactions.csv.")
    realized = folder / "realized.csv"
    return Exports(
        transactions=[_read(path) for _, path in sorted(transactions.items())],
        names=[name for _, name in sorted(transactions)],
        realized=_read(realized) if realized.exists(follow_symlinks=False) else None,
        positions=_read(folder / "positions.csv"),
        average_cost=_read_list(folder / "average_cost.txt"),
        ticker_changes=_read_list(folder / "ticker_changes.txt"),
    )


def _read_list(path: Path) -> bytes:
    return _read(path) if path.exists(follow_symlinks=False) else b""


def _read(path: Path) -> bytes:
    if not path.exists(follow_symlinks=False):
        raise ImportFileError(f"The folder has no {path.name}.")
    if path.is_symlink() or not path.is_file():  # A link could lead into a repo
        raise ImportFileError(UNUSABLE)
    return path.read_bytes()
