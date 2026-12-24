# F10: F04 with fees on both sides

Proves fee allocation across lots. The numbers are the F10 table in ADR-0010.
Buy fee: 50 x 12 + 1.00 = 601.00. The sell price is 15.01, not F04's 15.00, because the net of
1800.01 must be after a fee: 120 x 15.01 - 1.19 = 1800.01. `t1` gets 1800.01 x 100 / 120 =
1500.008333 and `t2`, the last lot matched, takes the remainder, 300.001667.
Rounding each lot on its own gives the same two numbers, so this case doesn't prove the remainder
rule for proceeds. That needs a sell across three lots, such as 100.00 over 3 x 1 share.
