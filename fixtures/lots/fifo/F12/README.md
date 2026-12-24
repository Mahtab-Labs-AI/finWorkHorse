# F12: two symbols in one account

Proves that a sell matches only lots of its own symbol. AAA has the oldest lot when BBB is sold, so
an engine that ignores `symbol` closes `t1` with the BBB sell and fails. The AAA sell then spans
both AAA lots (1800 x 100 / 120 = 1500) and skips the BBB lot between them.
