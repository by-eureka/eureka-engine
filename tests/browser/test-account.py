#!/usr/bin/env python3
"""Create or delete a throwaway Supabase account for the signed-in browser scenario.

    python3 tests/browser/test-account.py create   -> prints "<user_id> <email> <password>"
    python3 tests/browser/test-account.py delete <user_id>

Uses the Supabase admin API with the service key the gateway uses (SUPABASE_SERVICE_KEY_FILE
in gateway.env). Deleting the user cascades to its runs, files, projects, keys and notes.
"""
import json, os, pathlib, secrets, sys, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
URL = "https://oqbbhjzhxcjpbaajvvzn.supabase.co"

def service_key():
    env = dict(l.split("=", 1) for l in (ROOT / "gateway.env").read_text().splitlines() if "=" in l and not l.startswith("#"))
    return pathlib.Path(env["SUPABASE_SERVICE_KEY_FILE"].strip().strip('"')).read_text().strip()

def call(method, path, body=None):
    key = service_key()
    req = urllib.request.Request(URL + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")

if sys.argv[1] == "create":
    email = f"playwright-{int(time.time())}@by-eureka.org"
    password = secrets.token_urlsafe(18)
    u = call("POST", "/auth/v1/admin/users", {"email": email, "password": password, "email_confirm": True,
                                              "user_metadata": {"purpose": "browser test"}})
    print(u["id"], email, password)
elif sys.argv[1] == "delete":
    call("DELETE", f"/auth/v1/admin/users/{sys.argv[2]}")
    print("deleted", sys.argv[2])
