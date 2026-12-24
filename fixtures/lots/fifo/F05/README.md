# F05: one lot, buy and sell with fees

Proves that buy fees are part of cost and proceeds are the net amount.
Buy: 100 x 10 + 1.25 = 1001.25. Sell: 100 x 12 - 1.50 = 1198.50. `amount` already includes the
fees, so an engine that applies `fees` again fails.
