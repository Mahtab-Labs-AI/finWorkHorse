# ADR-0015: Ticker changes are a user's private link

- Status: accepted
- Date: 2026-12-27

## Context

After a ticker change, a user's older transactions name one security and the newer ones another. Their lots, purchase dates and cost must go on (FR-47). `securities` is shared by all users, transactions are never edited, and a broker's file often shows no row for the change. The full comparison of four ways is in the [plan for #58](../plans/58-ticker-changes.md).

## Decision

1. **A confirmed change is one private row in `ticker_changes`:** for this user, the old security before `first_day` and the new one are the same. The lots apply it when they are calculated (ADR-0010 section 6). No transaction and no shared row changes, so undoing is deleting the row and rebuilding.
2. **The shared list keeps both securities if both exist.** If market data shows the change before the new ticker exists, the one security gets the new ticker and no link is needed. An existing row is never pointed at another security.
3. **`ticker_change_rows` holds what the user confirmed about single transactions:** this row under the old ticker is about another company. A yes or no on the whole change would also cover later rows that nobody has seen.
4. **Rows are added and deleted, never edited.** `fwh_app` has no `UPDATE` on either table, and only the database sets a change's `id`.
5. **The database refuses what can never be right:** the same security twice, one ticker becoming two on a day, two becoming one, and any change, account or transaction of another user. A guessed ID of another user reads like an unknown one. Whether a change fits the history is for the app to check, because that needs the lots.

| Event | Change | Confirmed rows |
| --- | --- | --- |
| The change is undone | Deleted | Deleted with it |
| An import is undone, or a transaction is deleted | Stays | Deleted with the transaction. After a new import, the user confirms the row again |
| An account is deleted | Stays, because it covers all accounts | Gone already: an account can only be deleted after its transactions |
| A user is deleted | Refused by the database, as for every tenant table, until account deletion is specified | Refused too |

If a row is confirmed while its transaction or change is being deleted, the foreign keys make the second one wait. Either the entry is refused, or it is deleted too.

## Consequences

- **Whoever adds or deletes a change first takes the user's lock alone** (`lock_user`, an advisory lock that every rebuild shares), and rebuilds the affected accounts in the same transaction. Then a rebuild at the same moment either waits and reads the change, or is finished before it and is replaced. This also covers an account that is created at that moment, which a lock on the known accounts would miss.
- **A change that causes a new flag is refused as a whole.** A flag is new if the transaction had none of that kind before, if it doesn't fit another change than before, or if more shares are missing. One that only moves to the new ticker with its row isn't new. Known limits until #58 is closed: an old oversell or split that didn't fit, but was hidden, still counts as new. One that the change causes isn't seen if its ticker has no lots because of another row: the change is saved, and the flag appears once that row can be used. And if a flag that moves leaves a ticker without its lots, confirming doesn't say so.
- **A change can be confirmed from its first day on**, because it takes effect at once. "Today" is the day in New York, whatever the user's own day is: a ticker changes when a trading day starts at the US exchanges.
- **Undoing gives back the same lots with the same ids, with one exception:** lots that the change had removed, because a row that can't be used yet moved to their ticker, come back with new ids. Importing such a row and removing it does the same.
- **Options on the old or the new ticker get no lots yet.** The old and the new contract are two securities, so a purchase under the new ticker can't close what was sold under the old one. Their bought, written, closed and expired rows are flagged `ticker_change`, also if the option was closed before the change. This doesn't stop the user from confirming the change. Part 2 of #62 joins the contracts and brings back their P&L (*added in #290*).
- **Lots saved by version 2 of the rules stay valid.** Without a change, version 3 gives the same results. They are rebuilt when their account is next locked, for example by an import. Code of version 2 refuses to replace rows of version 3.
- Other users never see a change, and each user confirms their own.
- Every other reader of transactions, such as valuation and returns, must apply the same rule.
- **Migration 0016's downgrade loses what the users confirmed.** Flags with the reason `ticker_change` become `needs_review`, so a withheld ticker still says that something is wrong.
