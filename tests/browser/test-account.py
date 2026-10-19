#!/usr/bin/env python3
"""Create or delete a throwaway Supabase account for the signed-in browser scenario.

    python3 tests/browser/test-account.py create   -> prints "<user_id> <email> <password>"
    python3 tests/browser/test-account.py delete <user_id>
    python3 tests/browser/test-account.py cleanup          # remove leftovers

Uses the Supabase admin API with the service key the gateway uses (SUPABASE_SERVICE_KEY_FILE
in gateway.env). Deleting the user cascades to its runs, files, projects, keys and notes.
"""
import json, os, pathlib, secrets, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
URL = "https://oqbbhjzhxcjpbaajvvzn.supabase.co"

def service_key():
    env = dict(l.split("=", 1) for l in (ROOT / "gateway.env").read_text().splitlines() if "=" in l and not l.startswith("#"))
    return pathlib.Path(env["SUPABASE_SERVICE_KEY_FILE"].strip().strip('"')).read_text().strip()

def call(method, path, body=None):
    key = service_key()
    req = urllib.request.Request(URL + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    for attempt in range(4):   # the admin API answers 500 now and then; retry
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            print(f"admin API {e.code} on {method} {path}: {detail}", file=sys.stderr, flush=True)
            if e.code < 500 or attempt == 3:
                raise SystemExit(f"admin API {e.code}: {detail}")
            time.sleep(3 * (attempt + 1))

if sys.argv[1] == "create":
    email = f"playwright-{int(time.time())}-{secrets.token_hex(3)}@by-eureka.org"
    password = secrets.token_urlsafe(18)
    u = call("POST", "/auth/v1/admin/users", {"email": email, "password": password, "email_confirm": True,
                                              "user_metadata": {"purpose": "browser test"}})
    print(u["id"], email, password)
elif sys.argv[1] == "cleanup":   # delete every leftover playwright-* account
    for u in call("GET", "/auth/v1/admin/users?per_page=200")["users"]:
        if u["email"].startswith("playwright-"):
            call("DELETE", f"/auth/v1/admin/users/{u['id']}"); print("deleted", u["email"])
elif sys.argv[1] == "delete":
    call("DELETE", f"/auth/v1/admin/users/{sys.argv[2]}")
    print("deleted", sys.argv[2])
