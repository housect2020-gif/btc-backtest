# Global Paper Desk

A paper-trading desk run by small programs ("agents") on GitHub Actions.
**Paper money only: nothing here connects to a broker or places real trades.**

## The agents
| Agent | When it runs | What it does |
|---|---|---|
| 6 city agents (Tokyo, Hong Kong, London, Frankfurt, New York, Toronto) | Each one after its own market closes | Downloads prices for 10 big local stocks, rejects bad data, ranks stocks by the rule |
| Checker | Once a day, after all markets close | Re-downloads and re-calculates every pick; only matching picks are "verified" |
| Portfolio + risk | Right after the checker | Picks the strongest verified stocks worldwide, checks every order against hard limits |
| Each member | On the website | Approve or decline their own orders over $50 |

**The rule:** a stock qualifies if it's above its 50-day average and up over 3 months.
The desk holds the 5 strongest worldwide, in equal amounts, and sells a stock that
drops below its average, turns negative over 3 months, or falls well out of the top list.

## Members and privacy
- Sign in on the website (Google or an email link). The first person ever to sign in is the admin.
- Everyone else waits until the admin approves them on the website's Admin section.
- Each approved member gets a private paper desk (default $1,000, set per person by the admin).
- Private desks live in Supabase, protected so each member can only read their own.
  This repo holds only public market data (city agent reports and the checker report).
- Orders over the approval amount wait for that member's Approve / Decline on the website.
  Orders with no decision expire after 3 days.

## Files
- `config/markets.json`: the six markets, their hours, currencies and stock lists
- `config/limits.json`: hard risk limits (edit on GitHub to change them)
- `agents/`: the Python agents
- `data/`: public market reports written by the city agents and the checker
- `supabase/`: database setup (`setup_v2.sql`) and the `decide` edge function
- `index.html`: the live desk website (GitHub Pages)
- `console.html`: practice console; `explained.html`: Bitcoin test explained
- `btc_backtest.py`: the original Bitcoin backtest

Educational project, not financial advice.
