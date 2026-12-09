#!/usr/bin/env python3
"""The Eureka Engine gateway: an AXLE-compatible HTTP API in front of pooled Lean workers.

    python3 -m gateway.server         (from the repo root; or scripts/start.sh)

Routes:
  POST /api/v1/<tool>           run a tool (see gateway/tools.json); the body is JSON, the answer
                                is one line of JSON with an `info` block added by the gateway
  GET  /v1/environments         the public catalog of environments whose image is present
  GET  /v1/status               health, queue, capacity, request statistics
  GET  /v1/docs/                documentation: an HTML index, pages.json, all.json, raw/<slug>.md
Fatal results are HTTP 200 with a user_error, internal_error or error (+ error_type) envelope,
exactly as AXLE does, so the official client works unchanged with AXLE_API_URL pointing here.
Settings are documented in gateway/config.py; logs go to stderr.
"""

import json
import logging
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config
from .auth import Authenticator, Identity, Limiter
from .cache import ResponseCache, cache_key
from .comparator import ComparatorConfig, ComparatorResult, run_comparator
from .config import ROOT, Settings
from .docs import Docs
from .pool import Outcome, Pool
from .runs import RunRecorder
from .store import Store, status_of

log = logging.getLogger("gateway")
access_log = logging.getLogger("access")

CORS_HEADERS = "Authorization, Content-Type, X-Request-Source, X-Request-Id"
# What each input type in tools.json accepts, and the wording of the worker's own validation.
TYPE_CHECKS = {
    "text": (str, "String expected"),
    "textarea": (str, "String expected"),
    "textarea_list": (list, "List expected"),
    "list": (list, "List expected"),
    "dict": (dict, "Object expected"),
    "number": ((int, float), "Number expected"),
    "checkbox": (bool, "Boolean expected"),
}


def git_sha() -> str | None:
    probe = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True)
    return probe.stdout.strip() if probe.returncode == 0 else None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Gateway:
    """Everything the request handlers share."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.up_since = now_iso()
        self.commit_sha = git_sha()
        self.hostname = socket.gethostname()
        self.pool = Pool(settings)
        self.auth = Authenticator(settings)
        self.limiter = Limiter()
        self.cache = ResponseCache(settings.cache_size)
        self.store = Store(settings.data_dir)
        self.docs = Docs(settings.docs_dir, self.commit_sha or "dev")
        self.comparator = ComparatorConfig.from_env()
        self.runs = RunRecorder(settings)

    def start(self) -> None:
        self.pool.start()

    def close(self) -> None:
        self.pool.close()
        self.store.close()

    # -- tools ------------------------------------------------------------------------------------

    def run_tool(self, tool: str, body: dict, identity: Identity, content_bytes: int,
                 client_request_id: str | None = None) -> dict:
        """Validate, serve from cache or a worker, log, and add the info block.

        `client_request_id` (the X-Request-Id header, a UUID the client made up) becomes the
        run's `request_id`, so a client whose connection was cut (Cloudflare's 100 s limit) can
        still find the result in its run history."""
        began = time.monotonic()
        environment = body.get("environment")
        env = self.settings.environment(environment) if isinstance(environment, str) else None
        if env is not None and not self.pool.enabled(env):
            env = None
        env_name = env.name if env else (environment if isinstance(environment, str) else None)
        error = self._validate(tool, body, env, identity)
        if error:
            outcome = Outcome({"user_error": error}, 0, 0)
            cached = False
        else:
            args = {key: value for key, value in body.items() if key != "environment"}
            if args.get("timeout_seconds") is None:
                args["timeout_seconds"] = self.settings.default_timeout
            key = cache_key(tool, {**args, "environment": env.name, "timeout_seconds": None})
            hit = self.cache.get(key)
            cached = hit is not None
            if cached:
                outcome = Outcome(hit, 0, 0)
            else:
                outcome = self.pool.run(env, tool, args, args["timeout_seconds"])
                if status_of(outcome.result) == "ok":
                    if tool == "verify_proof":
                        outcome.result = self.judge_with_comparator(env, args, outcome.result)
                    comparator = outcome.result.get("comparator")
                    if comparator is None or comparator["verdict"] in ("accepted", "rejected"):
                        self.cache.put(key, outcome.result)
        total_ms = int((time.monotonic() - began) * 1000)
        request_id = client_request_id or str(uuid.uuid4())
        status = status_of(outcome.result)
        okay = outcome.result.get("okay") if status == "ok" else None
        self.store.record(
            id=request_id, time=now_iso(), tool=tool, environment=env_name,
            identity=identity.label, status=status, error_type=outcome.result.get("error_type"),
            okay=okay if isinstance(okay, bool) else None, queue_ms=outcome.queue_ms,
            exec_ms=outcome.exec_ms, total_ms=total_ms, content_bytes=content_bytes)
        self.runs.record(identity, tool, env_name, body, outcome.result, status, okay, total_ms,
                         outcome.queue_ms, request_id)
        info = {
            "request_id": request_id,
            "environment": env_name,
            "total_request_time_ms": total_ms,
            "queue_time_ms": outcome.queue_ms,
            "execution_time_ms": outcome.exec_ms,
            "cached_response": cached,
            "_executor_commit_sha": self.commit_sha,
            "_executor_docker_image_id": self.pool.image_id(env) if env else None,
            "environment_pool_size": self.settings.warm_for(env) if env else 0,
        }
        return {**outcome.result, "info": info}

    def judge_with_comparator(self, env, args: dict, result: dict) -> dict:
        """verify_proof extension: judge the proof again with Comparator when asked.

        The worker lists the statement's theorems and sorried definitions in a private field;
        it is removed here whether or not Comparator runs."""
        formal = result.pop("_formal_declarations", None) or {}
        if not args.get("use_comparator"):
            return result
        cfg = self.comparator
        reason = cfg.available()
        if reason is None and env.name != cfg.environment:
            reason = f"Comparator verification is only available for environment {cfg.environment}"
        messages = result.setdefault("tool_messages", {"errors": [], "warnings": [], "infos": []})
        if reason:
            result["comparator"] = {"okay": False, "verdict": "unavailable", "report": reason}
            messages.setdefault("warnings", []).append(f"Comparator did not run: {reason}")
            return result
        began = time.monotonic()
        if formal.get("macro_scoped") is True and cfg.bundled:
            verdict = ComparatorResult(False, "error", "Macro-scoped declarations require separate challenge and "
                                       "solution names. The bundled Comparator supports one shared name list.")
        else:
            verdict = run_comparator(cfg, args.get("formal_statement", ""), args.get("content", ""),
                                     list(formal.get("theorems", [])), list(formal.get("definitions", [])))
        result["comparator"] = {"okay": verdict.okay, "verdict": verdict.verdict, "report": verdict.report}
        result.setdefault("timings", {})["comparator_ms"] = int((time.monotonic() - began) * 1000)
        if not verdict.okay:
            result["okay"] = False
            last = verdict.report.strip().splitlines()[-1] if verdict.report.strip() else ""
            messages.setdefault("errors", []).append(f"Comparator {verdict.verdict}: {last}")
        return result

    def catalog(self) -> list[dict]:
        """Every environment the deployment knows (AXLE's full catalog), with whether it can be
        served right now (`available`: its image is present) and whether it has been built and
        smoke-tested on this host before (`validated`, from logs/catalog-validation.tsv)."""
        validated = set()
        tsv = ROOT / "logs/catalog-validation.tsv"
        if tsv.is_file():
            for line in tsv.read_text().splitlines()[1:]:
                parts = line.split("\t")
                if len(parts) >= 4 and parts[2] == "ok" and parts[3] == "ok":
                    validated.add(parts[0])
        return [{**env.public(), "available": self.pool.enabled(env), "validated": env.name in validated}
                for env in self.settings.environments]

    def _validate(self, tool: str, body: dict, env, identity: Identity) -> str | None:
        """The user_error text for a bad request, or None if it may be dispatched."""
        environment = body.get("environment")
        if not isinstance(environment, str):
            return "invalid args: environment: String expected"
        if env is None:
            names = ", ".join(e.name for e in self.pool.available()) or "none"
            return f"Unknown environment: {environment}. Available environments: {names}"
        timeout = body.get("timeout_seconds")
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
                return "invalid args: timeout_seconds: Number expected"
            limit = self.auth.max_timeout(identity)
            if not 0 < timeout <= limit:
                return f"invalid args: timeout_seconds: must be between 0 and {limit:g}"
        for spec in self.settings.tools[tool].get("inputs", []):
            name = spec["name"]
            if name in ("environment", "timeout_seconds"):
                continue
            value = body.get(name)
            kind = spec.get("type")
            types, message = TYPE_CHECKS.get(kind, (object, "invalid value"))
            if value is None:
                if spec.get("required"):
                    return f"invalid args: {name}: {message}"
            elif not isinstance(value, types) or (kind == "number" and isinstance(value, bool)):
                return f"invalid args: {name}: {message}"
            elif kind == "textarea_list" and not all(isinstance(item, str) for item in value):
                return f"invalid args: {name}: List of strings expected"
        return None

    # -- status -----------------------------------------------------------------------------------

    def status(self) -> dict:
        capacity, in_flight = self.pool.capacity()
        executor = {"name": self.hostname, "healthy": True, "backend": self.settings.backend,
                    "capacity": capacity, "in_flight": in_flight,
                    "environments": [env.name for env in self.pool.available()]}
        return {
            "status": "healthy",
            "up_since": self.up_since,
            "executors": {self.hostname: executor},
            "queue": self.pool.queue_status(),
            "capacity": {"total_capacity": capacity, "healthy_capacity": capacity,
                         "healthy_in_flight": in_flight, "healthy_available": capacity - in_flight,
                         "executors": [executor]},
            "stats": self.store.stats(),
            "cache": self.cache.stats(),
            "environments": self.pool.environment_status(),
        }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "eureka-engine"
    sys_version = ""
    gateway: Gateway  # set on the class by serve()

    # -- routing ----------------------------------------------------------------------------------

    def do_OPTIONS(self) -> None:
        if self.route().startswith(("/api/v1/", "/v1/")):
            self.respond(204, None)
        else:
            self.respond_json(404, {"detail": "Not found"})

    def do_GET(self) -> None:
        path = self.route()
        docs = self.gateway.docs
        if path == "/":
            self.respond_json(200, {"service": "eureka-engine", "docs": "/v1/docs/", "status": "/v1/status"})
        elif path.startswith("/api/v1/"):
            self.method_not_allowed()
        elif path == "/v1/environments":
            self.respond_json(200, [env.public() for env in self.gateway.pool.available()])
        elif path == "/v1/tools":
            self.respond_json(200, self.gateway.settings.tools)
        elif path == "/v1/catalog":
            self.respond_json(200, self.gateway.catalog())
        elif path == "/v1/status":
            self.respond_json(200, self.gateway.status())
        elif path in ("/v1/docs", "/v1/docs/"):
            self.respond(200, docs.index_html().encode(), "text/html; charset=utf-8")
        elif path == "/v1/docs/pages.json":
            self.respond_json(200, docs.listing(with_markdown=False))
        elif path == "/v1/docs/all.json":
            self.respond_json(200, docs.listing(with_markdown=True))
        elif path.startswith("/v1/docs/raw/") and path.endswith(".md"):
            markdown = docs.markdown(path[len("/v1/docs/raw/"):-3])
            if markdown is None:
                self.respond_json(404, {"detail": "Not found"})
            else:
                self.respond(200, markdown.encode(), "text/markdown; charset=utf-8")
        elif path.startswith("/v1/docs/"):
            page = docs.page_html(path[len("/v1/docs/"):])
            if page is None:
                self.respond_json(404, {"detail": "Not found"})
            else:
                self.respond(200, page.encode(), "text/html; charset=utf-8")
        else:
            self.respond_json(404, {"detail": "Not found"})

    def do_POST(self) -> None:
        path = self.route()
        if not path.startswith("/api/v1/"):
            self.respond_json(405 if path.startswith("/v1/") else 404,
                              {"detail": "Method Not Allowed" if path.startswith("/v1/") else "Not found"})
            return
        tool = path[len("/api/v1/"):]
        if tool not in self.gateway.settings.tools:
            self.respond_json(404, {"detail": "Not found"})
            return
        body = self.read_body()
        if body is None:
            return
        try:
            request = json.loads(body)
            if not isinstance(request, dict):
                raise ValueError("body must be a JSON object")
        except ValueError as error:
            self.respond_json(400, {"detail": f"Invalid JSON body: {error}"})
            return
        gateway = self.gateway
        identity = gateway.auth.identify(self.bearer_token(), self.client_ip())
        if gateway.settings.require_tacc and not gateway.auth.tacc(identity):
            if identity.authenticated:
                self.respond_json(403, {"detail": "This account is not linked to a TACC account. Sign in with TACC on the website."})
            else:
                self.respond_json(401, {"detail": "Sign in with your TACC account, or send an API key of your account as a Bearer token."})
            return
        if not gateway.limiter.acquire(identity, gateway.auth.concurrency_limit(identity), gateway.auth.rate_limit(identity)):
            self.respond_json(429, {"detail": "Too many active requests"})
            return
        try:
            try:
                response = gateway.run_tool(tool, request, identity, len(body), self.client_request_id())
            except Exception:  # a gateway bug must still produce AXLE's envelope
                log.exception("internal error handling %s", tool)
                response = {"internal_error": "gateway error; see the gateway log"}
        finally:
            gateway.limiter.release(identity)
        self.respond_json(200, response)

    def do_PUT(self) -> None:
        self.method_not_allowed()

    def do_DELETE(self) -> None:
        self.method_not_allowed()

    def do_PATCH(self) -> None:
        self.method_not_allowed()

    def do_HEAD(self) -> None:
        self.method_not_allowed()

    def method_not_allowed(self) -> None:
        if self.route().startswith(("/api/v1/", "/v1/")):
            self.respond_json(405, {"detail": "Method Not Allowed"})
        else:
            self.respond_json(404, {"detail": "Not found"})

    # -- request helpers --------------------------------------------------------------------------

    def route(self) -> str:
        return self.path.split("?", 1)[0]

    def client_request_id(self) -> str | None:
        """A UUID the client sent as X-Request-Id, if it is one."""
        value = (self.headers.get("X-Request-Id") or "").strip()
        try:
            return str(uuid.UUID(value)) if value else None
        except ValueError:
            return None

    def bearer_token(self) -> str | None:
        scheme, _, token = self.headers.get("Authorization", "").strip().partition(" ")
        return token.strip() if scheme.lower() == "bearer" and token.strip() else None

    def client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For")
        if self.gateway.settings.trust_proxy and forwarded:
            return forwarded.split(",")[0].strip()
        return self.client_address[0]

    def read_body(self) -> bytes | None:
        """The request body, or None after answering a request we will not read."""
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            self.respond_json(411, {"detail": "Length Required"})
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.respond_json(400, {"detail": "Bad Content-Length"})
            return None
        limit = self.gateway.settings.max_body_bytes
        if length > limit:
            if length <= 4 * limit:  # drain it so the client sees the answer rather than a reset
                for _ in range(0, length, 1 << 20):
                    self.rfile.read(min(1 << 20, length))
                    length -= 1 << 20
            else:
                self.close_connection = True
            self.respond_json(413, {"detail": f"Request body too large (limit {limit} bytes)"})
            return None
        return self.rfile.read(length)

    # -- responses --------------------------------------------------------------------------------

    def respond_json(self, status: int, payload) -> None:
        # One line of JSON: the AXLE client splits the body on newlines and expects exactly one.
        self.respond(status, json.dumps(payload).encode(), "application/json")

    def respond(self, status: int, body: bytes | None, content_type: str = "") -> None:
        self.send_response(status)
        path = self.route()
        if path.startswith(("/api/v1/", "/v1/")):
            tool_route = path.startswith("/api/v1/")
            methods = "POST, OPTIONS" if tool_route else "GET, OPTIONS"
            if tool_route or status == 405:
                self.send_header("Allow", methods)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", methods)
            self.send_header("Access-Control-Allow-Headers", CORS_HEADERS)
            self.send_header("Access-Control-Max-Age", "86400")
        if body is not None:
            self.send_header("Content-Type", content_type)
            if self.command != "HEAD":
                self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        sent = 0
        if body and self.command != "HEAD":
            self.wfile.write(body)
            sent = len(body)
        access_log.info('%s "%s %s" %d %dB %dms', self.client_ip(), self.command, self.path, status,
                        sent, int((time.monotonic() - self.started) * 1000))

    def parse_request(self) -> bool:
        self.started = time.monotonic()
        return super().parse_request()

    def log_message(self, format, *args) -> None:
        log.debug(format, *args)  # the access log above replaces the default


def serve(settings: Settings) -> None:
    with ExitStack() as resources:
        gateway = Gateway(settings)
        resources.callback(gateway.close)
        Handler.gateway = gateway
        ThreadingHTTPServer.allow_reuse_address = True
        ThreadingHTTPServer.daemon_threads = True
        server = ThreadingHTTPServer((settings.host, settings.port), Handler)
        resources.callback(server.server_close)
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        gateway.start()
        thread = threading.Thread(target=server.serve_forever, name="http", daemon=True)
        thread.start()
        resources.callback(server.shutdown)
        log.info("listening on http://%s:%d (%s workers; %d environments, %d enabled)", settings.host,
                 server.server_address[1], settings.backend, len(settings.environments), len(gateway.pool.available()))
        stop.wait()
        log.info("shutting down")
    log.info("stopped")


def main() -> None:
    try:
        settings = config.load()
    except (ValueError, OSError) as error:
        sys.exit(f"bad configuration: {error}")
    logging.basicConfig(level=settings.log_level, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    serve(settings)


if __name__ == "__main__":
    main()
