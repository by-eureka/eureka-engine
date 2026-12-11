"""The gateway and other subprocess clients depend on this JSON-lines protocol."""
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.integration.core_gateway import ROOT, worker_binary

WORKER = worker_binary()


def delayed_goal_rendering(markers, milliseconds):
    return (
        "import Lean\nopen Lean PrettyPrinter.Delaborator\n"
        "def StateTarget (_ : Nat) : Prop := True\n"
        "@[delab app.StateTarget] def traceState : Delab := do\n"
        "  let some n := ← Meta.getNatValue? (← SubExpr.getExpr).appArg! | failure\n"
        f'  IO.FS.writeFile ({json.dumps(str(markers) + "/")} ++ toString n) "printed"\n'
        f"  IO.sleep {milliseconds}\n"
        "  let target := mkIdent `StateTarget\n"
        "  let index := Syntax.mkNumLit (toString n)\n"
        "  `($target:ident $index:num)\n"
    )


class CompiledWorkerProtocol(unittest.TestCase):
    @unittest.skipUnless(Path("/proc/self/task").is_dir(), "requires Linux process thread counts")
    def test_warm_worker_reuses_its_deadline_thread_after_successful_requests(self):
        lean = ROOT / "lean"
        env = dict(os.environ, ENGINE_IMPORTS="import Init",
                   LEAN_SYSROOT=subprocess.check_output(["lean", "--print-prefix"], cwd=lean, text=True).strip())
        with tempfile.TemporaryFile(mode="w+") as stderr, subprocess.Popen(
                [WORKER], cwd=lean, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                text=True) as worker:
            try:
                def read_reply():
                    self.assertTrue(select.select([worker.stdout], [], [], 15)[0], "worker did not reply")
                    return json.loads(worker.stdout.readline())

                self.assertEqual(read_reply()["event"], "ready")
                threads = Path(f"/proc/{worker.pid}/task")
                for number in range(49):
                    source = f"import Init\ntheorem proof{number} : True := trivial\n"
                    worker.stdin.write(json.dumps({"id": number, "tool": "check", "args": {
                        "content": source, "timeout_seconds": 120,
                    }}) + "\n")
                    worker.stdin.flush()
                    reply = read_reply()
                    self.assertEqual(reply["id"], number)
                    self.assertIs(reply["result"]["okay"], True, reply)
                    if number == 0:
                        initial = len(list(threads.iterdir()))
                after_batch = len(list(threads.iterdir()))
                self.assertLessEqual(after_batch, initial + 2, f"threads grew from {initial} to {after_batch}")
                worker.stdin.close()
                self.assertEqual(worker.wait(timeout=5), 0)
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait(timeout=5)

    def start(self, flags, requests=(), imports=None, *, terminate_last=True):
        lean = ROOT / "lean"
        env = os.environ.copy()
        env["LEAN_SYSROOT"] = subprocess.check_output(["lean", "--print-prefix"], cwd=lean, text=True).strip()
        if imports is None:
            env.pop("ENGINE_IMPORTS", None)
        else:
            env["ENGINE_IMPORTS"] = imports
        lines = [item if isinstance(item, str) else json.dumps(item) for item in requests]
        transcript = "\n".join(lines) + ("\n" if terminate_last else "")
        return subprocess.run([WORKER, *flags], input=transcript, env=env, cwd=lean,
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

    def test_warm_worker_only_checks_complete_requests_at_eof(self):
        source = "import Init\ntheorem accepted : True := trivial\n"
        requests = [{"id": number, "tool": "check", "args": {"content": source}} for number in (1, 2)]
        for terminated in (False, True):
            with self.subTest(terminated=terminated):
                run = self.start([], requests, imports="import Init", terminate_last=terminated)
                self.assertEqual(run.returncode, 0, run.stderr)
                ready, *replies = map(json.loads, run.stdout.splitlines())
                self.assertEqual(ready["event"], "ready")
                self.assertEqual([reply["id"] for reply in replies], [1, 2] if terminated else [1])
                for reply in replies:
                    self.assertIs(reply["result"]["okay"], True, reply)
                    self.assertEqual(reply["result"]["content"], source)

    def test_warm_worker_stops_collecting_proof_states_at_the_deadline(self):
        count = 32
        with tempfile.TemporaryDirectory() as folder:
            markers = Path(folder)
            source = (
                delayed_goal_rendering(markers, 125)
                + "theorem ordinary : StateTarget 0 := by\n"
                + "".join(f"  change StateTarget {i}\n" for i in range(count))
                + "  exact True.intro\n"
            )
            request = {"id": "states", "tool": "extract_proof_states",
                       "args": {"content": source, "timeout_seconds": 2}}
            followup = {"id": "next", "tool": "check",
                        "args": {"content": "import Lean\ntheorem ready : True := trivial\n"}}
            _, [timed, checked] = self.exchange([], [request, followup], imports="import Lean")
            self.assertEqual(timed["id"], "states")
            self.assertEqual(timed["result"].get("error_type"), "LeanTimeout", timed)
            self.assertNotIn("proof_states", timed["result"])
            self.assertTrue((markers / "0").is_file(), "deadline fired before proof states were printed")
            self.assertFalse((markers / str(count - 1)).exists(), "the worker printed the last goal after cancellation")
            self.assertEqual(checked["id"], "next")
            self.assertIs(checked["result"]["okay"], True, checked)

    def test_warm_worker_reuses_rendering_on_proof_comment_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            prelude = delayed_goal_rendering(Path(folder), 100)
            source = (
                prelude + "theorem draft : StateTarget 0 := by\n  skip\n"
                + "  -- The goal is still pending.\n" * 48
                + "  exact True.intro\n"
            )
            request = {"id": "review", "tool": "extract_proof_states", "args": {
                "content": source, "timeout_seconds": 3,
            }}
            _, [reply] = self.exchange([], [request], imports="import Lean")
            self.assertEqual(reply["id"], "review")
            result = reply["result"]
            self.assertNotIn("error_type", result, result)
            self.assertEqual(result["lean_messages"]["errors"], [])
            self.assertFalse(result["truncated"])
            first = prelude.count("\n") + 1
            last = source.count("\n")
            expected = [{"line": number, "proof_state": "⊢ StateTarget 0"}
                        for number in range(first, last)]
            expected.extend({"line": number, "proof_state": "no goals"} for number in (last, last + 1))
            self.assertEqual(result["proof_states"], expected)

    def test_warm_worker_stops_extracting_declaration_documents_at_the_deadline(self):
        count = 900
        # Each replayable document keeps the active options, making extraction
        # substantially more expensive than elaborating these simple theorems.
        source = "import Init\n" + "set_option maxHeartbeats 200000\n" * count
        source += "".join(f"theorem claim{i} : True := trivial\n" for i in range(count))
        flags = ["--imports", "import Init"]
        request = {"id": "extract", "tool": "extract_theorems",
                   "args": {"content": source, "timeout_seconds": 20}}
        _, [baseline] = self.exchange(flags, [request])
        self.assertEqual(len(baseline["result"]["documents"]), count)
        timings = baseline["result"]["timings"]
        extraction_ms = timings["total_ms"] - timings["parse_ms"]
        deadline_ms = timings["parse_ms"] + extraction_ms / 5
        request["args"]["timeout_seconds"] = deadline_ms / 1000
        followup = {"id": "next", "tool": "check",
                    "args": {"content": "import Init\ntheorem ready : True := trivial\n"}}
        started = time.monotonic()
        ready, [timed, checked] = self.exchange(flags, [request, followup])
        elapsed_ms = (time.monotonic() - started) * 1000 - ready["import_ms"]
        self.assertEqual(timed["id"], "extract")
        self.assertEqual(timed["result"]["error_type"], "LeanTimeout")
        self.assertNotIn("documents", timed["result"])
        self.assertEqual(checked["id"], "next")
        self.assertIs(checked["result"]["okay"], True, checked)
        self.assertLess(elapsed_ms, deadline_ms + extraction_ms / 2 + 80,
                        f"the worker kept extracting after the {deadline_ms:.0f}ms deadline")

    def test_warm_worker_cancels_an_async_proof_before_reusing_the_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "proof"
            path = json.dumps(str(marker))
            source = (
                "import Lean\nopen Lean Elab Tactic\n"
                'elab "waitForRequestCancellation" : tactic => do\n'
                "  let some token := (← readThe Core.Context).cancelTk?\n"
                '    | throwError "missing cancellation token"\n'
                f'  IO.FS.writeFile {path} "started"\n'
                "  let limit := (← IO.monoMsNow) + 10000\n"
                "  while !(← token.isSet) && (← IO.monoMsNow) < limit do\n"
                "    IO.sleep 10\n"
                "  if ← token.isSet then\n"
                f'    IO.FS.writeFile {path} "cancelled"\n'
                "    Lean.throwInterruptException\n"
                '  throwError "request cancellation did not reach the proof"\n'
                "set_option Elab.async true in\n"
                "theorem pending : True := by waitForRequestCancellation\n"
            )
            request = {"id": "async", "tool": "extract_proof_states",
                       "args": {"content": source, "timeout_seconds": 2}}
            followup = {"id": "next", "tool": "check",
                        "args": {"content": "import Lean\ntheorem ready : True := trivial\n"}}
            _, [timed, checked] = self.exchange([], [request, followup], imports="import Lean")
            self.assertEqual(timed["id"], "async")
            self.assertEqual(timed["result"].get("error_type"), "LeanTimeout", timed)
            self.assertEqual(marker.read_text(), "cancelled")
            self.assertEqual(checked["id"], "next")
            self.assertIs(checked["result"]["okay"], True, checked)
            self.assertEqual(checked["result"]["lean_messages"], {"errors": [], "warnings": [], "infos": []})

    def test_warm_worker_finishes_many_async_proofs_within_the_deadline(self):
        count = 1600
        source = "import Init\nset_option Elab.async true\n" + "".join(
            f"theorem claim{number} : True := by trivial\n" for number in range(count)
        )
        request = {"id": "batch", "tool": "check", "args": {"content": source, "timeout_seconds": 5}}
        _, [reply] = self.exchange([], [request], imports="import Init")
        self.assertEqual(reply["id"], "batch")
        self.assertIs(reply["result"].get("okay"), True, reply)
        self.assertEqual(reply["result"]["failed_declarations"], [])
        self.assertEqual(reply["result"]["lean_messages"]["errors"], [])

    def test_worker_validates_deadlines_in_both_import_modes(self):
        invalid = "invalid args: timeout_seconds: must be positive and fit in an unsigned 32-bit millisecond deadline"
        cases = [
            ("0", {"user_error": invalid}),
            ("-2", {"user_error": invalid}),
            ("4294967.296", {"user_error": invalid}),
            ("1e999", {"user_error": invalid}),
            ('"fast"', {"user_error": "invalid args: timeout_seconds: Float expected"}),
            ("0.0001", {"error_type": "LeanTimeout"}),
            ("4294967.295", {"okay": True}),
            ("null", {"okay": True}),
            ("2", {"okay": True}),
        ]
        source = json.dumps("import Init\ntheorem readyAgain : True := trivial\n")
        requests = []
        for ignore_imports in (True, False):
            for timeout, _ in cases:
                # Keep the large numeric exponent as JSON instead of serializing an infinite Python float.
                requests.append(
                    f'{{"id":{len(requests)},"tool":"check","args":{{"content":{source},'
                    f'"ignore_imports":{json.dumps(ignore_imports)},"timeout_seconds":{timeout}}}}}'
                )
        _, replies = self.exchange(["--imports", "import Init"], requests)
        self.assertEqual([reply["id"] for reply in replies], list(range(len(requests))))
        for reply, (timeout, expected) in zip(replies, cases * 2, strict=True):
            with self.subTest(request_id=reply["id"], timeout=timeout):
                self.assertEqual({key: reply["result"].get(key) for key in expected}, expected, reply)

    def test_strict_merge_replays_the_combined_header_in_the_isolated_worker(self):
        left = "import Lean.Environment\ndef mergedEnvironment := Lean.Environment\n"
        right = "import Lean.Parser\ndef mergedParser := Lean.Parser.Parser\n"
        reverse = "import Lean.Parser\nimport Lean.Environment\n"
        forward = "import Lean.Environment\nimport Lean.Parser\n"
        proof = "import Init\ntheorem nextProof : True := trivial\n"
        args = {"ignore_imports": False, "timeout_seconds": 10}
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": "merged", "tool": "merge", "args": {**args, "documents": [left, right]}},
            {"id": "unchecked", "tool": "merge",
             "args": {**args, "documents": [left, right], "reparse": False}},
            {"id": "conflict", "tool": "merge", "args": {**args, "documents": [forward, reverse]}},
            {"id": "next", "tool": "check", "args": {"content": proof}},
        ])
        self.assertEqual([reply["id"] for reply in replies], ["merged", "unchecked", "conflict", "next"])
        checked, unchecked, conflict, following = [reply["result"] for reply in replies]
        self.assertEqual(checked["lean_messages"]["errors"], [], checked)
        self.assertEqual(checked["tool_messages"]["errors"], [], checked)
        self.assertTrue(checked["content"].startswith(forward), checked)
        self.assertEqual(unchecked["content"], checked["content"])
        self.assertEqual(conflict, {"user_error": "cannot merge documents with conflicting import order"})
        self.assertIs(following["okay"], True, following)

    def test_strict_worker_rejects_invalid_deadlines(self):
        for flags, diagnostic in (
            (["--strict-request"], "missing strict-import deadline"),
            (["--strict-request", "not-a-number"], "missing strict-import deadline"),
            (["--strict-request", "4294967296"], "strict-import deadline exceeds 4294967295 milliseconds"),
        ):
            with self.subTest(flags=flags):
                result = self.start(flags)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(diagnostic, result.stderr)

    def test_expired_strict_worker_leaves_its_reply_file_untouched(self):
        request = {"id": "expired", "tool": "check", "args": {
            "content": "example : True := trivial", "ignore_imports": False,
        }}
        with tempfile.TemporaryDirectory() as directory:
            reply = Path(directory) / "reply"
            with patch.dict(os.environ, {"EUREKA_STRICT_REPLY_FILE": str(reply)}):
                for requests in ([], [request]):
                    with self.subTest(complete_request=bool(requests)):
                        reply.write_text("untouched")
                        result = self.start(["--strict-request", "0"], requests, imports="import Init",
                                            terminate_last=bool(requests))
                        self.assertEqual(result.returncode, 124, result.stderr)
                        self.assertEqual(result.stdout, "")
                        self.assertTrue(reply.is_file(), "the expired worker removed its reply file")
                        self.assertEqual(reply.read_text(), "untouched")

    def test_standalone_strict_worker_does_not_fall_back_when_the_reply_file_cannot_open(self):
        with tempfile.TemporaryDirectory(prefix="eureka-strict-reply-") as directory:
            reply = Path(directory) / "reply-file"
            reply.mkdir()
            with patch.dict(os.environ, {"EUREKA_STRICT_REPLY_FILE": str(reply)}):
                result = self.start(["--strict-request", "5000"])
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn(str(reply), result.stderr)
            self.assertTrue(reply.is_dir())

    def test_standalone_strict_worker_writes_one_reply_to_stdout(self):
        lean = ROOT / "lean"
        env = dict(os.environ, ENGINE_IMPORTS="import Init",
                   LEAN_SYSROOT=subprocess.check_output(["lean", "--print-prefix"], cwd=lean, text=True).strip())
        env.pop("EUREKA_STRICT_REPLY_FILE", None)
        request = {"id": "direct", "tool": "check", "args": {
            "content": "import Init\nexample : True := trivial\n", "ignore_imports": False,
        }}
        with tempfile.TemporaryFile(mode="w+") as stderr, subprocess.Popen(
                [WORKER, "--strict-request", "5000"], cwd=lean, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True) as worker:
            try:
                worker.stdin.write(json.dumps(request) + "\n")
                worker.stdin.flush()
                self.assertTrue(select.select([worker.stdout], [], [], 10)[0], "strict worker did not reply")
                reply = json.loads(worker.stdout.readline())
                self.assertEqual(reply["id"], "direct")
                self.assertIs(reply["result"]["okay"], True, reply)
                self.assertEqual(worker.wait(timeout=5), 0)
                self.assertEqual(worker.stdout.read(), "")
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait(timeout=5)

    def test_standalone_strict_runtime_discovery_stops_on_deadline_or_parent_loss(self):
        request = {"id": "startup", "tool": "check", "args": {
            "content": "example : True := trivial", "ignore_imports": False,
        }}
        for parent_closes, milliseconds, status in [(False, "1500", 124), (True, "30000", 1)]:
            with self.subTest(parent_closes=parent_closes), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                started = root / "started"
                launcher = root / "lean"
                launcher.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nimport time\n"
                                    f"Path({str(started)!r}).touch()\ntime.sleep(20)\n")
                launcher.chmod(0o700)
                env = dict(os.environ, PATH=f"{root}{os.pathsep}{os.environ['PATH']}")
                env.pop("LEAN_SYSROOT", None)
                env.pop("EUREKA_STRICT_REPLY_FILE", None)
                with subprocess.Popen([WORKER, "--strict-request", milliseconds], env=env, cwd=root,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      start_new_session=True, text=True) as worker:
                    try:
                        worker.stdin.write(json.dumps(request) + "\n")
                        worker.stdin.flush()
                        if parent_closes:
                            limit = time.monotonic() + 5
                            while not started.exists() and worker.poll() is None and time.monotonic() < limit:
                                time.sleep(0.02)
                            self.assertTrue(started.exists(), "runtime discovery did not begin")
                            worker.stdin.close()
                        self.assertEqual(worker.wait(timeout=6), status)
                        self.assertTrue(started.exists(), "worker stopped before discovery began")
                        self.assertEqual(worker.stdout.read(), "")
                    finally:
                        try:
                            os.killpg(worker.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        worker.wait(timeout=5)

    def test_strict_worker_skips_runtime_discovery_when_its_owner_sends_no_complete_line(self):
        sysroot = subprocess.check_output(["lean", "--print-prefix"], cwd=ROOT / "lean", text=True).strip()
        request = json.dumps({"id": "partial", "tool": "check", "args": {
            "content": "example : True := trivial", "ignore_imports": False,
        }})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            started = root / "discovery-started"
            launcher = root / "lean"
            launcher.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                                f"Path({str(started)!r}).touch()\nprint({sysroot!r})\n")
            launcher.chmod(0o700)
            env = dict(os.environ, PATH=f"{root}{os.pathsep}{os.environ['PATH']}", ENGINE_IMPORTS="import Init")
            env.pop("LEAN_SYSROOT", None)
            env.pop("EUREKA_STRICT_REPLY_FILE", None)
            for payload in ("", request):
                with self.subTest(empty=not payload):
                    # Exercise both disconnects many times so starting the runtime
                    # speculatively cannot hide behind the owner thread's exit.
                    for _ in range(8):
                        process = subprocess.run([WORKER, "--strict-request", "2000"], cwd=root, env=env,
                                                 input=payload, text=True, capture_output=True, timeout=5)
                        self.assertEqual(process.returncode, 1, process.stderr)
                        self.assertEqual(process.stdout, "")
                        self.assertFalse(started.exists(), "an unfinished frame started runtime discovery")

    def test_strict_import_replies_keep_the_parent_stream_and_environment_intact(self):
        ready, replies = self.exchange(["--name", "core", "--imports", "import Init"], [
            {"id": "isolated", "tool": "check", "args": {
                "content": "import Lean\n#check Lean.Environment\n", "ignore_imports": False}},
            {"id": "warm", "tool": "check", "args": {
                "content": "import Init\n#check Lean.Environment\n"}},
        ])
        self.assertEqual(ready["environment"], "core")
        self.assertEqual(set(ready["imports"]), {"Init"})
        self.assertEqual([reply["id"] for reply in replies], ["isolated", "warm"])
        isolated, warm = [reply["result"] for reply in replies]
        self.assertIs(isolated["okay"], True, isolated)
        self.assertIs(warm["okay"], False, warm)
        self.assertIn("Lean.Environment", warm["lean_messages"]["errors"][0])

    def test_strict_import_deadline_preserves_the_warm_worker(self):
        slow = "import Init.System.IO\n#eval IO.sleep 15000\n"
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": "deadline", "tool": "check", "args": {"content": slow, "timeout_seconds": 0.25,
                                                          "ignore_imports": False}},
            {"id": "next", "tool": "check", "args": {"content": "import Init\nexample : True := trivial"}},
        ])
        self.assertEqual([reply["id"] for reply in replies], ["deadline", "next"])
        self.assertEqual(replies[0]["result"]["error_type"], "LeanTimeout")
        self.assertIn("0.25", replies[0]["result"]["error"])
        self.assertIs(replies[1]["result"]["okay"], True, replies[1])

    def test_strict_reply_does_not_wait_for_a_lean_subprocess_to_close_stdout(self):
        helper = (
            "from pathlib import Path\nimport sys, time\n"
            "root = Path(sys.argv[1])\n(root / 'started').touch()\n"
            "print('checking helper input', flush=True)\n"
            "until = time.monotonic() + 20\n"
            "while not (root / 'release').is_file() and time.monotonic() < until:\n"
            "    time.sleep(0.02)\n"
            "(root / 'finished').touch()\n"
        )
        lean = ROOT / "lean"
        sysroot = subprocess.check_output(["lean", "--print-prefix"], cwd=lean, text=True).strip()
        for times_out in (False, True):
            with self.subTest(times_out=times_out), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                replies = root / "tmp"
                replies.mkdir()
                script = root / "helper.py"
                script.write_text(helper)
                args = ", ".join(json.dumps(str(arg)) for arg in (script, root))
                source = (
                    "import Init.System.IO\n#eval (do\n"
                    f"  let child ← IO.Process.spawn {{ cmd := {json.dumps(sys.executable)}, args := #[{args}], "
                    "stdin := .null, stdout := .inherit, stderr := .null }\n"
                    + ("  discard child.wait : IO Unit)\n" if times_out else "  pure () : IO Unit)\n")
                    + "theorem finished : True := trivial\n"
                )
                env = dict(os.environ, LEAN_SYSROOT=sysroot, ENGINE_IMPORTS="import Init", TMPDIR=str(replies))
                with tempfile.TemporaryFile(mode="w+") as stderr, subprocess.Popen(
                        [WORKER], cwd=lean, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                        text=True) as worker:
                    def exchange(id_, proof, timeout):
                        request = {"id": id_, "tool": "check", "args": {
                            "content": proof, "ignore_imports": False, "timeout_seconds": timeout,
                        }}
                        worker.stdin.write(json.dumps(request) + "\n")
                        worker.stdin.flush()
                        self.assertTrue(select.select([worker.stdout], [], [], 8)[0],
                                        "strict reply waited for the helper subprocess")
                        row = json.loads(worker.stdout.readline())
                        self.assertEqual(row["id"], id_)
                        return row["result"]

                    try:
                        self.assertTrue(select.select([worker.stdout], [], [], 10)[0], "worker did not start")
                        self.assertEqual(json.loads(worker.stdout.readline())["event"], "ready")
                        result = exchange("strict", source, 2 if times_out else 10)
                        self.assertTrue((root / "started").is_file(), result)
                        self.assertFalse((root / "finished").is_file(), "helper finished before the strict reply")
                        if times_out:
                            self.assertEqual(result.get("error_type"), "LeanTimeout", result)
                        else:
                            self.assertIs(result["okay"], True, result)
                        self.assertEqual(list(replies.iterdir()), [], "strict reply file was left behind")
                        checked = exchange("next", "import Init\nexample : True := trivial\n", 5)
                        self.assertIs(checked["okay"], True, checked)
                        self.assertEqual(list(replies.iterdir()), [], "follow-up reply file was left behind")
                        worker.stdin.close()
                        self.assertEqual(worker.wait(timeout=5), 0)
                    finally:
                        (root / "release").touch()
                        if worker.poll() is None:
                            worker.kill()
                            worker.wait(timeout=5)
                        finish = time.monotonic() + 5
                        while ((root / "started").is_file() and not (root / "finished").is_file()
                               and time.monotonic() < finish):
                            time.sleep(0.02)

    def test_verifier_keeps_symbolic_answers_in_the_worker_reply(self):
        formal = ("import Init\ndef answer : Nat := sorry\ndef namedAnswer : Nat := answer\n"
                  "theorem claim : namedAnswer = 0 := sorry\n")
        candidate = ("import Init\ndef answer : Nat := 0\ndef namedAnswer : Nat := answer\n"
                     "theorem claim : answer = 0 := rfl\n")
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": label, "tool": "verify_proof", "args": {
                "content": source, "formal_statement": formal, "timeout_seconds": 5,
            }}
            for label, source in (("changed", candidate.replace("answer = 0", "0 = 0")), ("preserved", candidate))
        ])
        self.assertEqual([reply["id"] for reply in replies], ["changed", "preserved"])
        changed, preserved = [reply["result"] for reply in replies]
        self.assertEqual(changed["lean_messages"]["errors"], [], changed)
        self.assertIs(changed["okay"], False, changed)
        self.assertEqual(changed["failed_declarations"], ["claim"])
        self.assertIs(preserved["okay"], True, preserved)
        self.assertEqual(preserved["failed_declarations"], [])

    def test_verifier_reports_theorems_emitted_by_macros(self):
        contract = Path(__file__).resolve().parents[1] / "contracts/proof-results.json"
        cases = {row["name"]: row for row in json.loads(contract.read_text())}
        expected = {
            "omitted macro-generated theorem fails verification": ["Tasks.Trial.result"],
            "unfinished macro-generated proof fails verification": ["result"],
            "generated theorem verifies without the parser helper": ["present"],
            "negation of a macro-generated theorem verifies": ["refutable"],
            "unfinished generated theorem in a mixed mutual block fails verification": ["Claims.middle"],
        }
        for ignore_imports in (True, False):
            requests = [
                {"id": name, "tool": "verify_proof", "args": dict(cases[name]["args"], ignore_imports=ignore_imports)}
                for name in expected
            ]
            _, replies = self.exchange([], requests, imports="import Init")
            self.assertEqual([reply["id"] for reply in replies], list(expected))
            for reply in replies:
                name = reply["id"]
                with self.subTest(case=name, ignore_imports=ignore_imports):
                    result = reply["result"]
                    self.assertIs(result["okay"], cases[name]["okay"], result)
                    self.assertEqual(result["failed_declarations"], cases[name]["failed_declarations"])
                    self.assertEqual(result["_formal_declarations"], {
                        "theorems": expected[name], "definitions": [],
                    })

    def test_verifier_matches_generated_answers_in_both_import_modes(self):
        contract = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        case = next(row for row in contract
                    if row["name"] == "verification matches repeated generated opaque definitions after filling their values")
        requests = [
            {"id": mode, "tool": case["tool"], "args": dict(case["args"], ignore_imports=ignore_imports)}
            for mode, ignore_imports in (("cached", True), ("explicit", False))
        ]
        _, replies = self.exchange([], requests, imports="import Init")
        self.assertEqual([reply["id"] for reply in replies], ["cached", "explicit"])
        for reply in replies:
            with self.subTest(mode=reply["id"]):
                result = reply["result"]
                self.assertIs(result["okay"], case["okay"], result)
                self.assertEqual(result["failed_declarations"], case["failed_declarations"])
                self.assertEqual(result["tool_messages"]["errors"], [])
                definitions = result["_formal_declarations"]["definitions"]
                self.assertIs(result["_formal_declarations"]["macro_scoped"], True)
                self.assertEqual(len(definitions), 2)
                self.assertTrue(all(name.startswith("GeneratedAnswer.hidden._@.") for name in definitions))

    def test_reuses_verification_failure_names_on_a_fresh_worker(self):
        contract = ROOT / "tests/contracts/proof-results.json"
        cases = json.loads(contract.read_text())
        case = next(row for row in cases if row["name"] ==
                    "verification reports stable selectors for unfinished generated proofs")
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                args = dict(case["args"], ignore_imports=ignore_imports)
                verify = {"id": "verify", "tool": "verify_proof", "args": args}
                _, [reply] = self.exchange([], [verify], imports="import Init")
                result = reply["result"]
                self.assertIs(result["okay"], False, result)
                self.assertEqual(result["failed_declarations"], case["failed_declarations"])
                self.assertEqual(result["tool_messages"]["errors"], case["tool_errors"])

                failed = result["failed_declarations"][-1]
                check = {"id": "check", "tool": "check", "args": {
                    "content": args["content"], "names": [failed], "ignore_imports": ignore_imports,
                }}
                _, [reply] = self.exchange([], [check], imports="import Init")
                self.assertIs(reply["result"]["okay"], True, reply)
                self.assertEqual(reply["result"]["failed_declarations"], [failed])

    def test_verifier_skips_permitted_macro_generated_proofs(self):
        contract = ROOT / "tests/contracts/tool-results.json"
        cases = json.loads(contract.read_text())["additional_cases"]
        case = next(row for row in cases
                    if row["name"] == "verification skips a permitted macro-generated proof")
        for ignore_imports in (True, False):
            permitted = dict(case["args"], ignore_imports=ignore_imports)
            requests = [
                {"id": "permitted", "tool": "verify_proof", "args": permitted},
                {"id": "unpermitted", "tool": "verify_proof", "args": dict(permitted, permitted_sorries=[])},
            ]
            _, replies = self.exchange([], requests, imports="import Init")
            self.assertEqual([row["id"] for row in replies], ["permitted", "unpermitted"])
            with self.subTest(ignore_imports=ignore_imports):
                accepted, rejected = [row["result"] for row in replies]
                self.assertIs(accepted["okay"], True, accepted)
                self.assertEqual(accepted["failed_declarations"], [], accepted)
                self.assertEqual(accepted["lean_messages"]["errors"], [], accepted)
                self.assertEqual(accepted["content"], permitted["content"])
                self.assertIs(rejected["okay"], False, rejected)
                self.assertEqual(rejected["failed_declarations"], ["Tasks.pending", "Tasks.finished"], rejected)
                self.assertEqual(len(rejected["lean_messages"]["errors"]), 1, rejected)
                self.assertIn("Nat.zero", rejected["lean_messages"]["errors"][0], rejected)

    def test_full_file_check_reports_macro_generated_declarations(self):
        contract = ROOT / "tests/contracts/proof-results.json"
        cases = [case for case in json.loads(contract.read_text()) if case["name"].startswith("full-file check reports")]
        self.assertEqual(len(cases), 2)
        for ignore_imports in (True, False):
            requests = [
                {"id": case["name"], "tool": "check", "args": dict(case["args"], ignore_imports=ignore_imports)}
                for case in cases
            ]
            _, replies = self.exchange([], requests, imports="import Init")
            self.assertEqual([reply["id"] for reply in replies], [case["name"] for case in cases])
            for case, reply in zip(cases, replies, strict=True):
                with self.subTest(case=case["name"], ignore_imports=ignore_imports):
                    result = reply["result"]
                    self.assertIs(result["okay"], case["okay"], result)
                    self.assertEqual(result["failed_declarations"], case["failed_declarations"], result)
                    self.assertEqual(not result["lean_messages"]["errors"], case["okay"], result)

    def test_selected_check_keeps_generated_sibling_proofs_separate(self):
        contract = ROOT / "tests/contracts/proof-results.json"
        cases = [case for case in json.loads(contract.read_text()) if case["name"].startswith("selected check ")]
        self.assertEqual(len(cases), 3)
        complete = {"content": "import Init\ntheorem independent : True := trivial\n"}
        for ignore_imports in (True, False):
            requests = [
                {"id": case["name"], "tool": "check", "args": dict(case["args"], ignore_imports=ignore_imports)}
                for case in cases
            ]
            requests.append({"id": "follow-up", "tool": "check", "args": complete})
            _, replies = self.exchange([], requests, imports="import Init")
            self.assertEqual([reply["id"] for reply in replies], [request["id"] for request in requests])
            for case, reply in zip(cases, replies[:-1], strict=True):
                with self.subTest(case=case["name"], ignore_imports=ignore_imports):
                    self.assertIn("result", reply, reply)
                    result = reply["result"]
                    self.assertIn("okay", result, result)
                    self.assertIs(result["okay"], case["okay"], result)
                    self.assertEqual(result["failed_declarations"], case["failed_declarations"], result)
                    expected_warning = bool(case["failed_declarations"] and case["okay"])
                    self.assertEqual(len(result["lean_messages"]["warnings"]), int(expected_warning), result)
                    self.assertEqual(len(result["lean_messages"]["errors"]), int(not case["okay"]), result)
                    infos = result["tool_messages"]["infos"]
                    if case["failed_declarations"]:
                        self.assertEqual(len(infos), 1, result)
                        self.assertIn("⊢ False", infos[0], result)
                    else:
                        self.assertEqual(infos, [], result)
            self.assertIs(replies[-1]["result"]["okay"], True, replies[-1])
            self.assertEqual(replies[-1]["result"]["failed_declarations"], [])

    def test_check_selection_runs_evaluations_once(self):
        macro = (
            "open Lean\n"
            'macro "emitWithEvaluation " evaluation:command : command => do\n'
            "  let chosen := mkIdent `chosen\n"
            "  let proof ← `(command| theorem $chosen : True := trivial)\n"
            "  return ⟨mkNullNode #[evaluation, proof]⟩\n"
        )
        for ignore_imports in (True, False):
            with tempfile.TemporaryDirectory(prefix="eureka-check-eval-") as directory:
                root = Path(directory)
                def evaluation(destination):
                    return ("IO.FS.withFile " + json.dumps(str(destination))
                            + ' IO.FS.Mode.append (fun file => file.putStr "run\\n")\n')

                cases = {
                    "plain": "#eval " + evaluation(root / "plain") + "theorem chosen : True := trivial\n",
                    "generated": macro + "emitWithEvaluation #eval! " + evaluation(root / "generated"),
                }
                requests = [
                    {"id": name, "tool": "check", "args": {
                        "content": "import Init\n" + content,
                        "names": ["chosen"], "ignore_imports": ignore_imports,
                    }}
                    for name, content in cases.items()
                ]
                _, replies = self.exchange([], requests, imports="import Init")
                self.assertEqual([item["id"] for item in replies], list(cases))
                for item in replies:
                    name = item["id"]
                    with self.subTest(case=name, ignore_imports=ignore_imports):
                        result = item["result"]
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["failed_declarations"], [], result)
                        self.assertEqual((root / name).read_text(), "run\n")

    def test_check_selection_elaborates_only_referenced_proofs_once(self):
        with tempfile.TemporaryDirectory(prefix="eureka-check-dependencies-") as directory:
            root = Path(directory)
            for ignore_imports in (True, False):
                for mutual in (True, False):
                    with self.subTest(ignore_imports=ignore_imports, mutual=mutual):
                        markers = {
                            name: root / f"{ignore_imports}-{mutual}-{name}"
                            for name in ("evaluation", "helper", "target", "unrelated")
                        }

                        def record(name):
                            return (f"IO.FS.withFile {json.dumps(str(markers[name]))} "
                                    'IO.FS.Mode.append (fun file => file.putStr "run\\n")')

                        proofs = (
                            "theorem helper : True := by\n"
                            f"  run_tac liftM ({record('helper')})\n"
                            "  trivial\n"
                            "theorem target : True := by\n"
                            f"  run_tac liftM ({record('target')})\n"
                            "  exact helper\n"
                            "theorem unrelated : True := by\n"
                            f"  run_tac liftM ({record('unrelated')})\n"
                            "  trivial\n"
                        )
                        if mutual:
                            proofs = "mutual\n" + "".join(f"  {line}\n" for line in proofs.splitlines()) + "end\n"
                        source = (
                            f"import Lean\n#eval {record('evaluation')}\n{proofs}"
                            "theorem secondTarget : True := helper\n"
                            "#print axioms target\n"
                        )
                        request = {"id": "check", "tool": "check", "args": {
                            "content": source, "names": ["target", "secondTarget"],
                            "ignore_imports": ignore_imports,
                        }}
                        _, [reply] = self.exchange([], [request], imports="import Lean")
                        result = reply["result"]
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["failed_declarations"], [], result)
                        self.assertEqual(result["tool_messages"]["warnings"], [], result)
                        self.assertTrue(any("'target' does not depend on any axioms" in info
                                            for info in result["lean_messages"]["infos"]), result)
                        for name in ("evaluation", "helper", "target"):
                            self.assertEqual(markers[name].read_text(), "run\n", result)
                        self.assertFalse(markers["unrelated"].exists(), result)

    def test_generated_declaration_names_round_trip_as_selectors(self):
        source = (
            'import Init\nmacro "emitClaim" : command => '
            '`(command| theorem generated : True := trivial)\nemitClaim\n'
        )
        for ignore_imports in (True, False):
            args = {"content": source, "ignore_imports": ignore_imports}
            _, [first] = self.exchange([], [
                {"id": "list", "tool": "extract_theorems", "args": args},
            ], imports="import Init")
            result = first["result"]
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            key, = result["documents"]
            requests = [
                {"id": [tool, name], "tool": tool, "args": dict(args, names=[name])}
                for tool in ("extract_theorems", "check")
                for name in ("generated", key)
            ]
            _, replies = self.exchange([], requests, imports="import Init")
            self.assertEqual([row["id"] for row in replies], [request["id"] for request in requests])
            for row in replies:
                tool, name = row["id"]
                with self.subTest(tool=tool, name=name, ignore_imports=ignore_imports):
                    result = row["result"]
                    self.assertNotIn("user_error", result, result)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    if tool == "extract_theorems":
                        self.assertEqual(list(result["documents"]), [key], result)
                    else:
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["failed_declarations"], [], result)

            repeated = source + (
                "emitClaim\ntheorem generated : True := trivial\n"
                "theorem generated._generated_1 : True := trivial\n"
            )
            args = dict(args, content=repeated)
            _, [listed, selected] = self.exchange([], [
                {"id": "all", "tool": "extract_theorems", "args": args},
                {"id": "second", "tool": "extract_theorems", "args": dict(args, indices=[1])},
            ], imports="import Init")
            key = "generated._generated_3"
            self.assertEqual(sorted(listed["result"]["documents"]), [
                "generated", "generated._generated_1", "generated._generated_2", key,
            ], listed)
            self.assertEqual(list(selected["result"]["documents"]), [key], selected)
            self.assertEqual(selected["result"]["documents"][key]["line_pos"], 4, selected)

    def test_disproof_keeps_generated_sibling_selection_separate(self):
        contract = ROOT / "tests/contracts/tool-results.json"
        case = next(row for row in json.loads(contract.read_text())["additional_cases"]
                    if row["name"] == "disproof selects one theorem emitted by a command macro")
        args = dict(case["args"], indices=list(reversed(case["args"]["indices"])))
        requests = [
            {"id": mode, "tool": "disprove", "args": dict(args, ignore_imports=ignore_imports)}
            for mode, ignore_imports in (("warm", True), ("strict", False))
        ]
        _, replies = self.exchange([], requests, imports="import Init")
        self.assertEqual([reply["id"] for reply in replies], ["warm", "strict"])
        for reply in replies:
            with self.subTest(mode=reply["id"]):
                result = reply["result"]
                self.assertIn("lean_messages", result, result)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                for field, expected in case["expected"].items():
                    self.assertEqual(result[field], expected, result)

    def test_disproof_verdict_quantifies_answers_behind_aliases_on_the_same_worker(self):
        formal = ("def answer : Nat := sorry\nabbrev via : Nat := answer\n"
                  "theorem claim : via < via := sorry")
        sources = (
            "def answer : Nat := 0\nabbrev via : Nat := 1\n"
            "theorem claim : ∀ n : Nat, ¬ n < n := Nat.lt_irrefl",
            "theorem claim : ∀ n : Nat, ¬ n < n := Nat.lt_irrefl",
        )
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": label, "tool": "verify_proof", "args": {"content": source, "formal_statement": formal,
                                                          "verify_negation": True, "timeout_seconds": 5}}
            for label, source in zip(("changed", "quantified"), sources)
        ])
        self.assertEqual([reply["id"] for reply in replies], ["changed", "quantified"])
        for reply, failed in zip(replies, (["via"], [])):
            with self.subTest(request_id=reply["id"]):
                result = reply["result"]
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertIs(result["okay"], False, result)
                self.assertIs(result["negation"]["okay"], not failed, result)
                self.assertEqual(result["negation"]["failed_declarations"], failed, result)

    def test_lifting_returns_only_closed_statements_from_a_where_block(self):
        source = ("set_option autoImplicit false\ndef answer : Nat := by\n"
                  "  have safe : True := sorry\n  have linked : val = val := sorry\n  exact val\n"
                  "where\n  val : Nat := 7\n")
        flags = ["--imports", "import Init"]
        _, [lifted] = self.exchange(flags, [
            {"id": "lift", "tool": "sorry2lemma", "args": {
                "content": source, "theorems_only": False, "reconstruct_callsite": True, "timeout_seconds": 10,
            }},
        ])
        self.assertEqual(lifted["id"], "lift")
        result = lifted["result"]
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["lemma_names"], ["answer.sorried"])
        self.assertEqual(len(result["tool_messages"]["warnings"]), 1, result)
        self.assertIn("local declaration 'answer.val'", result["tool_messages"]["warnings"][0])
        self.assertIn("have linked : val = val := sorry", result["content"])
        complete = (result["content"].replace("theorem answer.sorried : True := sorry", "theorem answer.sorried : True := trivial")
                    .replace("have linked : val = val := sorry", "have linked : val = val := rfl")
                    + "\nexample : answer = 7 := rfl\n")
        _, [checked] = self.exchange(flags, [{"id": "check", "tool": "check", "args": {"content": complete}}])
        self.assertEqual(checked["id"], "check")
        self.assertIs(checked["result"]["okay"], True, checked)
        self.assertEqual(checked["result"]["failed_declarations"], [])

    def test_lifting_resolves_types_and_locals_inside_nested_term_opens(self):
        source = ("import Init\nnamespace Source\nopaque quantity : Nat := 7\n"
                  "theorem reflexive : quantity = quantity := rfl\nend Source\n"
                  "namespace Other\ntheorem ready : True := trivial\nend Other\n"
                  "theorem answer : True := open Source in\n  open Other in by\n"
                  "    have linked : quantity = quantity := reflexive\n"
                  "    have other : True := ready\n    exact other\n")
        flags = ["--imports", "import Init"]
        requests = [
            {"id": "have", "tool": "have2lemma",
             "args": {"content": source, "reconstruct_callsite": True, "include_whole_context": False,
                      "include_have_body": True}},
            {"id": "sorry", "tool": "sorry2lemma",
             "args": {"content": source.replace(":= reflexive", ":= sorry").replace(":= ready", ":= sorry"),
                      "reconstruct_callsite": True, "include_whole_context": False}},
        ]
        process = self.start(flags, requests)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertNotIn("unknown metavariable", process.stderr)
        _, had, sorried = (json.loads(line) for line in process.stdout.splitlines())
        for reply, names in (
            (had, ["answer.linked", "answer.other"]),
            (sorried, ["answer.sorried", "answer.sorried_1"]),
        ):
            with self.subTest(request=reply["id"]):
                result = reply["result"]
                self.assertEqual(result["lemma_names"], names, result)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["tool_messages"]["warnings"], [], result)
                content = result["content"]
                if reply["id"] == "sorry":
                    content = content.replace(f"theorem {names[1]} : True := sorry",
                                              f"theorem {names[1]} : True := trivial")
                    content = content.replace(":= sorry", ":= rfl")
                content += f"\nexample : Source.quantity = Source.quantity := {names[0]}\n"
                content += f"example : True := {names[1]}\n"
                _, [checked] = self.exchange(flags, [{"id": "check", "tool": "check", "args": {"content": content}}])
                self.assertIs(checked["result"]["okay"], True, checked)
                self.assertEqual(checked["result"]["failed_declarations"], [], checked)

    def test_lifted_lemmas_follow_a_command_ending_in_a_multibyte_character(self):
        marker = "theorem marker : True ∧ True := ⟨True.intro, True.intro⟩"
        requests = []
        for gap in ("\n", "\n\n"):
            for tool, body in (("have2lemma", "by\n  have h : True := trivial\n  exact h"), ("sorry2lemma", "sorry")):
                requests.append({"id": len(requests), "tool": tool, "args": {
                    "content": f"import Init\n{marker}{gap}theorem answer : True := {body}\n",
                    "reconstruct_callsite": True,
                }})
        process = self.start(["--imports", "import Init"], requests)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertNotIn("PANIC", process.stderr)
        _, *replies = (json.loads(line) for line in process.stdout.splitlines())
        self.assertEqual([reply["id"] for reply in replies], [req["id"] for req in requests])
        for request, reply in zip(requests, replies):
            name = "answer.h" if request["tool"] == "have2lemma" else "answer.sorried"
            result = reply["result"]
            self.assertEqual(result["lemma_names"], [name], result)
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertIn(f"{marker}\n\ntheorem {name} : True", result["content"])

    def test_extracted_local_open_replays_in_a_fresh_worker(self):
        source = ("import Init\ndef Library.seed := 7\nopen Library in\n"
                  "theorem keep : True := trivial\n")
        flags = ["--imports", "import Init"]
        _, [extraction] = self.exchange(flags, [
            {"id": "extract", "tool": "extract_theorems", "args": {"content": source, "timeout_seconds": 10}},
        ])
        self.assertEqual(extraction["id"], "extract")
        self.assertEqual(extraction["result"]["lean_messages"]["errors"], [], extraction)
        document = extraction["result"]["documents"]["keep"]
        self.assertEqual(document["local_type_dependencies"], [])
        self.assertEqual(document["local_value_dependencies"], [])
        content = document["content"] + "\nexample : Library.seed = 7 := rfl\nexample : True := keep\n"
        _, [checked] = self.exchange(flags, [
            {"id": "check", "tool": "check", "args": {"content": content, "timeout_seconds": 10}},
        ])
        self.assertEqual(checked["id"], "check")
        self.assertEqual(checked["result"]["lean_messages"]["errors"], [], checked)
        self.assertIs(checked["result"]["okay"], True, checked)
        self.assertEqual(checked["result"]["failed_declarations"], [])

    def test_nested_inline_simplification_preserves_the_warm_worker(self):
        proof = "focus " * 36 + "exact True.intro"
        source = f"import Init\ntheorem inlineProof : True := by {{ skip /- note -/; {proof} }}\n"
        expected = source.replace("skip /- note -/;", "/- note -/")
        following = "import Init\ntheorem nextProof : True := trivial\n"
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": "simplify", "tool": "simplify_theorems", "args": {
                "content": source, "simplifications": ["remove_unused_tactics"], "timeout_seconds": 3,
            }},
            {"id": "next", "tool": "check", "args": {"content": following}},
        ])
        self.assertEqual([reply["id"] for reply in replies], ["simplify", "next"])
        simplified, checked = [reply["result"] for reply in replies]
        self.assertEqual(simplified.get("content"), expected, simplified)
        self.assertEqual(simplified["lean_messages"]["errors"], [], simplified)
        self.assertEqual(simplified["simplification_stats"]["remove_unused_tactics"], 1, simplified)
        self.assertIs(checked["okay"], True, checked)

    def test_disproof_replays_local_notation_without_leaking_to_the_next_request(self):
        claim = "theorem claim : 0 < 0 := sorry\n"
        local = ("namespace Scoped\nprivate theorem witness : ¬ (0 < 0) := Nat.lt_irrefl 0\n"
                 'local notation "proofHere" => witness\n' + claim + "end Scoped\n")
        script = "skip -- keep the local proof scope\nexact proofHere"
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": name, "tool": "disprove", "args": {
                "content": source, "names": [name], "terminal_tactics": [script],
                "timeout_seconds": 10,
            }}
            for name, source in (("Scoped.claim", local), ("claim", claim))
        ])
        self.assertEqual([reply["id"] for reply in replies], ["Scoped.claim", "claim"])
        for reply, verdict in zip(replies, ("negation_proved", "inconclusive")):
            with self.subTest(request_id=reply["id"]):
                result = reply["result"]
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["disproof_outcomes"], {reply["id"]: verdict}, result)

    def test_disproof_deadline_interrupts_tactics_on_the_warm_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            started = Path(folder) / "started"
            fallback = Path(folder) / "fallback"
            source = (
                "import Lean\nopen Lean Elab Tactic\n"
                "elab \"delayedDecide\" : tactic => do\n"
                f"  IO.FS.writeFile {json.dumps(str(started))} \"ready\"\n"
                "  for _ in [0:30] do\n"
                "    IO.sleep 50\n"
                "    Core.checkInterrupted\n"
                "  evalTactic (← `(tactic| decide))\n"
                "elab \"fallbackDecide\" : tactic => do\n"
                f"  IO.FS.writeFile {json.dumps(str(fallback))} \"called\"\n"
                "  evalTactic (← `(tactic| decide))\n"
                "theorem falseClaim : False := sorry\n"
            )
            proof = "import Lean\ntheorem answer : True := trivial\n"
            _, replies = self.exchange(["--imports", "import Lean"], [
                {"id": "deadline", "tool": "disprove", "args": {
                    "content": source, "timeout_seconds": 1, "terminal_tactics": [
                        "skip\ndelayedDecide", "fallbackDecide",
                    ],
                }},
                {"id": "next", "tool": "check", "args": {"content": proof}},
            ])
            self.assertTrue(started.is_file(), "deadline fired before the tactic began")
            self.assertFalse(fallback.exists(), "the worker ran another tactic after cancellation")
        self.assertEqual([reply["id"] for reply in replies], ["deadline", "next"])
        self.assertEqual(replies[0]["result"], {
            "error_type": "LeanTimeout", "error": "lean worker timeout after 1.0s",
        })
        self.assertIs(replies[1]["result"]["okay"], True, replies[1])
        self.assertEqual(replies[1]["result"]["content"], proof)

    def test_strict_import_deadline_during_request_transfer(self):
        proof = "import Init\ntheorem answer : True := trivial\n"
        large = proof + "/- " + "proof comment. " * 131072 + " -/\n"
        _, replies = self.exchange(["--imports", "import Init"], [
            {"id": "deadline", "tool": "check", "args": {
                "content": large, "timeout_seconds": 0.001, "ignore_imports": False}},
            {"id": "next", "tool": "check", "args": {"content": proof}},
        ])
        self.assertEqual([reply["id"] for reply in replies], ["deadline", "next"])
        self.assertEqual(replies[0]["result"], {
            "error_type": "LeanTimeout", "error": "lean worker timeout after 0.001s",
        })
        self.assertIs(replies[1]["result"]["okay"], True, replies[1])
        self.assertEqual(replies[1]["result"]["content"], proof)

    def test_terminating_a_warm_worker_stops_its_active_strict_import(self):
        lean = ROOT / "lean"
        env = dict(os.environ, ENGINE_IMPORTS="import Init",
                   LEAN_SYSROOT=subprocess.check_output(["lean", "--print-prefix"], cwd=lean, text=True).strip())
        source = ('import Init.System.IO\n#eval (do\n  IO.FS.writeFile "started" "ready"\n'
                  '  IO.sleep 30000 : IO Unit)\n')
        with tempfile.TemporaryDirectory() as folder:
            worker = subprocess.Popen([WORKER], cwd=folder, env=env,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      start_new_session=True, text=True)
            try:
                req = {"id": "wait", "tool": "check", "args": {"content": source, "ignore_imports": False}}
                worker.stdin.write(json.dumps(req) + "\n")
                worker.stdin.flush()
                started = Path(folder) / "started"
                deadline = time.monotonic() + 20
                while not started.exists() and worker.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started.exists(), "strict worker never entered the slow command")
                worker.kill()
                # The child inherits stderr. EOF here proves it exited before the slow command finished.
                worker.communicate(timeout=5)
            finally:
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                worker.communicate(timeout=5)

    def test_worker_reports_missing_lean_runtime_before_readiness(self):
        with tempfile.TemporaryDirectory() as empty_path:
            env = dict(os.environ, PATH=empty_path)
            env.pop("LEAN_SYSROOT", None)
            result = subprocess.run([WORKER, "--imports", "import Init"], input="", env=env,
                                    cwd=ROOT / "lean", capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("process 'lean' exited with code", result.stderr)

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
