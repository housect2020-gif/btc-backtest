"""
Beginner backtest: Bitcoin daily, "50-day moving average" rule.

RULE
  - At each day's close, if price is ABOVE its 50-day average -> hold BTC tomorrow.
  - If price is BELOW its 50-day average -> hold cash tomorrow.

WHAT IT CHECKS (steps 2-5 of the beginner plan)
  1. Downloads daily BTC prices (or loads them from a CSV you give it).
  2. Replays the rule over history, charging fees + slippage on every trade.
  3. Compares it to plain buy-and-hold.
  4. Tests on years it wasn't "designed" on (2024 onward) and tries
     40/50/60-day versions to see whether the result is just luck.

SETUP (once):
  pip install pandas yfinance matplotlib

RUN:
  python btc_backtest.py                 # downloads real BTC-USD data
  python btc_backtest.py --csv my.csv    # or use your own file (needs Date + Close columns)

Paper research only. Nothing here places trades or is financial advice.
"""

import argparse
import sys

import pandas as pd

# ---------------- Settings you can change ----------------
SYMBOL = "BTC-USD"
START = "2018-01-01"
MA_DAYS = 50                 # the main rule's moving-average length
ROBUSTNESS_DAYS = [40, 50, 60]
FEE = 0.001                  # 0.10% exchange fee per buy or sell
SLIPPAGE = 0.0005            # 0.05% worse fill than the closing price
TEST_START = "2024-01-01"    # "unseen" period for the out-of-sample check
START_CASH = 10_000          # paper money
# ----------------------------------------------------------


def load_prices(csv_path=None):
    """Return a Series of daily closing prices indexed by date."""
    if csv_path:
        df = pd.read_csv(csv_path, parse_dates=["Date"], index_col="Date")
        return df["Close"].dropna().sort_index()

    try:
        import yfinance as yf
    except ImportError:
        sys.exit("yfinance isn't installed. Run: pip install yfinance")

    df = yf.download(SYMBOL, start=START, progress=False, auto_adjust=True)
    if df.empty:
        sys.exit("No data downloaded. Check your internet connection and try again.")
    close = df["Close"]
    if isinstance(close, pd.DataFrame):      # newer yfinance returns a table
        close = close.iloc[:, 0]
    return close.dropna()


def run_rule(close, ma_days):
    """Daily returns of the strategy and of buy-and-hold, plus trade count."""
    ma = close.rolling(ma_days).mean()

    # Signal decided at today's close -> position held TOMORROW.
    # The shift(1) stops the backtest from "seeing the future".
    in_market = (close > ma).astype(int).shift(1).fillna(0)

    daily_change = close.pct_change().fillna(0)

    # Every switch in/out costs fee + slippage.
    switches = in_market.diff().abs().fillna(in_market.iloc[0])
    costs = switches * (FEE + SLIPPAGE)

    strategy = in_market * daily_change - costs

    # Drop the first ma_days rows where the average didn't exist yet,
    # so both sides start on the same day.
    strategy = strategy.iloc[ma_days:]
    hold = daily_change.iloc[ma_days:]
    trades = int(switches.iloc[ma_days:].sum())
    time_in_market = in_market.iloc[ma_days:].mean()
    return strategy, hold, trades, time_in_market


def stats(daily_returns):
    """Total return, yearly return (CAGR) and worst drop (max drawdown)."""
    equity = (1 + daily_returns).cumprod()
    years = len(daily_returns) / 365          # crypto trades every day
    total = equity.iloc[-1] - 1
    cagr = equity.iloc[-1] ** (1 / years) - 1 if years > 0 else 0
    drawdown = (equity / equity.cummax() - 1).min()
    return total, cagr, drawdown, equity


def pct(x):
    return f"{x * 100:+.1f}%"


def report(title, strat, hold, trades=None, in_mkt=None):
    s_tot, s_cagr, s_dd, _ = stats(strat)
    h_tot, h_cagr, h_dd, _ = stats(hold)
    print(f"\n{title}  ({strat.index[0]:%Y-%m-%d} to {strat.index[-1]:%Y-%m-%d})")
    print(f"  {'':16}{'Rule':>12}{'Buy & hold':>14}")
    print(f"  {'Total return':16}{pct(s_tot):>12}{pct(h_tot):>14}")
    print(f"  {'Per year':16}{pct(s_cagr):>12}{pct(h_cagr):>14}")
    print(f"  {'Worst drop':16}{pct(s_dd):>12}{pct(h_dd):>14}")
    if trades is not None:
        print(f"  Trades: {trades}   Time in market: {in_mkt * 100:.0f}%")
    beat = "BEATS" if s_cagr > h_cagr else "does NOT beat"
    print(f"  -> Rule {beat} buy-and-hold on yearly return.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", help="optional CSV with Date and Close columns")
    parser.add_argument("--no-chart", action="store_true")
    args = parser.parse_args()

    close = load_prices(args.csv)
    print(f"Loaded {len(close)} daily prices for {SYMBOL if not args.csv else args.csv}")
    print(f"Costs per trade: {(FEE + SLIPPAGE) * 100:.2f}% (fee + slippage)")

    # 1) Main result over the whole history
    strat, hold, trades, in_mkt = run_rule(close, MA_DAYS)
    report(f"{MA_DAYS}-day rule, full history", strat, hold, trades, in_mkt)

    # 2) Out-of-sample: only the "unseen" recent period
    test_strat = strat[strat.index >= TEST_START]
    test_hold = hold[hold.index >= TEST_START]
    if len(test_strat) > 30:
        report(f"{MA_DAYS}-day rule, unseen period only", test_strat, test_hold)

    # 3) Robustness: does a slightly different number still work?
    print("\nRobustness check (full history, per-year return after costs):")
    for days in ROBUSTNESS_DAYS:
        s, h, t, _ = run_rule(close, days)
        s_cagr, s_dd = stats(s)[1], stats(s)[2]
        print(f"  {days:>3}-day: {pct(s_cagr):>8}/yr, worst drop {pct(s_dd):>7}, "
              f"{t} trades  (hold: {pct(stats(h)[1])}/yr)")

    # 4) Paper-money ending value
    s_end = START_CASH * (1 + stats(strat)[0])
    h_end = START_CASH * (1 + stats(hold)[0])
    print(f"\n${START_CASH:,} paper money would end at: rule ${s_end:,.0f} | hold ${h_end:,.0f}")

    print("\nHow to read this:")
    print("  - An edge = beats buy-and-hold AFTER costs, in the unseen period too,")
    print("    and still works at 40 and 60 days. Miss any of those -> no edge.")
    print("  - A smaller 'worst drop' with similar returns can still be worth it.")

    # 5) Optional chart
    if not args.no_chart:
        try:
            import matplotlib.pyplot as plt
            _, _, _, s_eq = stats(strat)
            _, _, _, h_eq = stats(hold)
            ax = (s_eq * START_CASH).plot(label=f"{MA_DAYS}-day rule", figsize=(10, 5))
            (h_eq * START_CASH).plot(ax=ax, label="Buy & hold")
            ax.set_yscale("log")
            ax.set_title(f"{SYMBOL}: ${START_CASH:,} paper account (log scale)")
            ax.set_ylabel("Account value ($)")
            ax.legend()
            plt.tight_layout()
            plt.savefig("btc_backtest.png", dpi=120)
            print("\nChart saved to btc_backtest.png")
        except ImportError:
            print("\n(Install matplotlib to get a chart.)")


if __name__ == "__main__":
    main()
