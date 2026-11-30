"""REQUIRE_TACC=1: tools run only for the admin token or an account linked to a TACC identity.

    python3 -m unittest tests.test_require_tacc -v
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from gateway import config
from gateway.auth import Authenticator, Identity
from tests.test_gateway import ROOT, free_port


class Linked(unittest.TestCase):
    def authenticator(self, rows_by_user, key="service"):
        settings = config.load({"ENVIRONMENTS_FILE": "gateway/environments_test.json", "REQUIRE_TACC": "1",
                                "SUPABASE_SERVICE_KEY_FILE": "/nonexistent", "ADMIN_TOKEN_FILE": "/nonexistent"})
        settings.supabase_service_key = key
        auth = Authenticator(settings)
        self.asked = []

        def rest(method, path, body=None):
            self.asked.append(path)
            user = path.split("user_id=eq.")[1].split("&")[0]
            if rows_by_user is None:
                raise urllib.error.URLError("down")
            return rows_by_user.get(user, [])
        auth._rest = rest
        return auth

    def test_only_accounts_with_a_tacc_identity(self):
        auth = self.authenticator({"u1": [{"username": "alice"}]})
        self.assertTrue(auth.tacc(Identity("user", "u1", "u1")))
        self.assertTrue(auth.tacc(Identity("key", "k1", "u1")))      # an API key of that account
        self.assertFalse(auth.tacc(Identity("user", "u2", "u2")))    # a GitHub or email account
        self.assertFalse(auth.tacc(Identity("anon", "203.0.113.5")))
        self.assertTrue(auth.tacc(Identity("admin", "admin")))
        self.assertEqual(len(self.asked), 2)                          # u1 was cached

    def test_refuses_when_supabase_cannot_be_asked(self):
        self.assertFalse(self.authenticator(None).tacc(Identity("user", "u1", "u1")))
        self.assertFalse(self.authenticator({"u1": [{"username": "a"}]}, key=None).tacc(Identity("user", "u1", "u1")))


class Server(unittest.TestCase):
    def test_anonymous_tool_runs_are_refused_and_the_catalog_stays_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            port = free_port()
            env = {**os.environ, "HOST": "127.0.0.1", "PORT": str(port), "WORKER_BACKEND": "subprocess",
                   "WORKER_COMMAND": f"{sys.executable} gateway/fake_worker.py --env {{env}}",
                   "ENVIRONMENTS_FILE": "gateway/environments_test.json", "DATA_DIR": tmp, "REQUIRE_TACC": "1",
                   "SUPABASE_SERVICE_KEY_FILE": tmp + "/missing.key", "ADMIN_TOKEN_FILE": tmp + "/missing.token"}
            server = subprocess.Popen([sys.executable, "-m", "gateway.server"], cwd=ROOT, env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                base = f"http://127.0.0.1:{port}"
                for _ in range(300):
                    try:
                        urllib.request.urlopen(base + "/v1/tools", timeout=2).read()
                        break
                    except OSError:
                        time.sleep(0.1)
                tool = next(iter(json.load(urllib.request.urlopen(base + "/v1/tools", timeout=5))))
                for headers in ({}, {"Authorization": "Bearer not-a-key"}):
                    request = urllib.request.Request(f"{base}/api/v1/{tool}", data=b'{"content": "", "environment": "x"}',
                                                     headers={"Content-Type": "application/json", **headers})
                    with self.assertRaises(urllib.error.HTTPError) as refused:
                        urllib.request.urlopen(request, timeout=10)
                    self.assertEqual(refused.exception.code, 401)
            finally:
                server.terminate()
                server.wait(timeout=20)


if __name__ == "__main__":
    unittest.main()
