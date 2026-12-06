"""End-to-end tests for the gateway, run against the fake worker over the subprocess backend.

    python3 -m unittest tests.test_gateway -v        (from the repo root)

One gateway process serves the whole module: it listens on a free port, uses a temporary data
and docs directory, and is stopped with SIGTERM afterwards. Its log is printed if a test fails.
"""

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = "lean-4.33.0"
CHECK = {"content": "theorem foo : 1 = 1 := rfl", "environment": ENV}
INFO_KEYS = {"request_id", "environment", "total_request_time_ms", "queue_time_ms", "execution_time_ms",
             "cached_response", "_executor_commit_sha", "_executor_docker_image_id", "environment_pool_size"}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class GatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="eureka-gateway-test-")
        tmp = Path(cls.tmp.name)
        docs = tmp / "docs" / "setup"
        docs.mkdir(parents=True)
        (docs / "configuration.md").write_text("# Configuration\n\nSet `AXLE_API_URL`.\n")
        (tmp / "docs" / "index.md").write_text("# Eureka Engine\n\nWelcome.\n")
        cls.port = free_port()
        cls.log = open(tmp / "gateway.log", "w+")
        env = {
            **os.environ,
            "HOST": "127.0.0.1", "PORT": str(cls.port),
            "WORKER_BACKEND": "subprocess",
            "WORKER_COMMAND": f"{sys.executable} gateway/fake_worker.py --env {{env}}",
            "ENVIRONMENTS_FILE": "gateway/environments_test.json",
            "DATA_DIR": str(tmp / "data"), "DOCS_DIR": str(tmp / "docs"),
            "SUPABASE_SERVICE_KEY_FILE": str(tmp / "missing.key"),
            "ADMIN_TOKEN_FILE": str(tmp / "missing.token"),
            "TIMEOUT_GRACE_SECONDS": "1", "WORKER_START_TIMEOUT": "30",
            "MAX_ATTEMPTS": "3", "ANON_CONCURRENCY": "2", "LOG_LEVEL": "INFO",
        }
        cls.server = subprocess.Popen([sys.executable, "-m", "gateway.server"], cwd=ROOT, env=env,
                                      stdout=cls.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 30
        while time.time() < deadline:
            if cls.server.poll() is not None:
                cls.log.seek(0)
                raise RuntimeError("gateway exited during start-up:\n" + cls.log.read())
            try:
                status, _, _ = cls.request("GET", "/v1/status")
                if status == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("gateway did not come up")

    @classmethod
    def tearDownClass(cls):
        cls.server.send_signal(signal.SIGTERM)
        try:
            cls.server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            cls.server.kill()
        cls.log.close()
        cls.tmp.cleanup()

    def run(self, result=None):
        result = super().run(result)
        if result and (result.errors or result.failures) and (result.errors + result.failures)[-1][0] is self:
            self.log.seek(0)
            print(f"\n--- gateway log ---\n{self.log.read()}--- end of log ---", file=sys.stderr)
        return result

    @classmethod
    def request(cls, method: str, path: str, body=None, headers: dict | None = None):
        """(status, headers, decoded body); JSON bodies are parsed."""
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=60)
        try:
            data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
            conn.request(method, path, body=data, headers={"Content-Type": "application/json", **(headers or {})})
            response = conn.getresponse()
            raw = response.read()
            content = raw.decode()
            if response.getheader("Content-Type", "").startswith("application/json"):
                content = json.loads(content)
            return response.status, response.headers, content
        finally:
            conn.close()

    def check(self, content: str, **extra):
        status, _, body = self.request("POST", "/api/v1/check", {**CHECK, "content": content, **extra})
        self.assertEqual(status, 200)
        self.assertEqual(set(body["info"]) & INFO_KEYS, INFO_KEYS)
        return body

    # -- successful requests ----------------------------------------------------------------------

    def test_check_ok_with_info(self):
        body = self.check("theorem ok_test : 2 = 2 := rfl")
        self.assertTrue(body["okay"])
        self.assertEqual(body["content"], "theorem ok_test : 2 = 2 := rfl\n")
        self.assertEqual(body["lean_messages"], {"errors": [], "warnings": [], "infos": []})
        info = body["info"]
        self.assertEqual(info["environment"], ENV)
        self.assertFalse(info["cached_response"])
        self.assertEqual(info["environment_pool_size"], 1)
        self.assertIsNone(info["_executor_docker_image_id"])  # subprocess backend
        self.assertIsInstance(info["queue_time_ms"], int)

    def test_cache_hit_on_identical_request(self):
        first = self.check("theorem cache_test : 3 = 3 := rfl", names=["cache_test"])
        second = self.check("theorem cache_test : 3 = 3 := rfl", names=["cache_test"])
        self.assertFalse(first["info"]["cached_response"])
        self.assertTrue(second["info"]["cached_response"])
        self.assertNotEqual(first["info"]["request_id"], second["info"]["request_id"])
        self.assertEqual(second["content"], first["content"])
        self.assertEqual(second["info"]["execution_time_ms"], 0)

    def test_response_is_one_line(self):
        # The AXLE client splits the body on newlines and insists on exactly one.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("POST", "/api/v1/check", body=json.dumps(CHECK).encode())
            response = conn.getresponse()
            raw = response.read()
        finally:
            conn.close()
        self.assertEqual(response.status, 200)
        self.assertNotIn(b"\n", raw.strip())
        self.assertTrue(json.loads(raw)["okay"])

    # -- validation -------------------------------------------------------------------------------

    def test_unknown_environment(self):
        status, _, body = self.request("POST", "/api/v1/check", {**CHECK, "environment": "lean-9.9.9"})
        self.assertEqual(status, 200)
        self.assertEqual(body["user_error"], f"Unknown environment: lean-9.9.9. Available environments: {ENV}")
        self.assertEqual(body["info"]["environment"], "lean-9.9.9")

    def test_missing_environment(self):
        _, _, body = self.request("POST", "/api/v1/check", {"content": "x"})
        self.assertEqual(body["user_error"], "invalid args: environment: String expected")

    def test_missing_content(self):
        _, _, body = self.request("POST", "/api/v1/check", {"environment": ENV})
        self.assertEqual(body["user_error"], "invalid args: content: String expected")

    def test_wrong_types(self):
        _, _, body = self.request("POST", "/api/v1/check", {**CHECK, "names": "foo"})
        self.assertEqual(body["user_error"], "invalid args: names: List expected")
        _, _, body = self.request("POST", "/api/v1/check", {**CHECK, "timeout_seconds": "fast"})
        self.assertEqual(body["user_error"], "invalid args: timeout_seconds: Number expected")
        _, _, body = self.request("POST", "/api/v1/check", {**CHECK, "timeout_seconds": 901})
        self.assertEqual(body["user_error"], "invalid args: timeout_seconds: must be between 0 and 900")
        _, _, body = self.request("POST", "/api/v1/merge", {"environment": ENV, "documents": "x"})
        self.assertEqual(body["user_error"], "invalid args: documents: List expected")

    def test_invalid_json(self):
        status, _, body = self.request("POST", "/api/v1/check", b"{not json")
        self.assertEqual(status, 400)
        self.assertIn("Invalid JSON", body["detail"])

    def test_body_too_large(self):
        status, _, body = self.request("POST", "/api/v1/check", b"x" * (10 * 1024 * 1024 + 1))
        self.assertEqual(status, 413)
        self.assertIn("too large", body["detail"])

    def test_worker_user_error_passes_through(self):
        body = self.check("-- fake: user_error bad proof")
        self.assertEqual(body["user_error"], "bad proof")

    # -- HTTP semantics ---------------------------------------------------------------------------

    def test_unknown_tool_404(self):
        status, _, body = self.request("POST", "/api/v1/prove_everything", CHECK)
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Not found"})

    def test_get_on_tool_405(self):
        status, headers, body = self.request("GET", "/api/v1/check")
        self.assertEqual(status, 405)
        self.assertEqual(body, {"detail": "Method Not Allowed"})
        self.assertEqual(headers["Allow"], "POST, OPTIONS")

    def test_metadata_request_after_head_on_the_same_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("HEAD", "/v1/tools")
        head = conn.getresponse()
        self.assertEqual(head.status, 405)
        self.assertEqual(head.getheader("Allow"), "GET, OPTIONS")
        self.assertEqual(head.read(), b"")
        first_socket = conn.sock
        conn.request("GET", "/v1/tools")
        response = conn.getresponse()
        self.assertIs(conn.sock, first_socket)
        self.assertEqual(response.status, 200)
        self.assertIn("check", json.loads(response.read()))

    def test_options_preflight_and_cors(self):
        status, headers, _ = self.request("OPTIONS", "/api/v1/check")
        self.assertEqual(status, 204)
        self.assertIsNone(headers.get("Content-Length"))
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(headers["Access-Control-Allow-Methods"], "POST, OPTIONS")
        self.assertEqual(headers["Access-Control-Allow-Headers"], "Authorization, Content-Type, X-Request-Source, X-Request-Id")
        self.assertEqual(headers["Access-Control-Max-Age"], "86400")
        status, headers, _ = self.request("GET", "/v1/environments")
        self.assertEqual(headers["Access-Control-Allow-Methods"], "GET, OPTIONS")
        status, headers, _ = self.request("POST", "/api/v1/check", CHECK)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")

    def test_too_many_active_requests(self):
        results = []

        def slow():
            results.append(self.request("POST", "/api/v1/check", {**CHECK, "content": "-- fake: sleep 2"}))

        threads = [threading.Thread(target=slow) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        statuses = sorted(status for status, _, _ in results)
        self.assertEqual(statuses, [200, 200, 429])
        rejected = next(body for status, _, body in results if status == 429)
        self.assertEqual(rejected, {"detail": "Too many active requests"})

    # -- worker failures --------------------------------------------------------------------------

    def test_timeout(self):
        began = time.monotonic()
        body = self.check("-- fake: sleep 5", timeout_seconds=1)
        self.assertEqual(body, {**body, "error": "lean worker timeout after 1s", "error_type": "LeanTimeout"})
        self.assertLess(time.monotonic() - began, 4.5)  # killed at timeout + grace, not after the sleep

    def test_crash_retries_then_fails(self):
        body = self.check("-- fake: crash")
        self.assertEqual(body["error"], "All executors failed after 3 attempt(s)")
        self.assertNotIn("error_type", body)

    def test_oom(self):
        body = self.check("-- fake: oom")
        self.assertEqual(body["error"], "signal: killed (memory limit exceeded)")
        self.assertEqual(body["error_type"], "LeanResourceExceeded")

    def test_garbage_line_is_not_trusted(self):
        body = self.check("-- fake: garbage")
        self.assertEqual(body["error"], "All executors failed after 3 attempt(s)")

    def test_errors_are_not_cached(self):
        body = self.check("-- fake: crash")
        self.assertFalse(body["info"]["cached_response"])
        body = self.check("-- fake: crash")
        self.assertFalse(body["info"]["cached_response"])

    # -- catalog, status, docs --------------------------------------------------------------------

    def test_environments(self):
        status, _, body = self.request("GET", "/v1/environments")
        self.assertEqual(status, 200)
        self.assertEqual(body, [{
            "name": ENV, "lean_toolchain": "leanprover/lean4:v4.33.0", "lean_version": None, "mathlib": None,
            "dependencies": None, "excluded_modules": None, "repo_url": None, "revision": None, "subdir": None, "imports": "import Mathlib",
            "description": "Lean 4.33.0 with Mathlib (fake worker)"}])

    def test_status_shape(self):
        self.check("theorem status_test : 4 = 4 := rfl")
        status, _, body = self.request("GET", "/v1/status")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "healthy")
        self.assertEqual(set(body), {"status", "up_since", "executors", "queue", "capacity", "stats", "cache", "environments"})
        self.assertEqual(set(body["queue"]), {"current_size", "total_active", "avg_wait_time_ms", "total_queued"})
        self.assertEqual(set(body["capacity"]), {"total_capacity", "healthy_capacity", "healthy_in_flight",
                                                 "healthy_available", "executors"})
        self.assertEqual(set(body["cache"]), {"size", "hits", "hit_rate_percent"})
        self.assertEqual(set(body["environments"][ENV]), {"warm", "busy", "starting", "image_present", "queued"})
        self.assertTrue(body["environments"][ENV]["image_present"])
        self.assertEqual(body["executors"][socket.gethostname()]["healthy"], True)
        stats = body["stats"]
        self.assertEqual(set(stats), {"total_requests", "successful_requests", "failed_requests", "by_tool"})
        self.assertGreater(stats["total_requests"], 0)
        self.assertEqual(set(stats["by_tool"]["check"]), {"total_requests", "successful_requests", "failed_requests"})

    def test_verify_proof_stats(self):
        proof = {"environment": ENV, "formal_statement": "theorem t : 5 = 5", "content": "theorem t : 5 = 5 := rfl"}
        _, _, body = self.request("POST", "/api/v1/verify_proof", proof)
        self.assertTrue(body["okay"])
        _, _, body = self.request("POST", "/api/v1/verify_proof", {**proof, "content": "-- fake: lean_error no"})
        self.assertFalse(body["okay"])
        _, _, status = self.request("GET", "/v1/status")
        counts = status["stats"]["by_tool"]["verify_proof"]
        self.assertGreaterEqual(counts["okay_proof_count"], 1)
        self.assertGreaterEqual(counts["verification_error_count"], 1)

    def test_docs(self):
        status, _, body = self.request("GET", "/v1/docs/pages.json")
        self.assertEqual(status, 200)
        self.assertIn("version", body)
        self.assertEqual(body["pages"], [
            {"slug": "index", "title": "Eureka Engine", "html_url": "/v1/docs/index"},
            {"slug": "setup/configuration", "title": "Configuration", "html_url": "/v1/docs/setup/configuration"}])
        _, _, body = self.request("GET", "/v1/docs/all.json")
        self.assertEqual(body["pages"][1]["markdown"], "# Configuration\n\nSet `AXLE_API_URL`.\n")
        status, headers, raw = self.request("GET", "/v1/docs/raw/setup/configuration.md")
        self.assertEqual((status, raw), (200, "# Configuration\n\nSet `AXLE_API_URL`.\n"))
        self.assertTrue(headers["Content-Type"].startswith("text/markdown"))
        status, headers, page = self.request("GET", "/v1/docs/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn('<a href="/v1/docs/setup/configuration">Configuration</a>', page)
        status, _, _ = self.request("GET", "/v1/docs/raw/../../etc/passwd.md")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/v1/docs/raw/nope.md")
        self.assertEqual(status, 404)

    def test_root_and_unknown_paths(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual((status, body["service"]), (200, "eureka-engine"))
        status, _, body = self.request("GET", "/nothing/here")
        self.assertEqual((status, body), (404, {"detail": "Not found"}))


if __name__ == "__main__":
    unittest.main()
