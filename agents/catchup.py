"""Catch-up agent: re-runs any city agent that missed its scheduled time.

GitHub's scheduler can start runs late or skip them. Before the desk trades,
and whenever you press "Run missing agents now" on the System check page,
this looks at every city's latest report. If a city's scheduled time has
passed since its last report, that city's agent runs now.

Run:  python agents/catchup.py
"""

import datetime as dt

from common import DATA, load, markets, save, utcnow
from market_agent import analyse

# Scheduled times (UTC, Monday-Friday). Keep in sync with
# .github/workflows/market-agents.yml, index.html and check.html.
SCHEDULE = {"tokyo": (7, 13), "hong-kong": (8, 43), "london": (16, 53),
            "frankfurt": (17, 7), "new-york": (21, 23), "toronto": (21, 37)}
GRACE = dt.timedelta(minutes=30)


def last_scheduled(hour, minute, now):
    """Most recent weekday time at hour:minute UTC that is not in the future."""
    for back in range(8):
        day = (now - dt.timedelta(days=back)).date()
        t = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.timezone.utc)
        if t.weekday() < 5 and t <= now:
            return t
    return None


def stale_cities(now=None):
    now = now or utcnow()
    out = []
    for city in markets():
        last = last_scheduled(*SCHEDULE[city], now)
        rep = load(DATA / "signals" / f"{city}.json")
        ran = dt.datetime.fromisoformat(rep["run_at"]) if rep else None
        if last and (ran is None or ran < last - GRACE):
            out.append((city, ran, last))
    return out


def main():
    missed = stale_cities()
    if not missed:
        print("Catch-up: every city agent is up to date.")
        return
    for city, ran, last in missed:
        print(f"Catch-up: {city} missed its run at {last:%a %H:%M} UTC "
              f"(last report {ran:%a %H:%M} UTC)" if ran else f"Catch-up: {city} has never run")
        try:
            report = analyse(city)
            save(DATA / "signals" / f"{city}.json", report)
            print(f"  {report['name']}: {len(report['stocks'])} stocks, {report['candidates']} pass the rule")
        except Exception as exc:          # one city's problem must not stop the others
            print(f"  {city} failed: {type(exc).__name__}: {str(exc)[:200]}")


if __name__ == "__main__":
    main()
