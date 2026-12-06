"""Who is calling: admin token, API key, Supabase user, or anonymous; and per-identity limits.

Bearer tokens are optional. A token is checked in this order:
  1. the static admin token (ADMIN_TOKEN_FILE): no concurrency limit, longer timeouts;
  2. an API key: its sha256 is looked up in the Supabase table engine_api_keys with the
     service key; revoked keys do not count. Needs SUPABASE_SERVICE_KEY_FILE;
  3. a Supabase user JWT (starts with "eyJ"): validated by GET /auth/v1/user with the
     publishable key;
  4. otherwise the request is anonymous and identified by client IP.
With REQUIRE_TACC=1 that is not enough to run a tool: the account behind the key or the session
must be linked to a TACC identity (Authenticator.tacc), and anonymous requests are refused.
Lookups are cached for 60 seconds, positive and negative alike. An API key's last_used_at is
written back at most once a minute, from a background thread.
"""

import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import Settings

log = logging.getLogger("auth")
CACHE_TTL = 60.0
TOUCH_INTERVAL = 60.0


@dataclass(frozen=True)
class Identity:
    kind: str  # admin, key, user or anon
    id: str  # key id, user id, "admin", or the client IP
    user_id: str | None = None  # the account behind a user token or an API key

    @property
    def label(self) -> str:
        """How the identity appears in the request log."""
        return "admin" if self.kind == "admin" else f"{self.kind}:{self.id}"

    @property
    def authenticated(self) -> bool:
        return self.kind != "anon"


class Authenticator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = threading.Lock()
        self.cache: dict[str, tuple[float, Identity | None]] = {}  # token hash -> (expires, identity)
        self.touched: dict[str, float] = {}  # key id -> last_used_at write time
        self.linked: dict[str, tuple[float, bool]] = {}  # user id -> (expires, linked to a TACC identity)
        if settings.require_tacc and settings.supabase_service_key is None:
            log.warning("REQUIRE_TACC without SUPABASE_SERVICE_KEY_FILE: only the admin token can run tools")
        if settings.supabase_service_key is None:
            log.warning("no SUPABASE_SERVICE_KEY_FILE: API keys are not recognised")

    def identify(self, token: str | None, ip: str) -> Identity:
        if not token:
            return Identity("anon", ip)
        if self.settings.admin_token and token == self.settings.admin_token:
            return Identity("admin", "admin")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            cached = self.cache.get(digest)
        if cached and cached[0] > time.monotonic():
            identity = cached[1]
        else:
            identity = self._lookup(token, digest)
            with self.lock:
                self.cache[digest] = (time.monotonic() + CACHE_TTL, identity)
                self._expire_cache()
        if identity is None:
            return Identity("anon", ip)
        if identity.kind == "key":
            self._touch(identity.id)
        return identity

    def tacc(self, identity: Identity) -> bool:
        """Whether the identity may run tools under REQUIRE_TACC: the admin token, or an account
        that signed in with TACC (a row in tapis_tokens). When Supabase cannot be asked, no."""
        if identity.kind == "admin":
            return True
        user_id = identity.user_id
        if not user_id or not self.settings.supabase_service_key:
            return False
        with self.lock:
            cached = self.linked.get(user_id)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            rows = self._rest("GET", f"/rest/v1/tapis_tokens?user_id=eq.{user_id}&select=username&limit=1")
        except (urllib.error.URLError, OSError, ValueError) as error:
            log.warning("TACC link lookup failed, refusing: %s", error)
            return False
        linked = bool(rows)
        with self.lock:
            if len(self.linked) > 10000:
                self.linked.clear()
            self.linked[user_id] = (time.monotonic() + CACHE_TTL, linked)
        return linked

    def max_timeout(self, identity: Identity) -> float:
        return self.settings.admin_max_timeout if identity.kind == "admin" else self.settings.max_timeout

    def concurrency_limit(self, identity: Identity) -> int | None:
        if identity.kind == "admin":
            return None
        return self.settings.auth_concurrency if identity.authenticated else self.settings.anon_concurrency

    def rate_limit(self, identity: Identity) -> int | None:
        """Requests per minute allowed for the identity; None for the admin token."""
        if identity.kind == "admin":
            return None
        return self.settings.auth_rate_limit if identity.authenticated else self.settings.anon_rate_limit

    # -- Supabase ---------------------------------------------------------------------------------

    def _lookup(self, token: str, digest: str) -> Identity | None:
        try:
            if self.settings.supabase_service_key:
                rows = self._rest("GET", f"/rest/v1/engine_api_keys?key_hash=eq.{digest}"
                                         "&revoked=is.false&select=id,user_id&limit=1")
                if rows:
                    return Identity("key", rows[0]["id"], rows[0].get("user_id"))
            if token.startswith("eyJ"):
                user = self._request("GET", "/auth/v1/user", headers={
                    "apikey": self.settings.supabase_anon_key, "Authorization": f"Bearer {token}"})
                if user and user.get("id"):
                    return Identity("user", user["id"], user["id"])
        except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
            log.warning("token lookup failed, treating as anonymous: %s", error)
        return None

    def _touch(self, key_id: str) -> None:
        now = time.monotonic()
        with self.lock:
            previous = self.touched.get(key_id)
            if previous is not None and now - previous < TOUCH_INTERVAL:
                return
            self.touched[key_id] = now
        body = {"last_used_at": datetime.now(timezone.utc).isoformat()}
        threading.Thread(target=self._touch_now, args=(key_id, body), daemon=True).start()

    def _touch_now(self, key_id: str, body: dict) -> None:
        try:
            self._rest("PATCH", f"/rest/v1/engine_api_keys?id=eq.{key_id}", body)
        except (urllib.error.URLError, OSError, ValueError) as error:
            log.warning("could not update last_used_at for key %s: %s", key_id, error)

    def _rest(self, method: str, path: str, body: dict | None = None):
        """A PostgREST call with the service key (JWT-style keys also go in Authorization)."""
        key = self.settings.supabase_service_key
        headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {key}"
        return self._request(method, path, headers, body)

    def _request(self, method: str, path: str, headers: dict, body: dict | None = None):
        request = urllib.request.Request(self.settings.supabase_url + path, method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = response.read()
                return json.loads(data) if data else None
        except urllib.error.HTTPError as error:
            if error.code in (401, 403, 404):  # not a valid token: an ordinary negative answer
                return None
            raise

    def _expire_cache(self) -> None:
        now = time.monotonic()
        for digest in [d for d, (expires, _) in self.cache.items() if expires <= now]:
            del self.cache[digest]


class Limiter:
    """Counts active requests per identity and refuses those over the limit; also caps the number
    of requests per identity per minute (a sliding window), so a client cannot keep the pools busy
    forever."""

    def __init__(self):
        self.lock = threading.Lock()
        self.active: dict[str, int] = {}
        self.recent: dict[str, list[float]] = {}  # identity -> request times in the last minute

    def acquire(self, identity: Identity, limit: int | None, per_minute: int | None = None) -> bool:
        now = time.monotonic()
        with self.lock:
            count = self.active.get(identity.label, 0)
            if limit is not None and count >= limit:
                return False
            if per_minute is not None:
                times = [t for t in self.recent.get(identity.label, []) if now - t < 60]
                if len(times) >= per_minute:
                    self.recent[identity.label] = times
                    return False
                times.append(now)
                self.recent[identity.label] = times
                if len(self.recent) > 10000:  # forget idle identities
                    self.recent = {k: v for k, v in self.recent.items() if v and now - v[-1] < 60}
            self.active[identity.label] = count + 1
            return True

    def release(self, identity: Identity) -> None:
        with self.lock:
            count = self.active.get(identity.label, 1) - 1
            if count <= 0:
                self.active.pop(identity.label, None)
            else:
                self.active[identity.label] = count
