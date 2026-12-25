# ADR-0013: Bond transactions

- Status: accepted
- Date: 2026-12-24

## Context

The [data model](../data-model.md#bonds) already fixes a bond's units: quantity is face value in dollars, price is the clean price as a fraction of face value, and the multiplier is 1. It also says that accrued interest is a money field of its own, never part of the price or the lot cost. It doesn't say how accrued interest, coupons and maturity appear in `transactions`, and migration 0008 (#38) creates that table.

The amount-first rule (FR-44) makes the broker's cash amount the source of truth. For a bond that amount includes accrued interest, so without its own field a purchase would look as if it cost too much.

## Decision

Stored transactions use the same signs as the API ([Signs and units](../architecture.md#signs-and-units)), as decided in #38: quantity is the change in the position and `amount` is the effect on cash.

1. **Accrued interest is one optional money column, `transactions.accrued_interest`.** It is part of `amount` and has the same sign: negative when paid on a purchase, positive when received on a sale or redemption. Null means that the row has none. Only `buy`, `sell` and `redemption` rows may have it. Every bond trade must then satisfy

   `quantity × price × multiplier = −(amount + fees − accrued_interest)`

   to the broker's rounding, with a null `accrued_interest` counted as zero.

   Example: buying 10,000 of face value at 98.50 with 120.00 accrued and a 1.00 fee has quantity 10,000, price 0.985, fees 1.00, accrued interest −120.00 and amount −9,971.00. The check gives −(−9,971 + 1 + 120) = 9,850 = 10,000 × 0.985.

2. **Accrued interest is left out of cost and proceeds.** Both come from `amount − accrued_interest`: the lot above costs 9,851.00, with its fee, and a sale or redemption brings in its net amount less the accrued interest received. This is the one exception to ADR-0010 section 5. For every other security `accrued_interest` is null and nothing changes.

3. **The importer never works out accrued interest from what is left over.** If a broker includes it in the amount without saying so, the check above fails and the row waits for the user. If a broker reports it as a row of its own, that row is stored as its own `interest` transaction with its own `row_hash`, and the trade's `accrued_interest` stays null. Merging the two would let a re-import add the interest again.

4. **A coupon is an `interest` transaction linked to the bond** through `security_id`, with no quantity. Bank interest uses the same type without a security. *(Amended 2026-12-24, #170: margin interest and stock borrow charges are stored as `fee`, so that the type, not the sign, separates income from costs. One exception: if a broker reports a single net interest row for a month, a net charge is a `fee` and a net credit is `interest`. A reversal always takes the type of the row it reverses.)*

5. **Maturity and calls are a new type, `redemption`.** The quantity is negative, the amount is the cash received, and the lots close at that amount less any accrued interest. At maturity the price is normally 1. A call can pay a different price or cover only part of the holding; a partial call closes lots by the account's lot method. Preferred shares that are called use the same type. A coupon that the broker reports as a row of its own stays an `interest` transaction.

6. **The API contract gains the `redemption` type** in the same PR as the table. `accrued_interest` joins the contract when `/transactions` is built.

## Consequences

- Cost and realized P&L stay free of interest, and the importer has one formula to check every bond trade.
- Interest income is the sum of `interest` amounts plus the sum of `accrued_interest`. Interest paid at purchase is already negative, so it is added like the rest. An income total that skips the column is wrong for bonds.
- The lot engine's input (#59) needs `accrued_interest`, or an amount already without it, before it can handle bonds.
- The database can't check that only bonds carry accrued interest, because the asset type is on another table. The importer must.
- The importer still holds bond rows for review until it has been tested on broker samples.

## Still open

These don't affect the table. They wait for anonymized samples from Schwab, IBKR and Fidelity:

- whether market value includes accrued interest, and how it enters TWR and XIRR;
- which of the forms in decision 3 each broker uses;
- which lots a broker closes in a partial call;
- amortizing a premium or discount;
- inflation-linked and mortgage-backed bonds, whose principal changes.
