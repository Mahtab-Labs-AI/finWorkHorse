# Golden files for option lots

Hand-computed, synthetic cases for long and short option lots (#62), by the rules of
[ADR-0014](../../../docs/adr/0014-short-lots-and-written-options.md). OP01 to OP13 have the numbers of its
table, and later ones continue them. Run them with `make golden`. A golden file changes only with a reason
here and in the PR.

The columns and signs are those of [stored](../stored/README.md). A short lot and its
closures have negative quantities. Its cost is minus what the sale brought in, so it is positive if the
fees were higher than the premium. `proceeds` is money received and `cost` is money paid on both sides,
and a flag's amount is negative for money paid.

| Case | Proves |
| --- | --- |
| OP01 | A written put that expires earns all it brought in, 199.35 |
| OP07 | With fees higher than the premium, the loss is 0.30 and isn't set to zero |
| OP13 | A partial close takes its share of a negative opening amount: −0.10 of −0.30, three times |
| OP14 | A bought call sold in three parts: the last part takes the rounding, 200.653334 |
| OP15 | A bought call that expires loses its whole cost, long term after a year. A written put is short term, however long it was open |
| OP16 | One purchase closes two short lots, the oldest first, and leaves one contract at 249.35 |
| OP17 | Closing more than is open, by a purchase, a sale and an expiry: the matched part is booked, the rest is flagged, and no lot opens on the other side |
| OP18 | An expiry comes after the trades of its day, also when the file lists it first |

They start from stored transactions (#290), and the database tests save each of them too. An option on a
ticker with a confirmed change is T19 in [renames](../renames/README.md), and one that is assigned is L04
in [stored](../stored/README.md).
