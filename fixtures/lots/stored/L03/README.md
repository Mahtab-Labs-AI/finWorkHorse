# L03: rows the engine doesn't support yet

Proves that an unsupported row flags its security and withholds that security's lots, and nothing else.

- `AAA` has a 2:1 split. Its sale of 20 looks like an oversell without the split, so it gets no lots,
  no closures and no `insufficient_lots` flag. Its one flag names the `split`.
- `BND` is a bond. Its row is a plain `buy`, so the reason is `unsupported_asset`.
- `CCC` keeps its lot. Its cash dividend changes no lot and isn't flagged.
