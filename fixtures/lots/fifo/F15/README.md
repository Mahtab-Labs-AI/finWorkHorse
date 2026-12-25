# F15: a lot never takes more proceeds than are left

Proves the proceeds cap (ADR-0010 section 5). The third lot's share, 2.00 x 0.99999999 / 3, rounds up
to 0.666667 like the first two, but only 0.666666 of the 2.00 is left. Without the cap, the last lot
would get -0.000001 from a sale that brought money in.

- `AAA`: 3 shares sold for 2.00 over lots of 1, 1, 0.99999999 and 0.00000001.
- `BBB`: the same lots, but 6 shares sold for 4.00. The 3 shares held get 4.00 x 3 / 6 = 2.00, so the
  cap works on the matched share, not on the full net amount. The other 3 are flagged.

The tiny lots cost 0.01, as if the broker charged at least a cent.
