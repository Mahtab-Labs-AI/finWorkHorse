# L02: the order within a trade date

Proves ADR-0010 section 6. Every trade of Jan 2 has an execution time, so `t2` (15:00) comes before
`t1` (20:00) although its `seq` is higher. On Jan 3 `t4` has no time, so `seq` orders the whole date:
`t3`, then `t4`.

- `t5` sells 15 for 180.00: 10 of `t2` (120.00) and 5 of `t1` (60.00).
- `t6` sells 10 for 130.00: the last 5 of `t1` and 5 of `t3`, 65.00 each.
