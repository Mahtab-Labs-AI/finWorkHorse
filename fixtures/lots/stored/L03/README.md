# L03: rows the engine can't use

Proves that such a row flags its security and withholds that security's lots, and nothing else.

- `AAA` has a 2:1 split without the broker's quantity before it. Its sale of 20 looks like an oversell
  without the split, so it gets no lots, no closures and no `insufficient_lots` flag. Its one flag names
  the `split`. The reason was `unsupported_type` until the engine could apply splits (#248); now it is
  `needs_review`.
- `BND` is a bond. Its row is a plain `buy`, so the reason is `unsupported_asset`.
- `CCC` keeps its lot. Its cash dividend changes no lot and isn't flagged.
