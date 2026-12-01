"""Portfolio agent: runs the paper account once a day, after the last market closes.

Order of work, every run:
  1. Value the account at the latest prices (converted to US dollars).
  2. Handle your approvals: read your replies on the GitHub approval Issue,
     re-check limits, then execute or drop each waiting order.
  3. Decide new trades from the checker's VERIFIED stocks only:
       - Sell a holding that fell below its 50-day average, turned negative
         over 3 months, or dropped well out of the global top list.
       - Buy the strongest verified stocks worldwide until we hold
         max_positions stocks, splitting the account evenly.
  4. Risk limits (config/limits.json) are checked in code on every order.
  5. Orders at or under the approval amount run straight away (paper).
     Bigger orders wait for you, listed in a GitHub Issue.
  6. Save the account, the waiting orders and the activity log for the website.

Run:  python agents/portfolio.py                  (full daily run)
      python agents/portfolio.py --approvals-only (just process your replies)
"""

import argparse
import datetime as dt

import github_api
import supabase_api
from common import DATA, FAKE, limits, load, markets, save, today, utcnow

PF_FILE = DATA / "portfolio.json"
PENDING_FILE = DATA / "pending.json"
LEDGER_FILE = DATA / "ledger.json"
CHECKS_FILE = DATA / "checks.json"


class Desk:
    def __init__(self):
        self.L = limits()
        self.M = markets()
        self.now = utcnow().isoformat()
        self.day = str(today())
        self.pf = load(PF_FILE) or {
            "start_date": self.day, "start_value": self.L["account_size_usd"],
            "cash": self.L["account_size_usd"], "positions": {}, "history": [],
            "benchmark": {"ticker": self.L["benchmark_ticker"], "start_price": None},
            "next_id": 1, "realized_pl": 0.0}
        self.pf["demo"] = FAKE
        self.pending = load(PENDING_FILE, [])
        self.ledger = load(LEDGER_FILE, [])
        self.checks = load(CHECKS_FILE, {"verified": {}, "cities": {}})
        self.info, self.bench_price = self._prices()
        self.log_start = len(self.ledger)

    # ------------------------------------------------------------ prices
    def _prices(self):
        info, bench = {}, None
        for city in self.M:
            rep = load(DATA / "signals" / f"{city}.json")
            if not rep or rep.get("fx_to_usd") is None:
                continue
            fx = rep["fx_to_usd"]
            for x in rep["stocks"]:
                info[x["ticker"]] = {**x, "city": city, "price_usd": x["close"] * fx}
            b = rep.get("benchmark")
            if b and b["ticker"] == self.L["benchmark_ticker"]:
                bench = b["close"] * fx
        return info, bench

    def price(self, ticker):
        if ticker in self.info:
            return self.info[ticker]["price_usd"]
        return self.pf["positions"].get(ticker, {}).get("last_price_usd")

    def value(self):
        total = self.pf["cash"]
        for t, pos in self.pf["positions"].items():
            p = self.price(t) or pos["last_price_usd"]
            pos["last_price_usd"] = round(p, 6)
            pos["value_usd"] = round(pos["shares"] * p, 2)
            pos["gain_pct"] = round(pos["value_usd"] / pos["cost_usd"] - 1, 4) if pos["cost_usd"] else 0
            total += pos["value_usd"]
        return round(total, 2)

    # ------------------------------------------------------------ log
    def log(self, status, ticker, city, side, amount, reason, oid=None):
        self.ledger.append({"id": oid, "time": self.now, "ticker": ticker, "city": city,
                            "side": side, "amount_usd": round(amount or 0, 2),
                            "status": status, "reason": reason})

    def trades_today(self):
        return sum(1 for e in self.ledger if e["status"] == "executed" and e["time"][:10] == self.day)

    def new_id(self):
        oid = self.pf["next_id"]
        self.pf["next_id"] += 1
        return oid

    # ------------------------------------------------------------ risk
    def risk_check(self, side, ticker, city, amount, value, kill_switch):
        L = self.L
        if city not in L["allowed_markets"]:
            return f"{city} is not an allowed market"
        if self.trades_today() >= L["max_trades_per_day"]:
            return f"max {L['max_trades_per_day']} trades per day reached"
        if side == "Sell":
            return None
        if kill_switch:
            return "daily loss kill switch is on: no new buys today"
        if amount > L["max_order_usd"] + 0.01:
            return f"over the ${L['max_order_usd']} max order"
        held = self.pf["positions"].get(ticker, {}).get("value_usd", 0)
        if held + amount > value * L["max_per_ticker_pct"] / 100 + 0.01:
            return f"would put over {L['max_per_ticker_pct']}% of the account in one stock"
        if amount * (1 + L["cost_per_trade_pct"] / 100) > self.pf["cash"] + 0.01:
            return "not enough cash"
        return None

    def execute(self, order, value, kill_switch):
        t, side = order["ticker"], order["side"]
        p = self.price(t)
        if p is None:
            return self.log("rejected", t, order["city"], side, order["amount_usd"], "no current price", order["id"])
        if side == "Sell":
            pos = self.pf["positions"].get(t)
            if not pos:
                return self.log("skipped", t, order["city"], side, 0, "no longer held", order["id"])
            amount = pos["shares"] * p
        else:
            amount = order["amount_usd"]
        why = self.risk_check(side, t, order["city"], amount, value, kill_switch)
        if why:
            return self.log("rejected", t, order["city"], side, amount, why, order["id"])

        fee = amount * self.L["cost_per_trade_pct"] / 100
        if side == "Buy":
            pos = self.pf["positions"].setdefault(t, {"city": order["city"], "shares": 0.0,
                                                      "cost_usd": 0.0, "opened": self.day})
            pos["shares"] = round(pos["shares"] + amount / p, 6)
            pos["cost_usd"] = round(pos["cost_usd"] + amount + fee, 2)
            pos["last_price_usd"] = round(p, 6)
            self.pf["cash"] = round(self.pf["cash"] - amount - fee, 2)
        else:
            pos = self.pf["positions"].pop(t)
            self.pf["cash"] = round(self.pf["cash"] + amount - fee, 2)
            self.pf["realized_pl"] = round(self.pf["realized_pl"] + amount - fee - pos["cost_usd"], 2)
        self.log("executed", t, order["city"], side, amount,
                 order.get("done_reason", order["reason"]) + f" (paper fill at {p:,.2f} USD)", order["id"])

    # ------------------------------------------------------------ approvals
    def process_approvals(self, value, kill_switch):
        # Website clicks (Supabase) and GitHub Issue replies both count.
        # If both exist for the same order, the website click wins.
        self.supa_rows = supabase_api.unprocessed()
        web = supabase_api.decisions_by_order(self.supa_rows)
        keep, issues = [], {}
        for o in self.pending:
            issues.setdefault(o.get("issue"), []).append(o)
        for issue, orders in issues.items():
            decisions = github_api.read_decisions(issue, [o["id"] for o in orders])
            decisions.update({i: d for i, d in web.items() if i in {o["id"] for o in orders}})
            left = 0
            for o in orders:
                d = decisions.get(o["id"])
                age = (today() - dt.date.fromisoformat(o["created"])).days
                if d == "approve":
                    o["done_reason"] = "you approved: " + o["reason"]
                    self.execute(o, value, kill_switch)
                elif d == "decline":
                    self.log("declined", o["ticker"], o["city"], o["side"], o["amount_usd"], "you declined", o["id"])
                elif age >= self.L["pending_expires_after_days"]:
                    self.log("expired", o["ticker"], o["city"], o["side"], o["amount_usd"],
                             f"no reply within {self.L['pending_expires_after_days']} days", o["id"])
                else:
                    keep.append(o)
                    left += 1
            if left == 0 and issue:
                github_api.close_issue(issue, "All orders in this issue are handled. See the desk website for results.")
        self.pending = keep

    # ------------------------------------------------------------ decide
    def decide(self, value, kill_switch):
        L = self.L
        verified = self.checks.get("verified", {})
        ranked = sorted((self.info[t] for t in verified
                         if t in self.info and self.info[t]["city"] in L["allowed_markets"]
                         and self.info[t].get("rank")),
                        key=lambda x: -x["momentum_3m"])
        global_rank = {x["ticker"]: i for i, x in enumerate(ranked, 1)}
        waiting = {(o["ticker"], o["side"]) for o in self.pending}
        cooldown = L.get("cooldown_days_after_decline", 5)
        cooling = {e["ticker"] for e in self.ledger
                   if e["side"] == "Buy" and e["status"] in ("declined", "expired")
                   and (today() - dt.date.fromisoformat(e["time"][:10])).days < cooldown}
        orders = []

        # Sells first: they free up cash and cut risk.
        for t, pos in self.pf["positions"].items():
            x = self.info.get(t)
            if not x or (t, "Sell") in waiting:
                continue
            reason = None
            if not x["above_ma"]:
                reason = "fell below its 50-day average"
            elif x["momentum_3m"] <= 0:
                reason = "3-month change turned negative"
            elif t in verified and global_rank.get(t, 999) > 2 * L["max_positions"]:
                reason = "dropped well out of the global top list"
            if reason:
                orders.append({"ticker": t, "city": pos["city"], "side": "Sell",
                               "amount_usd": round(pos["shares"] * x["price_usd"], 2), "reason": reason})

        # Buys: fill empty slots with the strongest verified stocks.
        selling = {o["ticker"] for o in orders}
        held = [t for t in self.pf["positions"] if t not in selling]
        slots = L["max_positions"] - len(held) - sum(1 for o in self.pending if o["side"] == "Buy")
        reserved = sum(o["amount_usd"] for o in self.pending if o["side"] == "Buy")
        cash = self.pf["cash"] + sum(o["amount_usd"] for o in orders) - reserved
        slot_size = value / L["max_positions"]
        if kill_switch and slots > 0:
            self.log("skipped", "—", "—", "Buy", 0, "daily loss kill switch is on: no new buys today")
            slots = 0
        for x in ranked:
            if slots <= 0:
                break
            t = x["ticker"]
            if t in self.pf["positions"] or (t, "Buy") in waiting or t in cooling:
                continue
            amount = min(slot_size, L["max_order_usd"], value * L["max_per_ticker_pct"] / 100,
                         cash / (1 + L["cost_per_trade_pct"] / 100))
            amount = int(amount * 100) / 100
            if amount < L["min_order_usd"]:
                self.log("skipped", t, x["city"], "Buy", amount, "order too small / not enough cash")
                break
            orders.append({"ticker": t, "city": x["city"], "side": "Buy", "amount_usd": amount,
                           "reason": f"#{global_rank[t]} worldwide: {x['momentum_3m'] * 100:+.1f}% over 3 months, above 50-day average"})
            cash -= amount * (1 + L["cost_per_trade_pct"] / 100)
            slots -= 1
        return orders

    # ------------------------------------------------------------ run
    def run(self, approvals_only=False):
        value = self.value()
        prev = [h for h in self.pf["history"] if h["date"] < self.day]
        day_change = value / prev[-1]["value"] - 1 if prev else 0.0
        kill_switch = day_change <= -self.L["daily_loss_kill_switch_pct"] / 100

        self.process_approvals(value, kill_switch)

        new_waiting = []
        if not approvals_only:
            for o in self.decide(value, kill_switch):
                o["id"] = self.new_id()
                o["created"] = self.day
                if o["amount_usd"] <= self.L["approval_over_usd"]:
                    o["done_reason"] = f"${self.L['approval_over_usd']} or less, auto-approved: " + o["reason"]
                    self.execute(o, value, kill_switch)
                else:
                    self.log("proposed", o["ticker"], o["city"], o["side"], o["amount_usd"],
                             f"over ${self.L['approval_over_usd']}, waiting for your approval: " + o["reason"], o["id"])
                    new_waiting.append(o)
            if new_waiting:
                issue = github_api.open_issue(
                    f"Approve paper orders for {self.day} ({len(new_waiting)})", self.issue_body(new_waiting))
                for o in new_waiting:
                    o["issue"] = issue
                self.pending += new_waiting

        value = self.value()
        if self.pf["benchmark"]["start_price"] is None and self.bench_price:
            self.pf["benchmark"]["start_price"] = self.bench_price
        bp = self.pf["benchmark"]["start_price"]
        bench_value = round(self.pf["start_value"] * self.bench_price / bp, 2) if bp and self.bench_price else None
        self.pf["history"] = [h for h in self.pf["history"] if h["date"] != self.day]
        self.pf["history"].append({"date": self.day, "value": value, "benchmark_value": bench_value})
        self.pf["value"] = value
        self.pf["updated_at"] = self.now
        self.log_start -= max(0, len(self.ledger) - 2000)
        self.ledger = self.ledger[-2000:]

        save(PF_FILE, self.pf)
        save(PENDING_FILE, self.pending)
        save(LEDGER_FILE, self.ledger)
        supabase_api.mark_processed(getattr(self, "supa_rows", []))
        self.report(value, day_change, kill_switch, new_waiting)

    def issue_body(self, orders):
        rows = "\n".join(f"| {o['id']} | {o['side']} | {o['ticker']} | {self.M[o['city']]['name']} | "
                         f"${o['amount_usd']:,.2f} | {o['reason']} |" for o in orders)
        ids = " ".join(str(o["id"]) for o in orders)
        return (f"The desk wants to place these **paper** orders. Each is over "
                f"${self.L['approval_over_usd']}, so it needs your OK.\n\n"
                f"| ID | Side | Stock | Market | Amount | Why |\n|---|---|---|---|---|---|\n{rows}\n\n"
                f"**Reply with a comment:**\n- `approve all` or `decline all`\n"
                f"- or pick: `approve {ids.split()[0]}`, `decline {ids.split()[-1]}`\n\n"
                f"Your reply is handled within a few minutes. Orders with no reply expire after "
                f"{self.L['pending_expires_after_days']} days. Only the repo owner's replies count.\n\n"
                f"_Paper trading only: no real money moves._")

    def report(self, value, day_change, kill_switch, new_waiting):
        start = self.pf["start_value"]
        print(f"Account value: ${value:,.2f} ({(value / start - 1) * 100:+.2f}% since {self.pf['start_date']}), "
              f"today {day_change * 100:+.2f}%{'  KILL SWITCH ON' if kill_switch else ''}")
        print(f"Cash ${self.pf['cash']:,.2f}, {len(self.pf['positions'])} positions, "
              f"{len(self.pending)} orders waiting for approval")
        for t, pos in self.pf["positions"].items():
            print(f"  {t:<9} {self.M[pos['city']]['name']:<10} ${pos['value_usd']:>9,.2f}  {pos['gain_pct'] * 100:+.1f}%")
        for e in self.ledger[self.log_start:]:
            print(f"  [{e['status']}] {e['side']} {e['ticker']} ${e['amount_usd']:,.2f}: {e['reason']}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--approvals-only", action="store_true")
    Desk().run(p.parse_args().approvals_only)


if __name__ == "__main__":
    main()
