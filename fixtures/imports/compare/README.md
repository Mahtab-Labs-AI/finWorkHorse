# Compare golden files

Two made-up Schwab files, and what the app says about the second one when the first is saved
(`api/importers/compare.py`, #51), and the other way round. No row, amount or company comes from a real
account. A golden file changes only with a reason in the PR.

`expected.json` names each row of the file by its first line:

- `new` and `known`: added, or already saved.
- `questions`: kind, the saved name, the new name, and the rows that it is about. The user must answer
  before anything is saved.
- `missing`: how many saved rows of the file's dates aren't in it.
- `stops`: lines that can't be saved at all, so that the whole file is refused.

| Case | Covers |
| --- | --- |
| C01 | A file from noon and one from the evening: an equal purchase and the same purchase of another company are new |
| C02 | "Cash Dividend" is now "Qualified Dividend", also where the file has both |
| C03 | Another ticker, and another posted date. The purchase that is in both files is no question |
| C04 | A split. In the second file its two lines can't be paired, because of another split |
| C05 | The user matches "Bought" to "Buy" (`words.json`, for the second file). The two purchases are equal |
| C06 | An option, and a security number that differs: the app doesn't save it, so it can't say what differs. A wrong date, a wrong amount and a wrong number of columns |
