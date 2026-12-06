"""Keep the development worker's line protocol faithful to the gateway test fixture."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import runpy
import sys
import unittest
from unittest.mock import patch

from gateway import fake_worker as worker


class DevelopmentWorker(unittest.TestCase):
    def test_ready_precedes_replies_and_errors_do_not_consume_the_next_request(self):
        requests = ["", "unfinished", "{}", json.dumps({"id": "missing", "tool": "check"}),
                    json.dumps({"id": "proof", "tool": "check", "args": {"content": "example : True := by trivial"}})]
        out, errors = StringIO(), StringIO()
        with patch.object(sys, "stdin", StringIO("\n".join(requests))), patch.object(sys, "argv", ["worker", "--env", "local"]), \
                redirect_stderr(errors), redirect_stdout(out):
            runpy.run_path(worker.__file__, run_name="__main__")
        ready, parse_error, missing_tool, missing_args, proof = map(json.loads, out.getvalue().splitlines())
        self.assertEqual(ready, {"event": "ready", "environment": "local", "imports": ["Mathlib"], "import_ms": 1})
        for error in (parse_error, missing_tool):
            self.assertIsNone(error["id"])
            self.assertIn("bad request line", error["result"]["internal_error"])
        self.assertEqual(errors.getvalue().count("bad request line"), 2)
        self.assertEqual(missing_args["id"], "missing")
        self.assertIn("String expected", missing_args["result"]["user_error"])
        self.assertEqual(proof["id"], "proof")
        self.assertTrue(proof["result"]["okay"])
        self.assertEqual(proof["result"]["content"], "example : True := by trivial\n")

    def test_merge_checks_documents_and_preserves_diagnostics_and_elapsed_time(self):
        self.assertIn("List expected", worker.handle("merge", {})["user_error"])
        docs = ["-- fake: sleep 0.25", "-- fake: lean_error first", "-- fake: lean_error",
                "-- fake: unknown", "theorem t : True := by trivial"]
        with patch.object(worker.time, "sleep") as sleep, patch.object(worker.time, "monotonic", side_effect=[10.0, 10.25]):
            result = worker.handle("merge", {"documents": docs})
        sleep.assert_called_once_with(0.25)
        self.assertEqual(result["lean_messages"]["errors"], ["first", "fake Lean error"])
        self.assertEqual(result["content"], "\n".join(docs) + "\n")
        self.assertFalse(result["okay"])
        self.assertEqual(result["timings"], {"parse_ms": 1, "total_ms": 252})

    def test_failures_reproduce_the_worker_pool_protocol(self):
        for hook in ("user_error", "internal_error"):
            for message in ("", "diagnostic"):
                with self.subTest(hook=hook, message=message):
                    self.assertEqual(worker.handle("check", {"content": f"-- fake: {hook} {message}"}),
                                     {hook: message or "fake " + hook.replace("_", " ")})
        with redirect_stdout(StringIO()) as out:
            self.assertTrue(worker.handle("check", {"content": "-- fake: garbage"})["okay"])
        self.assertEqual(out.getvalue(), "this is not JSON\n")
        for hook, code in [("crash", 1), ("oom", 137)]:
            with self.subTest(hook=hook), patch.object(worker.os, "_exit", side_effect=SystemExit(code)) as terminate, \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stopped:
                worker.handle("check", {"content": f"-- fake: {hook}"})
            terminate.assert_called_once_with(code)
            self.assertEqual(stopped.exception.code, code)
