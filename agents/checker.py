"""Checker agent: double-checks every city agent before any trade is considered.

For each city it asks:
  1. Did the city agent run recently? (stale reports are not trusted)
  2. Did it get usable data and a currency rate?
  3. For each stock the city agent recommends, does an independent
     re-download and re-calculation give the same price, 50-day average
     and 3-month change? (within a small tolerance)
  4. Was there a suspicious one-day jump that needs a human look?

Only stocks marked "verified" here can be traded by the portfolio agent.
Results go to data/checks.json.
"""

import datetime as dt

from common import DATA, FAKE, history, load, markets, save, today, utcnow

MAX_REPORT_AGE_DAYS = 4
TOLERANCE = 0.02   # 2% difference allowed (data providers revise slightly)


def main():
    mk = markets()
    reports = {c: load(DATA / "signals" / f"{c}.json") for c in mk}

    # Gather every recommended stock across all cities, then re-download once.
    to_check = []
    for city, rep in reports.items():
        if rep:
            to_check += [x["ticker"] for x in rep["stocks"] if "rank" in x]
            if mk[city].get("fx"):
                to_check.append(mk[city]["fx"])
    fresh = history(to_check)

    out = {"run_at": utcnow().isoformat(), "demo": FAKE, "cities": {}, "verified": {}}
    for city, rep in reports.items():
        m = mk[city]
        div = m.get("price_divisor", 1)
        res = {"name": m["name"], "status": "verified", "notes": [], "verified": [], "disputed": []}
        out["cities"][city] = res

        if not rep:
            res["status"] = "not run yet"
            continue
        run_day = rep["run_at"][:10]
        age = (today() - dt.date.fromisoformat(run_day)).days
        if age > MAX_REPORT_AGE_DAYS:
            res["status"] = "stale"
            res["notes"].append(f"Last report is {age} days old")
            continue
        if rep.get("fx_to_usd") is None:
            res["status"] = "no currency rate"
            continue
        if m.get("fx"):
            f = fresh.get(m["fx"])
            if f is None or abs(float(f.iloc[-1]) / rep["fx_to_usd"] - 1) > TOLERANCE:
                res["status"] = "currency mismatch"
                res["notes"].append("Currency rate could not be confirmed")
                continue
        if rep["problems"]:
            res["notes"].append(f"{len(rep['problems'])} stock(s) had data problems")

        for x in rep["stocks"]:
            if "rank" not in x:
                continue
            t = x["ticker"]
            s = fresh.get(t)
            reason = None
            if s is not None:
                # Check the agent's math on the same day it used, so a newer
                # closing price arriving later doesn't count as a mismatch.
                s = s[s.index.date <= dt.date.fromisoformat(x["date"])]
            if s is None or len(s) < 64:
                reason = "could not re-download"
            else:
                close = s.iloc[-1] / div
                ma = s.iloc[-50:].mean() / div
                mom = s.iloc[-1] / s.iloc[-64] - 1
                if abs(close / x["close"] - 1) > TOLERANCE:
                    reason = f"price differs ({close:.2f} vs {x['close']:.2f})"
                elif abs(ma / x["ma50"] - 1) > TOLERANCE:
                    reason = "50-day average differs"
                elif abs(mom - x["momentum_3m"]) > TOLERANCE:
                    reason = "3-month change differs"
                elif x.get("flag"):
                    reason = "big one-day move: needs a human look"
            if reason:
                res["disputed"].append({"ticker": t, "reason": reason})
            else:
                res["verified"].append(t)
                out["verified"][t] = city
        if res["disputed"]:
            res["status"] = "partly verified"

    save(DATA / "checks.json", out)
    for city, res in out["cities"].items():
        print(f"{res['name']:<10} {res['status']:<16} verified {len(res['verified'])}, "
              f"disputed {len(res['disputed'])}  {'; '.join(res['notes'])}")
        for d in res["disputed"]:
            print(f"    disputed {d['ticker']}: {d['reason']}")


if __name__ == "__main__":
    main()
