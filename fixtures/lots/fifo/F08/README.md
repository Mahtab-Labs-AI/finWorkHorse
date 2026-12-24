# F08: sell more shares than held

Proves that an oversell closes the lots available, flags the unmatched quantity and doesn't stop the
rebuild: the later buy and sell still work. Matched proceeds: 960 x 50 / 80 = 600; the other 360
belongs to the 30 unmatched shares and is not booked.
