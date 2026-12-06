"""Exercise the gateway's actual HTTP handler with an in-memory connection."""
import io
import json
import unittest
from email.parser import BytesHeaderParser
from unittest.mock import Mock
from uuid import uuid4

from gateway.auth import Identity, Limiter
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
