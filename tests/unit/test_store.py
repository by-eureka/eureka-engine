from pathlib import Path
import tempfile
import unittest

from gateway.store import Store, status_of


class RequestStatisticsTests(unittest.TestCase):
    def test_fatal_envelopes_are_distinct_from_a_rejected_proof(self):
        for key in ("user_error", "internal_error", "error"):
            with self.subTest(key=key):
                self.assertEqual(status_of({key: "failed"}), key)
        self.assertEqual(status_of({"okay": False}), "ok")

    def test_proof_outcomes_request_totals_and_durability(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(Path(root))
            try:
                self.assertEqual(store.stats(), {"total_requests": 0, "successful_requests": 0,
                                                 "failed_requests": 0, "by_tool": {}})
                rows = [
                    ("verify_proof", "ok", True), ("verify_proof", "ok", False),
                    ("verify_proof", "ok", None), ("verify_proof", "user_error", None),
                    ("check", "ok", False), ("check", "internal_error", None),
                ]
                for i, (tool, status, okay) in enumerate(rows):
                    store.record(id=str(i), time="2026-01-01T12:00:00Z", tool=tool, environment="core",
                                 identity="test", status=status, okay=okay, queue_ms=0, exec_ms=2,
                                 total_ms=2, content_bytes=10)
            finally:
                store.close()
            reopened = Store(Path(root))
            try:
                self.assertEqual(reopened.stats(), {
                    "total_requests": 6, "successful_requests": 4, "failed_requests": 2,
                    "by_tool": {
                        "verify_proof": {"total_requests": 4, "successful_requests": 3,
                                         "failed_requests": 1, "okay_proof_count": 1,
                                         "verification_error_count": 1},
                        "check": {"total_requests": 2, "successful_requests": 1, "failed_requests": 1},
                    },
                })
            finally:
                reopened.close()
