# Row hash golden files

Made-up Schwab files, and the hash of each row (`api/importers/row_hash.py`, #51). No row, amount or
company comes from a real account.

**The hashes can never change once a user has saved an import.** The app would no longer recognise
the saved rows, and the next file would add them all again. A new rule gets a new version, and its own
cases here.

- `input.csv` is the file.
- `hashes.tsv` has each row's lines, its hash, and the text that the hash is made from. The text was
  written by hand. To check a hash: `printf %s '<text>' | sha256sum`. A row without a readable date, or
  with the wrong number of columns, has none.

| Case | Covers |
| --- | --- |
| H01 | An option, a split's two lines, an "as of" row, two equal rows, a class share, cash, a letter outside ASCII, a quantity that can't be read, a wrong date, a wrong number of columns |
| H02 | Four rows of H01 written another way: the same hashes |
| H03 | The split of H01 on a day with another split, so that its lines can't be paired. H01's hash of the split is made from the two hashes here |
