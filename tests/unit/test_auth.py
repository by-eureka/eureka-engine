"""Exercise identity and quota decisions with a deterministic clock and local HTTP fixtures."""
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import io
import json
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from gateway.auth import Authenticator, Identity, Limiter
from gateway.config import load


class GatewayIdentities(unittest.TestCase):
    def setUp(self):
        settings = load({"DATA_DIR": self.enterContext(TemporaryDirectory()),
                         "ENVIRONMENTS_FILE": "gateway/environments_test.json",
                         "ADMIN_TOKEN_FILE": os.devnull, "SUPABASE_SERVICE_KEY_FILE": os.devnull,
                         "SUPABASE_URL": "http://auth.invalid", "SUPABASE_ANON_KEY": "fixture-public"})
        self.settings = replace(settings, admin_token="fixture-admin", supabase_service_key="fixture-service")
        self.auth = Authenticator(self.settings)
        self.now = 10.
        self.enterContext(patch("gateway.auth.time.monotonic", side_effect=lambda: self.now))
        self.responses = []
        self.calls = []
        self.enterContext(patch("gateway.auth.urllib.request.urlopen", side_effect=self.transport))
        thread = self.enterContext(patch("gateway.auth.threading.Thread"))

        def schedule(target, args, daemon):
            self.assertTrue(daemon)
            return SimpleNamespace(start=lambda: target(*args))

        thread.side_effect = schedule

    def transport(self, request, timeout):
        self.assertEqual(timeout, 15)
        self.assertTrue(request.full_url.startswith(self.settings.supabase_url + "/"))
        self.calls.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(json.dumps(response).encode() if response is not None else b"")

    def test_first_key_use_and_cached_reuse_write_activity_once_per_minute(self):
        key = "fixture-user-key"
        digest = sha256(key.encode()).hexdigest()
        expected = Identity("key", "key-id", "owner")
        row = [{"id": "key-id", "user_id": "owner"}]
        self.responses = [row, None, row, None]
        self.assertEqual(self.auth.identify(key, "client"), expected)
        self.assertEqual(len(self.calls), 2)
        self.now += 59
        self.assertEqual(self.auth.identify(key, "another-client"), expected)
        self.assertEqual(len(self.calls), 2)
        self.now += 1
        self.assertEqual(self.auth.identify(key, "client"), expected)
        self.assertEqual([r.method for r in self.calls], ["GET", "PATCH"] * 2)
        for req in self.calls[::2]:
            self.assertEqual(req.selector, "/rest/v1/engine_api_keys?key_hash=eq." + digest
                             + "&revoked=is.false&select=id,user_id&limit=1")
            self.assertEqual(req.get_header("Apikey"), "fixture-service")
            self.assertIsNone(req.get_header("Authorization"))
        for req in self.calls[1::2]:
            self.assertEqual(req.selector, "/rest/v1/engine_api_keys?id=eq.key-id")
            self.assertIsNotNone(datetime.fromisoformat(json.loads(req.data)["last_used_at"]).tzinfo)

    def test_session_lookup_uses_the_user_token_and_a_distinct_public_key(self):
        self.auth = Authenticator(replace(self.settings, supabase_service_key="eyJfixture-service"))
        self.responses = [[], {"id": "owner"}]
        self.assertEqual(self.auth.identify("eyJfixture-session", "client"), Identity("user", "owner", "owner"))
        lookup, session = self.calls
        self.assertEqual(lookup.get_header("Authorization"), "Bearer eyJfixture-service")
        self.assertEqual(session.selector, "/auth/v1/user")
        self.assertEqual(session.get_header("Apikey"), "fixture-public")
        self.assertEqual(session.get_header("Authorization"), "Bearer eyJfixture-session")

    def test_negative_token_lookup_is_cached_but_anonymous_identity_follows_the_client(self):
        self.responses = [[], [], {"id": "signed-in"}]
        for client in ["first", "second"]:
            self.assertEqual(self.auth.identify("unknown", client), Identity("anon", client))
        self.assertEqual(len(self.calls), 1)
        self.now += 60
        self.assertEqual(self.auth.identify("eyJfixture", "first"), Identity("user", "signed-in", "signed-in"))
        self.assertEqual(len(self.auth.cache), 1)

    def test_absent_expired_or_unreadable_user_responses_use_anonymous_limits(self):
        with self.assertLogs("auth", level="WARNING"):
            auth = Authenticator(replace(self.settings, require_tacc=True, supabase_service_key=None))
        cases = [None, {}, HTTPError("fixture", 401, "expired", {}, None),
                 HTTPError("fixture", 403, "refused", {}, None), HTTPError("fixture", 404, "absent", {}, None),
                 HTTPError("fixture", 503, "busy", {}, None), URLError("offline")]
        for index, reply in enumerate(cases):
            with self.subTest(reply=reply):
                self.responses = [reply]
                self.assertEqual(auth.identify("eyJ" + str(index), "visitor"), Identity("anon", "visitor"))
        self.assertEqual(auth.identify("unrecognized", "visitor"), Identity("anon", "visitor"))
        self.assertFalse(auth.tacc(Identity("user", "visitor", "visitor")))

    def test_activity_write_failure_preserves_the_resolved_identity(self):
        self.now = 100
        self.responses = [[{"id": "key-id"}], URLError("offline")]
        with self.assertLogs("auth", level="WARNING") as captured:
            self.assertEqual(self.auth.identify("key", "client"), Identity("key", "key-id"))
        self.assertIn("last_used_at", captured.output[0])

    def test_linkage_cache_expires_and_a_temporary_lookup_failure_can_be_retried(self):
        user = Identity("user", "user-id", "user-id")
        key = Identity("key", "key-id", "user-id")
        self.responses = [[], URLError("offline"), [{"username": "linked"}]]
        self.assertFalse(self.auth.tacc(user))
        self.assertFalse(self.auth.tacc(key))
        self.now += 60
        with self.assertLogs("auth", level="WARNING"):
            self.assertFalse(self.auth.tacc(key))
        self.assertTrue(self.auth.tacc(user))
        self.assertTrue(self.auth.tacc(key))
        self.assertTrue(all(r.selector == "/rest/v1/tapis_tokens?user_id=eq.user-id&select=username&limit=1"
                            for r in self.calls))

    def test_full_linkage_cache_can_refresh_without_losing_the_new_user(self):
        self.auth.linked = {str(n): (0, False) for n in range(10001)}
        self.responses = [[{"username": "current"}]]
        self.assertTrue(self.auth.tacc(Identity("user", "current", "current")))
        self.assertEqual(set(self.auth.linked), {"current"})

    def test_each_identity_receives_its_configured_timeout_rate_and_concurrency(self):
        admin = self.auth.identify("fixture-admin", "client")
        anon = self.auth.identify(None, "client")
        self.assertTrue(self.auth.tacc(admin))
        self.assertFalse(self.auth.tacc(anon))
        for person, timeout, slots, rate, label in [
            (admin, self.settings.admin_max_timeout, None, None, "admin"),
            (Identity("key", "owned"), self.settings.max_timeout, self.settings.auth_concurrency, self.settings.auth_rate_limit, "key:owned"),
            (anon, self.settings.max_timeout, self.settings.anon_concurrency, self.settings.anon_rate_limit, "anon:client"),
        ]:
            with self.subTest(person=person):
                self.assertEqual((self.auth.max_timeout(person), self.auth.concurrency_limit(person),
                                  self.auth.rate_limit(person), person.label), (timeout, slots, rate, label))
        self.assertEqual(self.calls, [])


class RequestQuotas(unittest.TestCase):
    def test_concurrency_slots_and_sliding_minute_window_are_independent_for_each_identity(self):
        limit = Limiter()
        owner, other = Identity("user", "one"), Identity("user", "two")
        with patch("gateway.auth.time.monotonic") as clock:
            clock.return_value = 5
            self.assertTrue(limit.acquire(owner, 2, 2))
            self.assertTrue(limit.acquire(owner, 2, 2))
            self.assertFalse(limit.acquire(owner, 2, 2))
            limit.release(owner)
            self.assertFalse(limit.acquire(owner, 2, 2))
            self.assertTrue(limit.acquire(other, 1, 1))
            limit.release(owner)
            clock.return_value = 65
            self.assertTrue(limit.acquire(owner, 2, 2))
            self.assertFalse(limit.acquire(other, 1, 1))
            limit.release(other)
            self.assertTrue(limit.acquire(other, 1, 1))
            self.assertTrue(limit.acquire(Identity("admin", "admin"), None, None))

    def test_rate_window_cleanup_keeps_recent_clients_and_drops_idle_ones(self):
        limit = Limiter()
        limit.recent = {str(i): [1] for i in range(10000)}
        limit.recent["still-active"] = [79]
        with patch("gateway.auth.time.monotonic", return_value=80):
            self.assertTrue(limit.acquire(Identity("user", "new"), 1, 5))
        self.assertEqual(limit.recent, {"still-active": [79], "user:new": [80]})
