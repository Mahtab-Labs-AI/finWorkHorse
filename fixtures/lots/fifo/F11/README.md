# F11: sells across three lots, with a proceeds remainder

Proves that the last lot matched takes the remainder, even when it stays open, and that rounding is
half-even. Rounding each part on its own, or giving the remainder to another lot, fails.

- `t4`: 30 x 66.70 - 1.00 = 2000.00 over 10 + 10 + 10. Each third rounds up to 666.666667, so `t3`
  takes 666.666666. Truncating fails.
- `t7`: 32 x 62.55 - 1.59 = 2000.01 over 10 + 1 + 21, or 62.5003125 a share. `t5` is an exact tie
  and rounds to the even 62.500312; `t6` takes 1312.506563. Rounding half-up fails.
