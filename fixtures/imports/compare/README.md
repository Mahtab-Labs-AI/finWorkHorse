# Compare golden files

Two made-up Schwab files, and what the app says about each when the other is saved
(`api/importers/compare.py`, #51). A golden file changes only with a reason in the PR.

`expected.json` names rows by their first line. `known` are saved already, `stops` can't be saved and
stop the whole file, and `missing` counts the saved rows of the file's dates that aren't in it.

| Case | Covers |
| --- | --- |
| C01 | A file from noon and one from the evening: an equal purchase and the same purchase of another company are new |
| C02 | A split. In the second file its two lines can't be paired, because of another split |
| C03 | The user matches "Bought" to "Buy" before the second file. The two purchases are equal |
| C04 | An option and an unknown action. No amount, a wrong date or amount, a wrong number of columns |
| C05 | Blocked rows with valid dates, a differently spelled payment without an amount, and a short row that looks out of order |
