# BTC Backtest

A beginner backtest of a simple Bitcoin rule. **This is paper research only. Nothing here places trades.**

## The rule
- If Bitcoin closes **above** its 50-day average, hold BTC the next day.
- If it closes **below** the average, hold cash.

## What the script checks
1. Compares the rule against plain buy-and-hold, after fees and slippage (0.15% per trade).
2. Repeats the comparison for 2024 onward only. The rule wasn't tuned on that period.
3. Tries 40-, 50- and 60-day versions to see whether the result is luck.
4. Saves a chart of a $10,000 paper account (`btc_backtest.png`).

## How to run
```
pip install -r requirements.txt
python btc_backtest.py
```

To use your own price file (it needs `Date` and `Close` columns):
```
python btc_backtest.py --csv my_prices.csv
```

## Reading the result
The rule has a real edge only if all three are true:
- it beats buy-and-hold after costs,
- it still beats buy-and-hold in the 2024-onward period,
- the 40- and 60-day versions also hold up.

If any of these fails, there is no edge.
