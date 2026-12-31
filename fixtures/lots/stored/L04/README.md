# L04: an assigned put

Proves that an assignment also withholds the lots of the underlying stock. The 100 `XYZ` shares arrive
as a plain `buy` for 5,000.00, but they cost 4,800.65 after the premium (OP02 in ADR-0014). Until
part 2 of #62 pairs the two, their lot would look right and be wrong. `ABC` isn't affected.

Changed in #290: `t1`, the sale that opened the put, has no flag of its own any more, because such a row
is supported now. The assignment still withholds the put.
