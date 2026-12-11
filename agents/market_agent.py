"""City market agent.

One copy runs for each city, shortly after that city's stock market closes.
It works on its own: it downloads its city's prices, checks the data, applies
the desk's written rule to each stock, and saves its findings to
data/signals/<city>.json. It never places trades.

THE RULE (same for every city)
  - A stock is a candidate only if its price is above its 50-day average
    AND it is up over the last 3 months (it's in an uptrend).
  - Candidates are ranked by their 3-month price change (momentum):
    the strongest climber ranks first.

Run:  python agents/market_agent.py --city london
"""

import argparse
import datetime as dt
import sys
from zoneinfo import ZoneInfo

from common import DATA, FAKE, history, markets, save, today, utcnow

MA_DAYS = 50
MOMENTUM_DAYS = 63      # about 3 months of trading days
MAX_DATA_AGE_DAYS = 5   # older than this = stale (covers weekends + a holiday)
BIG_MOVE = 0.20         # a 20%+ one-day move is flagged for the checker
SETTLE_MINUTES = 15     # a day's price counts as final this long after the close


def unfinished_day(m):
    """Today's date in the market's own time zone if its session isn't over yet.

    GitHub sometimes starts a city's run many hours late, for example London's
    afternoon run the next morning while London is trading. Prices during the
    session keep moving, so the checker couldn't confirm them. Leaving out an
    unfinished day means every run uses settled closing prices.
    """
    now = dt.datetime.now(ZoneInfo(m["timezone"]))
    h, mi = map(int, m["close"].split(":"))
    final = now.replace(hour=h, minute=mi, second=0, microsecond=0) + dt.timedelta(minutes=SETTLE_MINUTES)
    return now.date() if now < final else None


def analyse(city):
    m = markets()[city]
    div = m.get("price_divisor", 1)
    tickers = m["watchlist"]
    extra = [m["benchmark"]] + ([m["fx"]] if m.get("fx") else [])
    prices = history(tickers + extra)
    cut = None if FAKE else unfinished_day(m)
    if cut:
        prices = {t: (s if t == m.get("fx") else s[s.index.date < cut]) for t, s in prices.items()}

    stocks, problems = [], []
    for t in tickers:
        s = prices.get(t)
        if s is None or len(s) < MOMENTUM_DAYS + 1:
            problems.append({"ticker": t, "issue": "no data or too little history"})
            continue
        last_day = s.index[-1].date()
        age = (today() - last_day).days
        if age > MAX_DATA_AGE_DAYS:
            problems.append({"ticker": t, "issue": f"stale data: last price is {age} days old"})
            continue
        close, prev = s.iloc[-1], s.iloc[-2]
        ma = s.iloc[-MA_DAYS:].mean()
        mom = close / s.iloc[-MOMENTUM_DAYS - 1] - 1
        move = close / prev - 1
        stocks.append({
            "ticker": t,
            "date": str(last_day),
            "close": round(close / div, 4),
            "ma50": round(ma / div, 4),
            "above_ma": bool(close > ma),
            "momentum_3m": round(float(mom), 4),
            "day_change": round(float(move), 4),
            "flag": "big one-day move" if abs(move) >= BIG_MOVE else "",
        })

    ranked = sorted((x for x in stocks if x["above_ma"] and x["momentum_3m"] > 0), key=lambda x: -x["momentum_3m"])
    for i, x in enumerate(ranked, 1):
        x["rank"] = i

    fx = 1.0
    if m.get("fx"):
        fxs = prices.get(m["fx"])
        if fxs is None or not len(fxs):
            problems.append({"ticker": m["fx"], "issue": "no currency rate; city cannot be traded today"})
            fx = None
        else:
            fx = round(float(fxs.iloc[-1]), 6)

    bench = None
    b = prices.get(m["benchmark"])
    if b is not None and len(b) > MOMENTUM_DAYS:
        bench = {"ticker": m["benchmark"],
                 "close": round(b.iloc[-1] / div, 4),
                 "above_ma": bool(b.iloc[-1] > b.iloc[-MA_DAYS:].mean()),
                 "momentum_3m": round(float(b.iloc[-1] / b.iloc[-MOMENTUM_DAYS - 1] - 1), 4)}

    return {
        "city": city,
        "name": m["name"],
        "currency": m["currency"],
        "fx_to_usd": fx,
        "run_at": utcnow().isoformat(),
        "as_of": max((x["date"] for x in stocks), default=None),
        "demo": FAKE,
        "rule": f"Above {MA_DAYS}-day average and up over 3 months, ranked by 3-month change",
        "top": [x["ticker"] for x in ranked[:3]],
        "candidates": len(ranked),
        "stocks": stocks,
        "problems": problems,
        "benchmark": bench,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--city", required=True, choices=sorted(markets()))
    city = p.parse_args().city

    report = analyse(city)
    save(DATA / "signals" / f"{city}.json", report)

    print(f"{report['name']} agent: {len(report['stocks'])} stocks checked, "
          f"{report['candidates']} in an uptrend, {len(report['problems'])} problems")
    for x in sorted(report["stocks"], key=lambda x: x.get("rank", 999))[:5]:
        tag = f"#{x['rank']}" if "rank" in x else "  -"
        print(f"  {tag:>4} {x['ticker']:<9} 3-month {x['momentum_3m'] * 100:+6.1f}%  "
              f"{'above' if x['above_ma'] else 'below'} 50-day avg")
    for prob in report["problems"]:
        print(f"  problem: {prob['ticker']}: {prob['issue']}")
    if not report["stocks"]:
        sys.exit(f"{report['name']} agent got no usable data.")


if __name__ == "__main__":
    main()
