"""The version of the rules that made a stored lot, closure or flag (ADR-0010 section 8)."""

# Raise it with any change to rounding, allocation, ordering or lot rules, so that rows made by
# older rules can be found and rebuilt.
CALC_VERSION = 2  # 2: splits are applied (#248)
