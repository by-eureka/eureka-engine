"""A proof result, cache entry and history row must agree on what actually ran."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID

from gateway.auth import Identity
from gateway.comparator import ComparatorResult
from gateway.config import load
from gateway.pool import Outcome
from gateway.server import Gateway


class ProofRequests(unittest.TestCase):
    def setUp(self):
        data = self.enterContext(tempfile.TemporaryDirectory())
        settings = load({"DATA_DIR": data, "ENVIRONMENTS_FILE": "gateway/environments_test.json",
                         "WORKER_BACKEND": "subprocess", "ADMIN_TOKEN_FILE": os.devnull,
                         "SUPABASE_SERVICE_KEY_FILE": os.devnull})
        self.gateway = Gateway(settings)
        self.addCleanup(self.gateway.close)
        self.env = settings.environments[0]
        self.identity = Identity("anon", "test-client")
        self.body = {"environment": self.env.name, "content": "theorem t : True := by trivial",
                     "formal_statement": "theorem t : True := sorry", "use_comparator": True}
        self.worker_run = self.enterContext(patch.object(self.gateway.pool, "run", side_effect=lambda *_: Outcome(
            {"okay": True, "_formal_declarations": {"theorems": ["t"]}}, 7, 13)))
        self.history = self.enterContext(patch.object(self.gateway.runs, "record"))
        self.config = Mock(environment=self.env.name)
        self.gateway.comparator = self.config
        self.judge = self.enterContext(patch("gateway.server.run_comparator"))

    def request(self, **fields):
        return self.gateway.run_tool("verify_proof", {**self.body, **fields}, self.identity, 100)

    def test_null_and_omitted_timeouts_use_the_same_default_and_result(self):
        supplied = self.request(timeout_seconds=None, use_comparator=False)
        omitted = self.request(use_comparator=False)
        args = self.worker_run.call_args.args
        self.assertEqual(args[2]["timeout_seconds"], self.gateway.settings.default_timeout)
        self.assertEqual(args[3], self.gateway.settings.default_timeout)
        self.assertFalse(supplied["info"]["cached_response"])
        self.assertTrue(omitted["info"]["cached_response"])
        self.assertEqual(self.worker_run.call_count, 1)
        self.assertNotIn("_formal_declarations", supplied)
        self.assertNotIn("comparator", supplied)
        self.judge.assert_not_called()

    def test_unavailable_comparator_is_retried_and_each_request_keeps_its_verdict(self):
        self.config.available.side_effect = ["service offline", None]
        self.judge.return_value = ComparatorResult(True, "accepted", "kernel accepted")
        results = [self.request() for _ in range(3)]
        self.assertEqual([r["comparator"]["verdict"] for r in results], ["unavailable", "accepted", "accepted"])
        self.assertEqual([r["info"]["cached_response"] for r in results], [False, False, True])
        self.assertTrue(all(r["okay"] for r in results))
        self.assertEqual(len({UUID(r["info"]["request_id"]) for r in results}), 3)
        self.assertEqual([c.args[4]["comparator"]["verdict"] for c in self.history.call_args_list],
                         ["unavailable", "accepted", "accepted"])
        self.assertEqual(self.worker_run.call_count, 2)
        self.judge.assert_called_once_with(self.config, self.body["formal_statement"], self.body["content"], ["t"], [])

    def test_execution_error_can_recover_to_a_conclusive_rejection(self):
        self.config.available.return_value = None
        self.judge.side_effect = [ComparatorResult(False, "error", "timed out"),
                                  ComparatorResult(False, "rejected", "declarations differ")]
        results = [self.request() for _ in range(3)]
        self.assertEqual([r["comparator"]["verdict"] for r in results], ["error", "rejected", "rejected"])
        self.assertEqual([r["info"]["cached_response"] for r in results], [False, False, True])
        self.assertTrue(all(r["okay"] is False for r in results))
        self.assertEqual(results[-1]["tool_messages"]["errors"], ["Comparator rejected: declarations differ"])
        self.assertEqual(self.worker_run.call_count, 2)

    def test_macro_scoped_obligations_fail_closed_before_the_bundled_build(self):
        self.config.available.return_value = None
        self.config.bundled = True
        manifest = {"theorems": ["Generated.hidden._@.1._hyg.2"], "macro_scoped": True}
        self.worker_run.side_effect = lambda *_: Outcome({"okay": True, "_formal_declarations": manifest}, 0, 0)
        self.judge.return_value = ComparatorResult(False, "error", "exporter panic")
        report = ("Macro-scoped declarations require separate challenge and solution names. "
                  "The bundled Comparator supports one shared name list.")
        for _ in range(2):
            result = self.request()
            self.assertIs(result["okay"], False)
            self.assertFalse(result["info"]["cached_response"])
            self.assertNotIn("_formal_declarations", result)
            self.assertEqual(result["comparator"], {"okay": False, "verdict": "error", "report": report})
            self.assertEqual(result["tool_messages"]["errors"], [f"Comparator error: {report}"])
        self.judge.assert_not_called()
        self.assertEqual(self.worker_run.call_count, 2)

        engine_verdict = self.request(use_comparator=False)
        self.assertIs(engine_verdict["okay"], True)
        self.assertNotIn("comparator", engine_verdict)
        self.assertNotIn("_formal_declarations", engine_verdict)

        self.config.bundled = False
        self.request()
        self.judge.assert_called_once_with(self.config, self.body["formal_statement"], self.body["content"],
                                           manifest["theorems"], [])

    def test_invalid_inputs_record_user_errors_without_dispatch_or_cache_entries(self):
        cases = [
            ("check", {"environment": 42, "content": "example : True := by trivial"}, "environment"),
            ("check", {"environment": "offline", "content": "example : True := by trivial"}, "Unknown environment"),
            ("check", {"environment": self.env.name}, "content"),
            ("check", {"environment": self.env.name, "content": "example : True := by trivial", "timeout_seconds": False}, "Number expected"),
            ("check", {"environment": self.env.name, "content": "example : True := by trivial", "timeout_seconds": -5}, "between"),
            ("merge", {"environment": self.env.name, "documents": ["source", 1]}, "List of strings"),
        ]
        for tool, body, reason in cases:
            with self.subTest(tool=tool, reason=reason):
                response = self.gateway.run_tool(tool, body, self.identity, 80)
                self.assertIn(reason, response["user_error"])
                self.assertFalse(response["info"]["cached_response"])
                stored = self.history.call_args.args
                self.assertEqual(stored[3], body)
                self.assertEqual(stored[5:7], ("user_error", None))
                self.assertEqual(stored[-1], response["info"]["request_id"])
        self.worker_run.assert_not_called()
        self.assertEqual(self.gateway.cache.stats()["size"], 0)

    def test_transient_worker_failure_is_not_reused_as_a_proof_verdict(self):
        self.worker_run.side_effect = [Outcome({"error": "worker offline"}, 5, 9),
                                      Outcome({"okay": False, "failed_declarations": ["t"]}, 3, 10)]
        results = [self.request(use_comparator=False) for _ in range(3)]
        self.assertEqual(results[0]["error"], "worker offline")
        self.assertEqual(results[1]["failed_declarations"], ["t"])
        self.assertIs(results[2]["okay"], False)
        self.assertEqual([r["info"]["execution_time_ms"] for r in results], [9, 10, 0])
        self.assertEqual([c.args[5:7] for c in self.history.call_args_list], [("error", None), ("ok", False), ("ok", False)])

    def test_catalog_reports_validation_independently_from_live_capacity(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("gateway.server.ROOT", root):
            entry, = self.gateway.catalog()
            self.assertEqual(entry, {**self.env.public(), "available": True, "validated": False})
            log = root / "logs/catalog-validation.tsv"
            log.parent.mkdir()
            header = "environment\tcompiler\tbuild\tsmoke\n"
            log.write_text(header + "incomplete\n" + self.env.name + "\tcore\tok\tfail\n")
            self.assertFalse(self.gateway.catalog()[0]["validated"])
            log.write_text(header + self.env.name + "\tcore\tok\tok\n")
            with patch.object(self.gateway.pool, "enabled", return_value=False):
                entry, = self.gateway.catalog()
                self.assertEqual(entry, {**self.env.public(), "available": False, "validated": True})
                rejected = self.gateway.run_tool("check", {"environment": self.env.name, "content": "#check Nat"},
                                                 self.identity, 45)
                self.assertIn("Available environments: none", rejected["user_error"])
                self.worker_run.assert_not_called()
                status = self.gateway.status()
                self.assertEqual(status["capacity"]["healthy_available"], 0)
                self.assertFalse(status["environments"][self.env.name]["image_present"])

    def test_live_status_counts_available_workers_and_cached_requests(self):
        payload = {"environment": self.env.name, "content": "#check Nat", "timeout_seconds": 5}
        first = self.gateway.run_tool("check", payload, self.identity, 60)
        second = self.gateway.run_tool("check", payload, self.identity, 60)
        self.assertEqual([r["info"]["cached_response"] for r in [first, second]], [False, True])
        self.worker_run.assert_called_once()
        status = self.gateway.status()
        capacity = self.gateway.settings.max_workers
        self.assertEqual((status["capacity"]["total_capacity"], status["capacity"]["healthy_available"]), (capacity, capacity))
        self.assertEqual(status["executors"][self.gateway.hostname]["environments"], [self.env.name])
        self.assertEqual(status["cache"]["size"], 1)
        self.assertEqual(status["queue"]["current_size"], 0)

    def test_tool_specific_field_types_are_checked_before_worker_dispatch(self):
        for tool, field, value in [
            ("check", "names", "Nat"), ("check", "global_options", []),
            ("check", "run_env_linters", "true"), ("disprove", "verbosity", True),
        ]:
            with self.subTest(tool=tool, field=field):
                body = {"environment": self.env.name, "content": "#check Nat", field: value}
                result = self.gateway.run_tool(tool, body, self.identity, 80)
                self.assertIn("invalid args: " + field, result["user_error"])
                self.assertFalse(result["info"]["cached_response"])
        self.worker_run.assert_not_called()

    def test_comparator_for_a_different_environment_leaves_the_lean_verdict_available(self):
        self.config.available.return_value = None
        self.config.environment = "another-environment"
        result = self.request()
        self.judge.assert_not_called()
        self.assertTrue(result["okay"])
        self.assertEqual(result["comparator"]["verdict"], "unavailable")
        self.assertIn(self.config.environment, result["tool_messages"]["warnings"][0])
