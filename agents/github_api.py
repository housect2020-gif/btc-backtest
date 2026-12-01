"""Tiny GitHub helper for approvals: opens an Issue listing orders that need
your OK, and reads your replies ("approve all", "decline 12", ...).

Only comments written by the repository owner count, so nobody else can
approve trades even though the repo is public.

Outside GitHub Actions (no GITHUB_TOKEN) it does nothing, except in tests,
where DESK_TEST_COMMENTS points to a JSON file of fake comments.
"""

import json
import os
import re
import urllib.request

TOKEN = os.environ.get("GITHUB_TOKEN")
REPO = os.environ.get("GITHUB_REPOSITORY")            # e.g. housect2020-gif/btc-backtest
OWNER = (os.environ.get("GITHUB_REPOSITORY_OWNER") or "").lower()
API = "https://api.github.com"

COMMAND = re.compile(r"^\s*(approve|decline)\s+(all|[#\d,\s]+)\s*$", re.I | re.M)


def enabled():
    return bool(TOKEN and REPO)


def _call(method, path, body=None):
    req = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or "null")


def read_decisions(issue_number, order_ids):
    """Return {order_id: 'approve' | 'decline'} from the owner's comments."""
    if os.environ.get("DESK_TEST_COMMENTS"):
        with open(os.environ["DESK_TEST_COMMENTS"]) as f:
            texts = json.load(f).get(str(issue_number), [])
    elif enabled() and issue_number:
        comments = _call("GET", f"/repos/{REPO}/issues/{issue_number}/comments?per_page=100") or []
        texts = [c["body"] for c in comments if c["user"]["login"].lower() == OWNER]
    else:
        return {}

    decisions = {}
    for text in texts:                      # oldest first; later replies win
        for verb, target in COMMAND.findall(text):
            verb = verb.lower()
            ids = order_ids if target.lower() == "all" else [int(n) for n in re.findall(r"\d+", target)]
            for i in ids:
                if i in order_ids:
                    decisions[i] = verb
    return decisions


def open_issue(title, body):
    if os.environ.get("DESK_TEST_COMMENTS"):
        print(f"(Test: would open issue '{title}')")
        return 1
    if not enabled():
        print(f"(No GitHub token: would open issue '{title}')")
        return None
    return _call("POST", f"/repos/{REPO}/issues", {"title": title, "body": body})["number"]


def close_issue(number, note):
    if os.environ.get("DESK_TEST_COMMENTS"):
        print(f"(Test: would close issue #{number}: {note})")
        return
    if not enabled() or not number:
        return
    _call("POST", f"/repos/{REPO}/issues/{number}/comments", {"body": note})
    _call("PATCH", f"/repos/{REPO}/issues/{number}", {"state": "closed"})
