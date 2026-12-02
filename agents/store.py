"""Where each member's private desk lives: the Supabase database.

The desk (GitHub Actions) talks to Supabase with the secret key from the
GitHub secret SUPABASE_SECRET_KEY. The project URL comes from config/site.json.

For tests, DESK_TEST_STORE=path/to/file.json swaps in a local file that
behaves the same way, so everything can be checked without the internet.
"""

import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from common import CONFIG, load

TABLES = ("members", "accounts", "orders", "ledger", "decisions", "settings", "control")


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


class SupabaseStore:
    def __init__(self):
        self.key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
        self.url = (load(CONFIG / "site.json", {}) or {}).get("supabase_url", "").rstrip("/")
        if not self.key or not self.url:
            raise SystemExit("SUPABASE_SECRET_KEY secret or config/site.json supabase_url is missing.")

    def _call(self, method, table, params=None, body=None, prefer=None):
        q = ("?" + urllib.parse.urlencode(params, safe=",.()*:")) if params else ""
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        if self.key.startswith("eyJ"):          # older JWT-style service_role key
            headers["Authorization"] = f"Bearer {self.key}"
        if prefer:
            headers["Prefer"] = prefer
        req = urllib.request.Request(f"{self.url}/rest/v1/{table}{q}", method=method, headers=headers,
                                     data=json.dumps(body, default=str).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Supabase {method} {table} failed: {e.code} {e.read()[:300]!r}") from None

    # members
    def approved_members(self):
        return self._call("GET", "members", {"status": "eq.approved", "select": "user_id,email,role,start_cash,reset_requested",
                                             "order": "requested_at.asc"}) or []

    def admin_member(self):
        rows = self._call("GET", "members", {"role": "eq.admin", "status": "eq.approved",
                                             "select": "user_id,start_cash", "order": "requested_at.asc"}) or []
        return rows[0] if rows else None

    # personal settings (approval amount, email alerts); None if never saved
    def settings(self, uid):
        rows = self._call("GET", "settings", {"user_id": f"eq.{uid}", "select": "*"}) or []
        return rows[0] if rows else None

    def pause(self, uid, reason):
        self._call("POST", "settings", {"on_conflict": "user_id"},
                   [{"user_id": uid, "paused": True, "paused_reason": reason, "updated_at": now_iso()}],
                   prefer="resolution=merge-duplicates,return=minimal")

    def all_paused(self):
        rows = self._call("GET", "control", {"id": "eq.1", "select": "all_paused"}) or []
        return bool(rows and rows[0]["all_paused"])

    def reset_member(self, uid):
        """Wipe a member's desk so the next run starts it fresh with their starting cash."""
        for table in ("orders", "ledger", "accounts"):
            self._call("DELETE", table, {"user_id": f"eq.{uid}"}, prefer="return=minimal")
        self._call("PATCH", "members", {"user_id": f"eq.{uid}"}, {"reset_requested": False}, prefer="return=minimal")

    # accounts
    def account(self, uid):
        rows = self._call("GET", "accounts", {"user_id": f"eq.{uid}", "select": "data"}) or []
        return rows[0]["data"] if rows else None

    def save_account(self, uid, data):
        self._call("POST", "accounts", {"on_conflict": "user_id"},
                   [{"user_id": uid, "data": data, "updated_at": now_iso()}],
                   prefer="resolution=merge-duplicates,return=minimal")

    # orders
    def pending_orders(self, uid):
        return self._call("GET", "orders", {"user_id": f"eq.{uid}", "status": "eq.pending",
                                            "select": "*", "order": "order_id.asc"}) or []

    def upsert_orders(self, rows):
        if rows:
            self._call("POST", "orders", {"on_conflict": "user_id,order_id"}, rows,
                       prefer="resolution=merge-duplicates,return=minimal")

    # ledger
    def recent_ledger(self, uid, since_iso):
        return self._call("GET", "ledger", {"user_id": f"eq.{uid}", "time": f"gte.{since_iso}",
                                            "select": "*", "order": "time.asc"}) or []

    def insert_ledger(self, rows):
        if rows:
            self._call("POST", "ledger", None, rows, prefer="return=minimal")

    # decisions
    def unprocessed_decisions(self):
        return self._call("GET", "decisions", {"processed_at": "is.null", "select": "*",
                                               "order": "decided_at.asc"}) or []

    def mark_processed(self, ids):
        if ids:
            self._call("PATCH", "decisions", {"id": f"in.({','.join(str(int(i)) for i in ids)})"},
                       {"processed_at": now_iso()}, prefer="return=minimal")


class FileStore:
    """Test stand-in with the same methods, kept in one JSON file."""

    def __init__(self, path):
        self.path = path
        self.db = load(path) or {t: [] for t in TABLES}
        for t in TABLES:
            self.db.setdefault(t, [])

    def _save(self):
        with open(self.path, "w") as f:
            json.dump(self.db, f, indent=1, default=str)

    def approved_members(self):
        return [m for m in self.db["members"] if m["status"] == "approved"]

    def admin_member(self):
        return next((m for m in self.db["members"] if m["role"] == "admin" and m["status"] == "approved"), None)

    def settings(self, uid):
        return next((x for x in self.db["settings"] if x["user_id"] == uid), None)

    def pause(self, uid, reason):
        row = self.settings(uid)
        if not row:
            row = {"user_id": uid}
            self.db["settings"].append(row)
        row.update({"paused": True, "paused_reason": reason})
        self._save()

    def all_paused(self):
        return bool(self.db["control"] and self.db["control"][0].get("all_paused"))

    def reset_member(self, uid):
        for t in ("orders", "ledger", "accounts"):
            self.db[t] = [r for r in self.db[t] if r["user_id"] != uid]
        for m in self.db["members"]:
            if m["user_id"] == uid:
                m["reset_requested"] = False
        self._save()

    def account(self, uid):
        return next((a["data"] for a in self.db["accounts"] if a["user_id"] == uid), None)

    def save_account(self, uid, data):
        self.db["accounts"] = [a for a in self.db["accounts"] if a["user_id"] != uid]
        self.db["accounts"].append({"user_id": uid, "data": data, "updated_at": now_iso()})
        self._save()

    def pending_orders(self, uid):
        return sorted((o for o in self.db["orders"] if o["user_id"] == uid and o["status"] == "pending"),
                      key=lambda o: o["order_id"])

    def upsert_orders(self, rows):
        for r in rows:
            self.db["orders"] = [o for o in self.db["orders"]
                                 if not (o["user_id"] == r["user_id"] and o["order_id"] == r["order_id"])]
            self.db["orders"].append(r)
        self._save()

    def recent_ledger(self, uid, since_iso):
        return [e for e in self.db["ledger"] if e["user_id"] == uid and e["time"] >= since_iso]

    def insert_ledger(self, rows):
        start = len(self.db["ledger"])
        for i, r in enumerate(rows):
            self.db["ledger"].append({"id": start + i + 1, **r})
        self._save()

    def unprocessed_decisions(self):
        return [d for d in self.db["decisions"] if not d.get("processed_at")]

    def mark_processed(self, ids):
        for d in self.db["decisions"]:
            if d["id"] in ids:
                d["processed_at"] = now_iso()
        self._save()


def get_store():
    path = os.environ.get("DESK_TEST_STORE")
    return FileStore(path) if path else SupabaseStore()
