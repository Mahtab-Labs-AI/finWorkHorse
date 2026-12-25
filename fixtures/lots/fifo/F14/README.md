# F14: a close never takes more cost than the lot has left

Proves the cost cap (ADR-0010 section 5). Ten shares cost 0.000002 in total, so 3 of them cost
0.000002 x 3 / 10 = 0.0000006, which rounds up to 0.000001. Two such sells use up the whole cost.

- `AAA`: the third sell takes the 0.000000 that is left, and the lot stays open with 1 share and no
  cost. Without the cap, the remaining cost would be -0.000001, which the database refuses.
- `BBB`: the same, then the last share is sold. The closure that empties the lot takes all the cost
  left, 0.000000. Without the cap, it would book a cost of -0.000001.

In both lots, closed cost plus remaining cost is the original 0.000002.
