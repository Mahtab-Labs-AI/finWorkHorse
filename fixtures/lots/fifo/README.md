# FIFO golden files

Hand-computed, synthetic cases for the lot engine (#59), specified in
[ADR-0010](../../../docs/adr/0010-decimal-float-boundary.md) under "FIFO golden files for #59".
Run them with `make golden`. A golden file changes only with a reason in its case README and the PR.

- Every number is a string at storage scale: money 6 places, prices and quantities 8.
- Lots are keyed by `open_txn_id`, closures by `open_txn_id` and `close_txn_id`, flags by `txn_id`.
  Row order in the expected files has no meaning.
- `amount` is always positive; `type` (`buy`, `sell`) gives the direction. It is the broker's net:
  a buy's includes fees and a sell's is after fees, so `fees` is never applied again.
- `seq` orders transactions within a trade date. File order has no meaning.
- When a sell exceeds the shares held, the matched lots get net proceeds x matched / sold. The rest
  is not booked: an `insufficient_lots` flag keeps the unmatched quantity and `proceeds_unmatched`, its
  share of the net proceeds (checked since #196).
- `term` is `short` or `long`; `status` is `open` or `closed`.
