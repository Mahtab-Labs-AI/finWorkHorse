# F13: an oversell across several lots

Proves how an oversell splits its proceeds (ADR-0010 section 5). Net: 3 x 33.50 - 0.50 = 100.00.
Two of the three shares are held, so the matched share is 100 x 2 / 3 = 66.666667. `t1` gets
100 x 1 / 3 = 33.333333, computed from the full net, and `t2`, the last lot matched, takes the rest,
33.333334. The third share is flagged.

Splitting the rounded 66.666667 gives 33.333334 and 33.333333, and rounding each lot on its own
loses 0.000001. Both fail.
