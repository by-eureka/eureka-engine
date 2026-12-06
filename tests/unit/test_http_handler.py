"""Exercise the gateway's actual HTTP handler with an in-memory connection."""
import io
import json
import unittest
from email.parser import BytesHeaderParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from uuid import uuid4

from gateway.auth import Identity, Limiter
from gateway.docs import Docs
from gateway.server import Handler


class HttpHandlerTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        self.gateway.settings.tools = {"check": {}}
        self.gateway.settings.require_tacc = False
        self.gateway.settings.trust_proxy = False
        self.gateway.settings.max_body_bytes = 4096
        self.identity = Identity("user", "test-account")
        self.gateway.auth.identify.return_value = self.identity
        self.gateway.auth.concurrency_limit.return_value = 1
        self.gateway.auth.rate_limit.return_value = None
        self.gateway.limiter = Limiter()

    def request(self, method, path, body=b"", headers=None):
        lines = [f"{method} {path} HTTP/1.1", "Host: localhost", "Connection: close",
                 f"Content-Length: {len(body)}"]
        lines.extend(f"{name}: {value}" for name, value in (headers or {}).items())
        connection = Mock()
        connection.makefile.return_value = io.BytesIO(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        response = bytearray()
        connection.sendall.side_effect = response.extend
        class LocalHandler(Handler):
            gateway = self.gateway
        LocalHandler(connection, ("127.0.0.1", 1234), Mock())
        header, payload = bytes(response).split(b"\r\n\r\n", 1)
        status, fields = header.split(b"\r\n", 1)
        return int(status.split()[1]), BytesHeaderParser().parsebytes(fields), payload

    def test_rejected_methods_advertise_allowed_requests_and_head_has_no_body(self):
        for path, allowed in [("/api/v1/check", "POST, OPTIONS"), ("/v1/tools", "GET, OPTIONS")]:
            for method in ("HEAD", "PUT", "PATCH", "DELETE"):
                with self.subTest(method=method, path=path):
                    status, headers, body = self.request(method, path)
                    self.assertEqual(status, 405)
                    self.assertEqual(headers["Allow"], allowed)
                    if method == "HEAD":
                        self.assertEqual(body, b"")
                    else:
                        self.assertEqual(json.loads(body), {"detail": "Method Not Allowed"})
                        self.assertEqual(int(headers["Content-Length"]), len(body))
        self.gateway.run_tool.assert_not_called()

    def test_browser_preflight_sends_no_content_or_content_length(self):
        for path, methods in [("/api/v1/check", "POST, OPTIONS"), ("/v1/tools", "GET, OPTIONS")]:
            with self.subTest(path=path):
                status, headers, body = self.request("OPTIONS", path)
                self.assertEqual((status, body), (204, b""))
                self.assertIsNone(headers["Content-Length"])
                self.assertEqual(headers["Access-Control-Allow-Methods"], methods)
                self.assertIn("X-Request-Id", headers["Access-Control-Allow-Headers"])
        self.gateway.run_tool.assert_not_called()

    def test_proof_request_preserves_correlation_and_byte_length_after_worker_error(self):
        payload = {"environment": "core", "content": "example : α → α := id"}
        body = json.dumps(payload, ensure_ascii=False).encode()
        request_id = str(uuid4())
        self.gateway.run_tool.side_effect = [RuntimeError("worker interrupted"), {"okay": True}]
        with self.assertLogs("gateway", level="ERROR"):
            status, _, failed = self.request("POST", "/api/v1/check", body)
        self.assertEqual(status, 200)
        self.assertIn("internal_error", json.loads(failed))
        status, headers, result = self.request("POST", "/api/v1/check?source=editor", body,
                                              {"X-Request-Id": request_id, "Authorization": "Bearer test-key"})
        self.assertEqual((status, json.loads(result)), (200, {"okay": True}))
        self.assertEqual(int(headers["Content-Length"]), len(result))
        self.gateway.auth.identify.assert_called_with("test-key", "127.0.0.1")
        self.gateway.run_tool.assert_called_with("check", payload, self.identity, len(body), request_id)

    def test_busy_account_can_submit_after_its_active_request_finishes(self):
        self.assertTrue(self.gateway.limiter.acquire(self.identity, 1))
        status, _, response = self.request("POST", "/api/v1/check", b"{}")
        self.assertEqual(status, 429)
        self.assertIn("detail", json.loads(response))
        self.gateway.run_tool.assert_not_called()
        self.gateway.limiter.release(self.identity)
        self.gateway.run_tool.return_value = {"okay": True}
        status, _, response = self.request("POST", "/api/v1/check", b"{}")
        self.assertEqual((status, json.loads(response)), (200, {"okay": True}))

    def test_discovery_exposes_the_tools_catalog_and_capacity_supplied_by_the_gateway(self):
        env = Mock()
        env.public.return_value = {"name": "lean-core"}
        self.gateway.pool.available.return_value = [env]
        self.gateway.catalog.return_value = [{"name": "lean-core", "available": True, "validated": False}]
        self.gateway.status.return_value = {"status": "healthy", "capacity": {"healthy_available": 1}}
        for route, result in [
            ("/", {"service": "eureka-engine", "docs": "/v1/docs/", "status": "/v1/status"}),
            ("/v1/tools", {"check": {}}),
            ("/v1/environments", [{"name": "lean-core"}]),
            ("/v1/catalog", self.gateway.catalog.return_value),
            ("/v1/status", self.gateway.status.return_value),
        ]:
            with self.subTest(route=route):
                status, headers, body = self.request("GET", route)
                self.assertEqual((status, json.loads(body)), (200, result))
                self.assertEqual(headers["Content-Type"], "application/json")
                self.assertEqual(int(headers["Content-Length"]), len(body))
        self.gateway.run_tool.assert_not_called()

    def test_reader_can_follow_the_published_manifest_to_matching_html_and_markdown(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "guides").mkdir()
        source = "# Check α\n\nUse `check`."
        (root / "guides/check.md").write_text(source)
        self.gateway.docs = Docs(root, "engine-test")
        for url in ("/v1/docs", "/v1/docs/"):
            status, headers, page = self.request("GET", url)
            self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
            self.assertIn(b'href="/v1/docs/pages.json"', page)
        status, _, manifest = self.request("GET", "/v1/docs/pages.json")
        self.assertEqual(status, 200)
        page, = json.loads(manifest)["pages"]
        self.assertEqual(page, {"title": "Check α", "slug": "guides/check", "html_url": "/v1/docs/guides/check"})
        status, _, expanded = self.request("GET", "/v1/docs/all.json")
        self.assertEqual((status, json.loads(expanded)), (200, {"version": "engine-test", "pages": [{**page, "markdown": source}]}))
        status, headers, html = self.request("GET", page["html_url"])
        self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertIn("<code>check</code>", html.decode())
        raw_url = "/v1/docs/raw/guides/check.md"
        self.assertIn('href="' + raw_url + '"', html.decode())
        status, headers, raw = self.request("GET", raw_url)
        self.assertEqual((status, headers["Content-Type"], raw), (200, "text/markdown; charset=utf-8", source.encode()))
        self.assertEqual(int(headers["Content-Length"]), len(source.encode()))

    def test_unknown_discovery_pages_and_unsupported_methods_return_consistent_errors(self):
        self.gateway.docs.page_html.return_value = None
        self.gateway.docs.markdown.return_value = None
        for method, path, expected in [
            ("GET", "/v1/docs/raw/absent.md", 404), ("GET", "/v1/docs/absent", 404), ("GET", "/absent", 404),
            ("OPTIONS", "/absent", 404), ("PATCH", "/absent", 404), ("POST", "/absent", 404),
            ("POST", "/api/v1/absent", 404), ("POST", "/v1/tools", 405), ("GET", "/api/v1/check", 405),
        ]:
            with self.subTest(method=method, path=path):
                status, headers, raw = self.request(method, path)
                self.assertEqual((status, json.loads(raw)), (expected, {"detail": "Not found" if expected == 404 else "Method Not Allowed"}))
                if expected == 405:
                    self.assertEqual(headers["Allow"], "POST, OPTIONS" if path.startswith("/api/") else "GET, OPTIONS")
        self.gateway.run_tool.assert_not_called()

    def test_json_errors_leave_the_worker_available_for_the_next_check(self):
        for body in (b"unfinished", b"[]"):
            with self.subTest(body=body):
                status, _, result = self.request("POST", "/api/v1/check", body)
                self.assertEqual(status, 400)
                self.assertIn("Invalid JSON body", json.loads(result)["detail"])
        self.gateway.run_tool.assert_not_called()
        self.gateway.run_tool.return_value = {"okay": True}
        self.gateway.settings.trust_proxy = True
        status, _, _ = self.request("POST", "/api/v1/check", b"{}", {"X-Forwarded-For": "192.0.2.8, 192.0.2.9", "X-Request-Id": "draft"})
        self.assertEqual(status, 200)
        self.gateway.auth.identify.assert_called_with(None, "192.0.2.8")
        self.assertIsNone(self.gateway.run_tool.call_args.args[-1])

    def test_signed_in_and_anonymous_readers_get_the_correct_account_prompt(self):
        self.gateway.settings.require_tacc = True
        self.gateway.auth.tacc.return_value = False
        for identity, expected, detail in [(self.identity, 403, "not linked"), (Identity("anon", "loopback"), 401, "Sign in")]:
            self.gateway.auth.identify.return_value = identity
            with self.subTest(expected=expected):
                status, _, response = self.request("POST", "/api/v1/check", b"{}")
                self.assertEqual(status, expected)
                self.assertIn(detail, json.loads(response)["detail"])
        self.gateway.run_tool.assert_not_called()

    def test_request_reader_reports_length_errors_and_handles_oversized_uploads(self):
        handler = object.__new__(Handler)
        handler.gateway = self.gateway
        self.gateway.settings.max_body_bytes = 10
        handler.respond_json = Mock()
        for headers, length, expected, consumed, close in [
            ({"Transfer-Encoding": "chunked"}, 0, 411, 0, False),
            ({"Content-Length": "unknown"}, 0, 400, 0, False),
            ({"Content-Length": "11"}, 11, 413, 11, False),
            ({"Content-Length": "41"}, 41, 413, 0, True),
        ]:
            with self.subTest(headers=headers):
                handler.headers = headers
                handler.rfile = io.BytesIO(b"x" * length)
                handler.close_connection = False
                self.assertIsNone(handler.read_body())
                self.assertEqual(handler.respond_json.call_args.args[0], expected)
                self.assertEqual(handler.rfile.tell(), consumed)
                self.assertEqual(handler.close_connection, close)
        self.gateway.settings.max_body_bytes = 4
        status, _, _ = self.request("POST", "/api/v1/check", b'{"key":1}')
        self.assertEqual(status, 413)
        self.gateway.run_tool.assert_not_called()
