"""The gateway and other subprocess clients depend on this JSON-lines protocol."""
import json
import os
import subprocess
import unittest

from tests.integration.core_gateway import ROOT


class CompiledWorkerProtocol(unittest.TestCase):
    def start(self, flags, requests=(), imports=None):
        lean = ROOT / "lean"
        env = os.environ.copy()
        env["LEAN_SYSROOT"] = subprocess.check_output(["lean", "--print-prefix"], cwd=lean, text=True).strip()
        if imports is None:
            env.pop("ENGINE_IMPORTS", None)
        else:
            env["ENGINE_IMPORTS"] = imports
        lines = [item if isinstance(item, str) else json.dumps(item) for item in requests]
        worker = lean / ".lake/build/bin/engine-worker"
        return subprocess.run([worker, *flags], input="\n".join(lines) + "\n", env=env, cwd=lean,
                              text=True, capture_output=True, timeout=30)

    def exchange(self, flags, requests, imports=None):
        result = self.start(flags, requests, imports)
        self.assertEqual(result.returncode, 0, result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(events, result.stderr)
        ready = events[0]
        self.assertEqual(ready["event"], "ready")
        self.assertIsInstance(ready["import_ms"], int)
        self.assertGreaterEqual(ready["import_ms"], 0)
        return ready, events[1:]

    def test_worker_recovers_on_the_same_stream_and_preserves_request_ids(self):
        source = "import Init\r\ntheorem answer : True := trivial\r\n"
        requests = [
            "", "   ", "{", {}, {"id": 0, "tool": False},
            {"id": "missing", "tool": "unknown"},
            {"id": "invalid", "tool": "check", "args": {"content": 7}},
            {"id": "valid", "tool": "check", "args": {"content": source, "timeout_seconds": 10}},
            {"id": 42, "tool": "theorem2sorry", "args": {"content": source}},
        ]
        ready, replies = self.exchange(["--name", "protocol", "--imports", "import Init"], requests)
        self.assertEqual(ready["environment"], "protocol")
        self.assertEqual(set(ready["imports"]), {"Init"})
        self.assertEqual([reply["id"] for reply in replies], [None, None, 0, "missing", "invalid", "valid", 42])
        self.assertTrue(all(set(reply) == {"id", "result"} for reply in replies))
        results = [reply["result"] for reply in replies]
        self.assertIn("invalid request JSON", results[0]["user_error"])
        self.assertEqual(results[1:4], [{"user_error": "Unknown tool: "}, {"user_error": "Unknown tool: "},
                                       {"user_error": "Unknown tool: unknown"}])
        self.assertEqual(results[4], {"user_error": "invalid args: content: String expected"})
        self.assertIs(results[5]["okay"], True)
        self.assertEqual(results[5]["failed_declarations"], [])
        self.assertEqual(results[6]["content"], source.replace("trivial", "sorry"))

    def test_invalid_startup_headers_exit_before_readiness(self):
        for header, diagnostic in [
            ("import Init\nimport", "expected identifier"),
            ("import Init\n#check Nat", "<header>:2:0"),
            ("import MissingEurekaEnvironment", "MissingEurekaEnvironment"),
        ]:
            with self.subTest(header=header):
                result = self.start(["--imports", "import Init"], imports=header)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn("PANIC", result.stderr)

    def test_environment_header_overrides_cli_and_eof_stops_the_worker(self):
        ready, replies = self.exchange(["--imports", "import DoesNotExist"], [], imports=r"import Init\nimport Lean")
        self.assertEqual(ready["environment"], "lean")
        self.assertEqual(set(ready["imports"]), {"Init", "Lean"})
        self.assertEqual(replies, [])
