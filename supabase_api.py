"""Reads your Approve / Decline clicks from Supabase (saved by the "decide"
edge function) and marks them as handled once the desk has used them.

Needs the GitHub secret SUPABASE_SECRET_KEY. The project URL comes from
config/site.json. Without the key it quietly does nothing, so the GitHub
Issue approvals keep working on their own.
"""

import datetime as dt
import json
import os
import urllib.parse
import urllib.request

from common import CONFIG, load

KEY = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
URL = (load(CONFIG / "site.json", {}) or {}).get("supabase_url", "").rstrip("/")
TEST_FILE = os.environ.get("DESK_TEST_SUPABASE")   # tests only


def enabled():
    return bool(TEST_FILE or (KEY and URL))


def _headers():
    h = {"apikey": KEY, "Content-Type": "application/json"}
    if KEY.startswith("eyJ"):            # older "service_role" keys are JWTs
        h["Authorization"] = f"Bearer {KEY}"
    return h


def _call(method, path, body=None):
    req = urllib.request.Request(
        f"{URL}/rest/v1/{path}", method=method, headers=_headers(),
        data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def unprocessed():
    """Return the list of decision rows the desk hasn't handled yet, oldest first."""
    if TEST_FILE:
        with open(TEST_FILE) as f:
            return [r for r in json.load(f) if not r.get("processed_at")]
    if not enabled():
        return []
    try:
        return _call("GET", "decisions?processed_at=is.null&select=*&order=decided_at.asc") or []
    except Exception as exc:
        print(f"Could not read approvals from Supabase ({exc}); using GitHub Issue replies only.")
        return []


def decisions_by_order(rows):
    """{order_id: 'approve' | 'decline'}: the latest click wins."""
    out = {}
    for r in rows:
        out[int(r["order_id"])] = r["decision"]
    return out


def mark_processed(rows):
    if not rows:
        return
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    if TEST_FILE:
        with open(TEST_FILE) as f:
            data = json.load(f)
        done = {r["id"] for r in rows}
        for r in data:
            if r["id"] in done:
                r["processed_at"] = now
        with open(TEST_FILE, "w") as f:
            json.dump(data, f)
        return
    ids = ",".join(str(int(r["id"])) for r in rows)
    try:
        _call("PATCH", f"decisions?id=in.({urllib.parse.quote(ids)})", {"processed_at": now})
    except Exception as exc:
        print(f"Could not mark Supabase decisions as handled ({exc}).")
