# Global Paper Desk

A paper-trading desk run by small programs ("agents") on GitHub Actions.
**Paper money only: nothing here connects to a broker or places real trades.**

## The agents
| Agent | When it runs | What it does |
|---|---|---|
| 6 city agents (Tokyo, Hong Kong, London, Frankfurt, New York, Toronto) | Each one after its own market closes | Downloads prices for 10 big local stocks, rejects bad data, ranks stocks by the rule |
| Checker | Once a day, after all markets close | Re-downloads and re-calculates every pick; only matching picks are "verified" |
| Portfolio + risk | Right after the checker | Picks the strongest verified stocks worldwide, checks every order against hard limits |
| You | When an Issue opens | Approve or decline any order over $50 |

**The rule:** a stock qualifies if it's above its 50-day average and up over 3 months.
The desk holds the 5 strongest worldwide, in equal amounts, and sells a stock that
drops below its average, turns negative over 3 months, or falls well out of the top list.

## Approving orders
When an order is over the approval amount, the desk opens a GitHub Issue.
Reply with a comment: `approve all`, `decline all`, `approve 4 5` or `decline 6`.
Only the repo owner's replies count. Orders expire after 3 days.

## Files
- `config/markets.json`: the six markets, their hours, currencies and stock lists
- `config/limits.json`: hard risk limits (edit on GitHub to change them)
- `agents/`: the Python agents
- `data/`: written by the agents (account, log, reports). The website reads these.
- `index.html`: the live desk website (GitHub Pages)
- `console.html`: practice console; `explained.html`: Bitcoin test explained
- `btc_backtest.py`: the original Bitcoin backtest

Educational project, not financial advice.
