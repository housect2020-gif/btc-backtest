"""News agent: reads the day's public news and tags it. It never trades.

What it does each weekday (just before the checker and portfolio agents):
  1. Themes: reads the day's general market headlines from free Google News
     feeds and counts how many mention each theme (tariffs, central banks,
     chip rules, sanctions, government and summits, economic data,
     earnings). It also keeps the top policy headlines to show you.
  2. Event day: marks today an "event day" when a theme is in at least twice
     as many market headlines as usual. The website later compares your desk on event days vs normal days.
  3. Stock headlines: collects recent headlines for all 60 watchlist stocks
     (free yfinance news), so the site can show news next to your positions
     and next to orders waiting for your approval.
  4. Big moves: lists watchlist stocks that moved 4% or more today, with any
     headlines that may explain why.

Everything here is public information, so it is saved in the public file
data/news.json. Your private desk numbers never touch this file: the
website does the event-day comparison in your browser.
"""

import datetime as dt
import email.utils
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from common import DATA, FAKE, history, load, markets, save, today, utcnow

KEEP_DAYS = 400            # how much event-day history to keep
PER_TICKER = 4             # headlines kept per stock
BIG_MOVE = 0.04            # 4% one-day move counts as "big"
MAX_AGE_HOURS = 36         # older headlines are not "today's news"

# Each theme: Google News search, and words that tag any headline with it.
THEMES = {
    "tariffs": {"label": "Tariffs & trade", "q": "tariffs stock market",
                "words": ["tariff", "trade war", "trade deal", "import duty", "customs dut"]},
    "rates": {"label": "Central banks & rates", "q": "Federal Reserve OR ECB OR \"Bank of Japan\" interest rates",
              "words": ["federal reserve", "the fed", "fed ", "powell", "ecb", "lagarde", "bank of japan", "boj",
                        "bank of england", "rate cut", "rate hike", "interest rate"]},
    "chips": {"label": "Chips & tech rules", "q": "chip export controls",
              "words": ["chip", "semiconductor", "export control", "nvidia", "h200", "ai rule"]},
    "geopolitics": {"label": "Sanctions & conflict", "q": "sanctions markets",
                    "words": ["sanction", "war ", "missile", "invasion", "ceasefire", "embargo"]},
    "government": {"label": "Government & summits", "q": "White House summit markets",
                   "words": ["white house", "trump", "summit", "executive order", "congress", "shutdown", "xi jinping"]},
    "data": {"label": "Economic data", "q": "inflation jobs report",
             "words": ["inflation", "cpi", "jobs report", "payrolls", "unemployment", "gdp", "recession"]},
    "earnings": {"label": "Company earnings", "q": None,
                 "words": ["earnings", "quarterly results", "profit warning", "guidance", "revenue"]},
}
# General market searches. Each theme is measured by how many of THESE
# headlines mention it, because one theme's own search always hits the
# feed's 100-result cap and would look the same every day.
MARKET_QUERIES = ["stock market", "stocks Wall Street", "global markets", "shares investors"]
# A theme makes it an event day when it is in at least this many market
# headlines AND at least twice its usual daily count (needs 5 days of history).
EVENT_MIN = 20
EVENT_RATIO = 2.0
LEARN_DAYS = 5


def tags_for(text):
    t = " " + text.lower() + " "
    return [k for k, th in THEMES.items() if any(w in t for w in th["words"])]


# ---------------------------------------------------------------- sources

def google_news(query):
    """Fresh headlines for a search, from Google News' free RSS feed."""
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(query + " when:1d")
           + "&hl=en-US&gl=US&ceid=US:en")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (paper-desk news agent)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        root = ET.fromstring(r.read())
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src = it.find("source")
        publisher = src.text.strip() if src is not None and src.text else ""
        if publisher and title.endswith(" - " + publisher):
            title = title[: -len(publisher) - 3]
        when = it.findtext("pubDate")
        try:
            when = email.utils.parsedate_to_datetime(when).astimezone(dt.timezone.utc).isoformat()
        except Exception:
            when = None
        out.append({"title": title, "publisher": publisher, "link": it.findtext("link") or "", "time": when})
    return out


def stock_news(ticker):
    """Recent headlines for one stock, from yfinance (handles old and new formats)."""
    import yfinance as yf

    out = []
    for n in (yf.Ticker(ticker).news or [])[:12]:
        c = n.get("content") if isinstance(n.get("content"), dict) else n
        title = c.get("title") or ""
        pub = c.get("publisher") or (c.get("provider") or {}).get("displayName") or ""
        link = c.get("link") or (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or ""
        when = c.get("pubDate") or c.get("displayTime")
        if not when and c.get("providerPublishTime"):
            when = dt.datetime.fromtimestamp(c["providerPublishTime"], dt.timezone.utc).isoformat()
        if title:
            out.append({"title": title.strip(), "publisher": pub, "link": link, "time": when})
    return out


def fake_headlines(key, n):
    import random
    rnd = random.Random(f"{key}{today()}")
    words = ["shares rise after update", "faces new questions over outlook", "analysts weigh latest results",
             "moves as investors react to policy news", "announces new plan"]
    now = utcnow()
    return [{"title": f"[TEST] {key} {rnd.choice(words)}", "publisher": "Test Wire", "link": "",
             "time": (now - dt.timedelta(hours=rnd.randint(1, 30))).isoformat()} for _ in range(rnd.randint(0, n))]


def fresh(items):
    cutoff = utcnow() - dt.timedelta(hours=MAX_AGE_HOURS)
    keep = []
    for x in items:
        try:
            ok = x["time"] is None or dt.datetime.fromisoformat(x["time"].replace("Z", "+00:00")) >= cutoff
        except Exception:
            ok = True
        if ok:
            keep.append(x)
    return keep


def dedupe(items):
    seen, out = set(), []
    for x in items:
        k = re.sub(r"\W+", "", x["title"].lower())[:80]
        if k and k not in seen:
            seen.add(k)
            out.append(x)
    return out


# ---------------------------------------------------------------- main

def main():
    mk = markets()
    day = today().isoformat()
    old = load(DATA / "news.json", {}) or {}
    days = old.get("days", {})
    problems = []

    # 1a. General market headlines: count how many mention each theme
    pool = []
    for q in MARKET_QUERIES:
        try:
            pool += fake_headlines("market " + q, 40) if FAKE else google_news(q)
        except Exception as exc:
            problems.append(f"Market news '{q}': feed failed ({type(exc).__name__})")
    pool = dedupe(fresh(pool))
    themes = {k: 0 for k in THEMES}
    for x in pool:
        for k in tags_for(x["title"]):
            themes[k] += 1

    # 1b. Policy headlines to show on the site (one search per theme)
    policy = []
    for key, th in THEMES.items():
        if not th["q"]:
            continue
        try:
            items = fake_headlines(key, 30) if FAKE else google_news(th["q"])
        except Exception as exc:
            problems.append(f"{th['label']}: news feed failed ({type(exc).__name__})")
            items = []
        items = dedupe(fresh(items))
        for x in items:
            x["tags"] = sorted(set(tags_for(x["title"])) | {key})
        policy += items[:6]
    policy = dedupe(sorted(policy, key=lambda x: x["time"] or "", reverse=True))[:20]

    # 2. Event day: compare each theme with its own recent average
    recent = [days[d] for d in sorted(days) if d < day and days[d].get("pool")][-20:]
    learning = len(recent) < LEARN_DAYS or not pool
    hot = []
    usual = {}
    for key, n in themes.items():
        past = [r["themes"].get(key, 0) for r in recent]
        usual[key] = round(sum(past) / len(past), 1) if past else None
        if not learning and n >= EVENT_MIN and n >= EVENT_RATIO * max(usual[key], 1):
            hot.append(key)
    event = None if learning else bool(hot)

    # 3. Stock headlines for every watchlist stock
    tickers = {}
    city_of = {}
    for city, m in mk.items():
        for t in m["watchlist"]:
            city_of[t] = city
            try:
                items = fake_headlines(t, 3) if FAKE else stock_news(t)
            except Exception as exc:
                problems.append(f"{t}: no news ({type(exc).__name__})")
                items = []
            items = dedupe(fresh(items))[:PER_TICKER]
            for x in items:
                x["tags"] = tags_for(x["title"])
            if items:
                tickers[t] = items

    # 4. Today's moves (one-day change) for the watchlist and the S&P 500
    prices = history(list(city_of) + ["SPY"])

    def day_change(t):
        s = prices.get(t)
        if s is None or len(s) < 2:
            return None
        return round(float(s.iloc[-1] / s.iloc[-2] - 1), 4)

    moves = []
    for t, city in city_of.items():
        ch = day_change(t)
        if ch is not None and abs(ch) >= BIG_MOVE:
            moves.append({"ticker": t, "city": city, "change": ch, "has_news": t in tickers})
    moves.sort(key=lambda x: -abs(x["change"]))

    days[day] = {"event": event, "hot": hot, "themes": themes, "pool": len(pool),
                 "spy_change": day_change("SPY"), "big_moves": len(moves)}
    days = {d: days[d] for d in sorted(days)[-KEEP_DAYS:]}

    save(DATA / "news.json", {
        "run_at": utcnow().isoformat(), "date": day, "demo": FAKE,
        "theme_labels": {k: th["label"] for k, th in THEMES.items()},
        "event_rule": (f"a theme appears in {EVENT_MIN}+ of the day's market headlines and at least "
                       f"{EVENT_RATIO:g}x its usual daily count (the first {LEARN_DAYS} days only learn what's usual)"),
        "today": {"event": event, "hot": hot, "themes": themes, "usual": usual, "pool": len(pool),
                  "learning_left": max(0, LEARN_DAYS - len(recent)) if learning else 0},
        "policy": policy, "tickers": tickers, "big_moves": moves[:15],
        "problems": problems[:20], "days": days,
    })
    label = ", ".join(THEMES[k]["label"] for k in hot) or "none"
    print(f"News agent: {len(pool)} market headlines, {len(policy)} policy headlines, "
          f"{'learning' if learning else 'hot themes: ' + label}; "
          f"{len(tickers)} of {len(city_of)} stocks have news; {len(moves)} big moves; {len(problems)} problems")


if __name__ == "__main__":
    main()
