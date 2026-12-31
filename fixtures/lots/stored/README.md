# Golden files from stored transactions

Hand-computed, synthetic cases that start from transactions as the database keeps them and end in the
rows to save (#196). They check `api/lots/stored.py`; the lot rules themselves are in
[fifo](../fifo/README.md). Run them with `make golden`. A golden file changes only with a reason in its
case README and the PR.

- `qty` and `amount` are signed as stored: a buy is `10` and `-100.00`, a sale `-10` and `100.00`.
- The cases in [splits](../splits/README.md) and [changes](../changes/README.md) with a usable split have
  one more column, `qty_before`. Without the column, it is null.
- Cases with options have one more column, `option_right`: `P` for a put, `C` for a call. The option's
  underlying is a stock.
- An empty cell is null. `trade_date` and `seq` are unique together, as in the database.
- Row order in the expected files has no meaning.
