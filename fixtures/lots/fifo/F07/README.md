# F07: two buys and a sell on one trade date

Proves that order within a date comes from `seq`, not file order (the rows are listed newest first),
and that a sell never matches a later buy on the same day. The sell is larger than the first buy on
purpose: an engine that handles all buys before sells would close part of `t3` and fail.
Matched proceeds: 1500 x 60 / 100 = 900. The other 40 shares are flagged.
