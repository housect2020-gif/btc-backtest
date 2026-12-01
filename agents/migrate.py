"""One-time move of the original single desk (data/portfolio.json,
data/pending.json, data/ledger.json in the public repo) into the admin's
private desk in Supabase. Afterwards the workflow deletes those files.

Refuses to run if the admin already has a desk in Supabase, so it can't
overwrite anything.
"""

from common import DATA, load
from store import get_store


def main():
    store = get_store()
    admin = store.admin_member()
    if not admin:
        raise SystemExit("No approved admin yet. Sign in on the website first, then run this again.")
    uid = admin["user_id"]
    if store.account(uid):
        raise SystemExit("The admin already has a desk in Supabase; nothing was changed.")

    pf = load(DATA / "portfolio.json")
    if not pf:
        raise SystemExit("No data/portfolio.json to move; nothing was changed.")
    pending = load(DATA / "pending.json", [])
    ledger = load(DATA / "ledger.json", [])

    store.save_account(uid, pf)
    store.upsert_orders([{"user_id": uid, "order_id": o["id"], "ticker": o["ticker"], "city": o["city"],
                          "side": o["side"], "amount_usd": o["amount_usd"], "reason": o["reason"],
                          "created": o["created"], "status": "pending", "resolved_at": None}
                         for o in pending])
    store.insert_ledger([{"user_id": uid, "order_id": e.get("id"), "time": e["time"], "ticker": e["ticker"],
                          "city": e["city"], "side": e["side"], "amount_usd": e["amount_usd"],
                          "status": e["status"], "reason": e["reason"]} for e in ledger])
    print(f"Moved the desk into Supabase: {len(pf.get('positions', {}))} position(s), "
          f"{len(pending)} waiting order(s), {len(ledger)} log entries.")


if __name__ == "__main__":
    main()
