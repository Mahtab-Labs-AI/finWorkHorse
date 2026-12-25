# F16: shares bought at the end of February

Proves that the holding period is counted from the day after the trade date (ADR-0010 section 7):
long term starts one year after that day.

- `t1`, bought Feb 28, 2023: counted from Mar 1, 2023, so Mar 1, 2024 is the first long-term day. A
  sale on Feb 29, 2024 is short term. Comparing with the trade date's anniversary, Feb 28, fails.
- `t2`, bought Feb 28, 2024: counted from Feb 29, 2024. 2025 has no Feb 29, so Mar 1, 2025 is the
  first long-term day.

F06 has a lot bought on Feb 29.
