"""Portfolio agent: runs every approved member's private paper desk.

Once a day (after the last market closes), for EACH approved member:
  1. Value their account at the latest prices (in US dollars).
  2. Apply their Approve / Decline clicks from the website.
  3. Decide new trades from the checker's VERIFIED stocks only:
       - Sell a holding that fell below its 50-day average, turned negative
         over 3 months, or dropped well out of the global top list.
       - Buy the strongest verified stocks worldwide until the account holds
         max_positions stocks, splitting it evenly.
  4. Check every order against the hard limits (config/limits.json).
  5. Orders at or under the approval amount run straight away (paper);
     bigger ones wait for that member's approval on the website.
  6. Save everything to Supabase, where only that member can read it.

PRIVACY: this repo and its Actions logs are public, so this script prints
only totals, never anyone's stocks, amounts or emails.

Run:  python agents/portfolio.py                  (full daily run)
      python agents/portfolio.py --approvals-only (just apply clicks)
"""

import argparse
import datetime as dt

from common import DATA, FAKE, limits, load, markets, today, utcnow
from store import get_store

LEDGER_LOOKBACK_DAYS = 10   # enough for "trades today" and the decline cooldown


class Shared:
    """Market data shared by every desk: prices, verified picks, benchmark."""

    def __init__(self):
        self.L = limits()
        self.M = markets()
        self.checks = load(DATA / "checks.json", {"verified": {}})
        self.info, self.bench_price = {}, None
        for city in self.M:
            rep = load(DATA / "signals" / f"{city}.json")
            if not rep or rep.get("fx_to_usd") is None:
                continue
            fx = rep["fx_to_usd"]
            for x in rep["stocks"]:
                self.info[x["ticker"]] = {**x, "city": city, "price_usd": x["close"] * fx}
            b = rep.get("benchmark")
            if b and b["ticker"] == self.L["benchmark_ticker"]:
                self.bench_price = b["close"] * fx


class Desk:
    def __init__(self, member, sh, store, clicks):
        self.uid = member["user_id"]
        self.sh, self.store, self.clicks = sh, store, clicks
        self.L, self.M, self.info = sh.L, sh.M, sh.info
        self.now = utcnow().isoformat()
        self.day = str(today())
        start = float(member.get("start_cash") or self.L["account_size_usd"])
        self.pf = store.account(self.uid) or {
            "start_date": self.day, "start_value": start, "cash": start, "positions": {},
            "history": [], "benchmark": {"ticker": self.L["benchmark_ticker"], "start_price": None},
            "next_id": 1, "realized_pl": 0.0}
        self.pf["demo"] = FAKE
        self.pending = [{**o, "id": o["order_id"]} for o in store.pending_orders(self.uid)]
        since = (utcnow() - dt.timedelta(days=LEDGER_LOOKBACK_DAYS)).isoformat()
        self.ledger = [{**e, "id": e.get("order_id")} for e in store.recent_ledger(self.uid, since)]
        self.log_start = len(self.ledger)
        self.resolved = []
        self.counts = {"executed": 0, "proposed": 0, "rejected": 0, "declined": 0, "expired": 0, "skipped": 0}

    # ------------------------------------------------------------ prices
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
        self.ledger.append({"id": oid, "time": self.now, "ticker": ticker, "city": city, "side": side,
                            "amount_usd": round(amount or 0, 2), "status": status, "reason": reason})
        self.counts[status] = self.counts.get(status, 0) + 1
        return status

    def trades_today(self):
        return sum(1 for e in self.ledger if e["status"] == "executed" and str(e["time"])[:10] == self.day)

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
            amount = float(order["amount_usd"])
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
        return self.log("executed", t, order["city"], side, amount,
                        order.get("done_reason", order["reason"]) + f" (paper fill at {p:,.2f} USD)", order["id"])

    # ------------------------------------------------------------ approvals
    def process_approvals(self, value, kill_switch):
        keep = []
        for o in self.pending:
            d = self.clicks.get(o["id"])
            age = (today() - dt.date.fromisoformat(str(o["created"])[:10])).days
            if d == "approve":
                o["done_reason"] = "you approved: " + o["reason"]
                o["status"] = self.execute(o, value, kill_switch)
            elif d == "decline":
                o["status"] = self.log("declined", o["ticker"], o["city"], o["side"], o["amount_usd"],
                                       "you declined", o["id"])
            elif age >= self.L["pending_expires_after_days"]:
                o["status"] = self.log("expired", o["ticker"], o["city"], o["side"], o["amount_usd"],
                                       f"no reply within {self.L['pending_expires_after_days']} days", o["id"])
            else:
                keep.append(o)
                continue
            o["resolved_at"] = self.now
            self.resolved.append(o)
        self.pending = keep

    # ------------------------------------------------------------ decide
    def decide(self, value, kill_switch):
        L = self.L
        verified = self.sh.checks.get("verified", {})
        ranked = sorted((self.info[t] for t in verified
                         if t in self.info and self.info[t]["city"] in L["allowed_markets"]
                         and self.info[t].get("rank")),
                        key=lambda x: -x["momentum_3m"])
        global_rank = {x["ticker"]: i for i, x in enumerate(ranked, 1)}
        waiting = {(o["ticker"], o["side"]) for o in self.pending}
        cooldown = L.get("cooldown_days_after_decline", 5)
        cooling = {e["ticker"] for e in self.ledger
                   if e["side"] == "Buy" and e["status"] in ("declined", "expired")
                   and (today() - dt.date.fromisoformat(str(e["time"])[:10])).days < cooldown}
        orders = []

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

        selling = {o["ticker"] for o in orders}
        held = [t for t in self.pf["positions"] if t not in selling]
        slots = L["max_positions"] - len(held) - sum(1 for o in self.pending if o["side"] == "Buy")
        reserved = sum(float(o["amount_usd"]) for o in self.pending if o["side"] == "Buy")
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
                    o["status"] = "pending"
                    new_waiting.append(o)

        value = self.value()
        bench = self.pf["benchmark"]
        if bench["start_price"] is None and self.sh.bench_price:
            bench["start_price"] = self.sh.bench_price
        bp = bench["start_price"]
        bench_value = round(self.pf["start_value"] * self.sh.bench_price / bp, 2) if bp and self.sh.bench_price else None
        self.pf["history"] = [h for h in self.pf["history"] if h["date"] != self.day]
        self.pf["history"].append({"date": self.day, "value": value, "benchmark_value": bench_value})
        self.pf["value"] = value
        self.pf["updated_at"] = self.now

        self.save(new_waiting)
        return self.counts

    def save(self, new_waiting):
        self.store.save_account(self.uid, self.pf)
        self.store.upsert_orders([self._order_row(o) for o in self.resolved + new_waiting])
        self.store.insert_ledger([{"user_id": self.uid, "order_id": e["id"], "time": e["time"], "ticker": e["ticker"],
                                   "city": e["city"], "side": e["side"], "amount_usd": e["amount_usd"],
                                   "status": e["status"], "reason": e["reason"]}
                                  for e in self.ledger[self.log_start:]])

    def _order_row(self, o):
        return {"user_id": self.uid, "order_id": o["id"], "ticker": o["ticker"], "city": o["city"],
                "side": o["side"], "amount_usd": o["amount_usd"], "reason": o["reason"],
                "created": str(o["created"])[:10], "status": o["status"], "resolved_at": o.get("resolved_at")}


def clicks_by_member(rows):
    """{user_id: {order_id: 'approve' | 'decline'}}; the latest click wins."""
    out = {}
    for r in rows:
        if r.get("decided_by"):
            out.setdefault(r["decided_by"], {})[int(r["order_id"])] = r["decision"]
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--approvals-only", action="store_true")
    approvals_only = p.parse_args().approvals_only

    store = get_store()
    sh = Shared()
    clicks_rows = store.unprocessed_decisions()
    clicks = clicks_by_member(clicks_rows)
    members = store.approved_members()

    totals, failed = {}, 0
    waiting_move = (DATA / "portfolio.json").exists()   # old public desk not moved yet
    for m in members:
        if waiting_move and m.get("role") == "admin" and store.account(m["user_id"]) is None:
            print("Skipping the admin desk until the one-time move to Supabase has run.")
            continue
        try:
            counts = Desk(m, sh, store, clicks.get(m["user_id"], {})).run(approvals_only)
            for k, v in counts.items():
                totals[k] = totals.get(k, 0) + v
        except Exception as exc:      # one desk's problem must not stop the others
            failed += 1
            print(f"A desk failed: {type(exc).__name__}: {str(exc)[:200]}")
    store.mark_processed([r["id"] for r in clicks_rows])

    # Totals only: Actions logs are public.
    print(f"{'Approvals run' if approvals_only else 'Daily run'}: {len(members)} desk(s), "
          f"{len(clicks_rows)} click(s) applied, {failed} failed")
    print("Orders: " + ", ".join(f"{k} {v}" for k, v in totals.items() if v) if any(totals.values())
          else "Orders: none")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
