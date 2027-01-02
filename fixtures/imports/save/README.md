# Save golden files

Made-up Schwab files, and what the database has after saving them (`api/importers/save.py`, #297).
`make migrations-check` runs them, because they need a database. A golden file changes only with a
reason in the PR.

`expected.json` is worked out by hand. Each list in `orders` names files in the order they are saved,
and every order gives the same result.

- `transactions`: trade date, order within the day, type, the broker's word, ticker, quantity, old
  shares of a split, price, amount, fees, and the reason of a row in review
- `lots`: ticker, opening date, quantity and what is left of it, cost and what is left of it
- `flags`: ticker, reason, type of the row

| Case | Covers |
| --- | --- |
| V01 | Purchases, a sale, a dividend, cash and a split. Two rows in review: an option on no security, and an unknown action on OAK.B, which isn't saved and hides its lots. The split comes before the older dividend of its day. A purchase that is posted a day late comes after the dividend of its day |
| V02 | Two overlapping files in both orders, with two equal purchases of which one file has one. The late purchase of 10 June comes second, also when its file is saved first |
| V03 | An evening export of the purchases only. The sale of noon isn't in it, and stays behind the purchase that it sold |
