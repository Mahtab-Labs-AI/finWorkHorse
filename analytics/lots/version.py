"""The version of the rules that made a stored lot, closure or flag (ADR-0010 section 8)."""

# Raise it with any change to rounding, allocation, ordering or lot rules, so that rows made by
# older rules can be found and rebuilt.
# 2: splits are applied (#248)
# 3: confirmed ticker changes are applied (#269). Without one, the results are those of version 2
# 4: options that are bought, written, closed or expire have lots (#290). Shares have those of 3
# 5: options on an index have lots. Only a contract that was open when its stock was split or
#    reorganized, or that it can have become, is withheld: no longer every option on it (#291)
CALC_VERSION = 5
