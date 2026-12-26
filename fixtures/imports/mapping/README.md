# Column mapping golden files

Made-up Schwab files whose columns or words changed, read with a mapping (`api/importers/mapping.py`, #50). No
row, amount or company comes from a real account. A golden file changes only with a reason in the PR.

- `input.csv` is the file, and `mapping.json` is what the user confirmed: our column to the file's
  column. `kept.json`, where present, has the label of each new column to keep. Every other column is
  ignored.
- `words.json`, where present, has what the user said about new words: the known word that each one
  replaces, or our type for a new kind of row. `hash_labels.json` then has the `hash_label` of each
  transaction. Without it, they are the same as the labels.
- `old.csv` has the same rows as `input.csv` in the known wording.
- `open.json`, where present, is what the app asks before that: its suggestions and what is missing.
- `transactions.csv` and `review.csv` are as in `fixtures/imports/schwab/`, and `extra.json` has the
  kept text of each transaction. A file that must be stopped has `stop.txt` instead, with the message.

| Case | Covers |
| --- | --- |
| M01 | Columns moved, with a split, an "as of" row and a fee |
| M02 | Action, Fees & Comm and Amount renamed |
| M03 | Two new columns: one ignored, one kept. The money values stay the same |
| M04 | Fees & Comm missing |
| M05 | Price and Amount matched the wrong way round |
| M06 | Quantity and Price matched the wrong way round. Every row passes quantity x price |
| M07 | Fees and Amount matched the wrong way round, in a file with only sells |
| M08 | A short file with a renamed Amount: one bad trade goes to review, and the other three are read |
| M09 | New names for Buy, Sell and a split's two rows, and an unknown word that stays in review. The columns are the known ones |
| M10 | New kinds of rows, in a renamed column: a deposit, a buy, a dividend, a fee and a withdrawal. A withdrawal with the wrong sign goes to review |
| M11 | The same rows in the old and the new wording |
| M13 | Fees & Comm matched to an empty column, while each sell has a fee of one cent |
| M14 | A trade date in a column of its own, which only new code can read |
| M15 | Two accounts in one file |
| M16 | A row in Canadian dollars |
| M17 | A cancelled trade |
| M18 | One account, only US dollars and only completed trades: read as usual |
| M19 | A cancelled trade that shows only in the settlement status |
| M20 | Two accounts that show only in the account type |
| M21 | Two accounts, in a column called Account Description |
| M22 | A cancelled trade, in a column called Trade Settlement Status |
| M23 | A fee in Canadian dollars |
| M24 | One account type, Individual, on every row: read as usual |
| M25 | US dollars spelled out: read as usual |
