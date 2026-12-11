"""Exercise compiled worker recovery and reuse through the HTTP pool."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.request import Request, urlopen

from tests.integration.core_gateway import ENVIRONMENT, ROOT, core_gateway


# Record worker starts and inject a failure when the case requests one.
WORKER_PROBE = """
import json, os, subprocess, sys, time
from pathlib import Path
state, mode, binary, *args = sys.argv[1:]
with (Path(state) / "starts").open("a") as f:
    print(os.getpid(), file=f)
if mode == "observe":
    os.execv(binary, [binary, *args])
if mode == "discover-runtime":
    os.environ.pop("LEAN_SYSROOT", None)
    os.environ["PATH"] = state + os.pathsep + os.environ["PATH"]
    os.execv(binary, [binary, *args])
try:
    (Path(state) / "first").touch(exist_ok=False)
except FileExistsError:
    os.execv(binary, [binary, *args])
if mode == "invalid-import-header":
    os.environ["ENGINE_IMPORTS"] = "import Init\\n#check Nat"
    os.execv(binary, [binary, *args])
elif mode == "before-ready":
    print("[]", flush=True)
elif mode == "before-reading":
    print(json.dumps({"event": "ready", "environment": args[-1]}), flush=True)
    time.sleep(2)
    req = json.loads(sys.stdin.readline())
    print(json.dumps({"id": req["id"], "result": {"okay": True}}), flush=True)
elif mode in ("close-before-ready", "close-before-reply"):
    if mode == "close-before-reply":
        print(json.dumps({"event": "ready", "environment": args[-1]}), flush=True)
        sys.stdin.readline()
    os.close(1)
    time.sleep(20)
else:
    print(json.dumps({"event": "ready", "environment": args[-1]}), flush=True)
    line = sys.stdin.readline()
    (Path(state) / "interrupted-request").write_text(line)
    if mode == "unterminated-reply":
        request = json.loads(line)
        print(json.dumps({"id": request["id"], "result": {"internal_error": "incomplete reply"}}),
              end="", flush=True)
    elif mode == "unterminated-request":
        reply = subprocess.run([binary, *args], input=line.removesuffix("\\n"),
                               capture_output=True, text=True, check=True, timeout=15)
        ready, _, replies = reply.stdout.partition("\\n")
        assert json.loads(ready)["event"] == "ready", ready
        sys.stdout.write(replies)
"""


class WorkerRecovery(unittest.TestCase):

    def test_closed_stdout_retries_before_the_old_process_exits(self):
        source = "import Lean\n#check Lean.Environment\ntheorem recovered : True := trivial\n"
        payload = {"content": source, "environment": ENVIRONMENT, "ignore_imports": False, "timeout_seconds": 3}
        for mode in ("close-before-ready", "close-before-reply"):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                command = (sys.executable, "-c", WORKER_PROBE, directory, mode)
                with core_gateway(worker_prefix=command, worker_start_timeout=1, reuse_worker=True) as url:
                    request = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=12) as response:
                        result = json.load(response)
                    self.assertIs(result.get("okay"), True, result)
                    self.assertEqual(result["content"], source)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertFalse(result["info"]["cached_response"])
                    first, replacement = (Path(directory) / "starts").read_text().splitlines()
                    self.assertNotEqual(first, replacement)

    def test_request_transfer_deadline_replaces_a_worker_that_stops_reading(self):
        with TemporaryDirectory() as directory:
            starts = Path(directory) / "starts"
            command = (sys.executable, "-c", WORKER_PROBE, directory, "before-reading")
            with core_gateway(worker_prefix=command, timeout_grace=0) as url:
                def check(content, seconds):
                    payload = {"content": content, "environment": ENVIRONMENT, "timeout_seconds": seconds}
                    request = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=10) as response:
                        return json.load(response)

                large = "import Init\n/- " + " " * (2 * 1024 * 1024) + " -/\n"
                expired = check(large, 0.25)
                self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
                self.assertEqual(expired["error"], "lean worker timeout after 0.25s")
                self.assertEqual(len(starts.read_text().splitlines()), 1)

                source = "import Init\ntheorem recovered : True := trivial\n"
                following = check(source, 5)
                self.assertIs(following.get("okay"), True, following)
                self.assertEqual(following["content"], source)
                first, replacement = starts.read_text().splitlines()
                self.assertNotEqual(first, replacement)

    def test_expired_budgets_keep_the_same_worker_ready_for_a_followup(self):
        with TemporaryDirectory() as directory:
            command = (sys.executable, "-c", WORKER_PROBE, directory, "observe")
            with core_gateway(worker_prefix=command, reuse_worker=True) as url:
                def check(ignore_imports, timeout):
                    payload = {"content": "import Init\ntheorem readyAgain : True := trivial\n",
                               "environment": ENVIRONMENT, "ignore_imports": ignore_imports,
                               "timeout_seconds": timeout}
                    req = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                  headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=15) as response:
                        return json.load(response)

                for ignore_imports in (True, False):
                    with self.subTest(ignore_imports=ignore_imports):
                        expired = check(ignore_imports, 0.0001)
                        self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
                        following = check(ignore_imports, 5)
                        self.assertIs(following.get("okay"), True, following)
                        self.assertEqual(following["failed_declarations"], [])
                        self.assertFalse(following["info"]["cached_response"])
                self.assertEqual(len((Path(directory) / "starts").read_text().splitlines()), 1)

    def test_a_late_final_command_times_out_without_recycling_the_warm_worker(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            started = root / "started"
            command = (sys.executable, "-c", WORKER_PROBE, directory, "observe")
            header = "import Init.System.IO\n"
            source = (header + "theorem beforeWait : True := trivial\n#eval (do\n"
                      f"  IO.FS.writeFile {json.dumps(str(started))} \"started\"\n"
                      "  IO.sleep 1400 : IO Unit)\n")
            with core_gateway(worker_prefix=command, imports=header.strip(), reuse_worker=True) as url:
                def check(content, timeout):
                    payload = {"content": content, "environment": ENVIRONMENT, "timeout_seconds": timeout}
                    request = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=15) as response:
                        return json.load(response)

                expired = check(source, 1)
                self.assertTrue(started.is_file(), "deadline elapsed before the final command started")
                self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
                self.assertEqual(expired["error"], "lean worker timeout after 1.0s")
                self.assertNotIn("okay", expired)

                next_source = header + "theorem afterWait : True := trivial\n"
                following = check(next_source, 5)
                self.assertIs(following.get("okay"), True, following)
                self.assertEqual(following["content"], next_source)
                self.assertEqual(len((root / "starts").read_text().splitlines()), 1)

    def test_gateway_replaces_a_real_lean_worker_that_outlives_the_deadline_grace(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            started = root / "started"
            starts = root / "starts"
            command = (sys.executable, "-c", WORKER_PROBE, directory, "observe")
            header = "import Init.System.IO\n"
            blocked = (header + "#eval (do\n"
                       f"  IO.FS.writeFile {json.dumps(str(started))} \"started\"\n"
                       "  IO.sleep 30000 : IO Unit)\n")
            with core_gateway(worker_prefix=command, imports=header.strip(), reuse_worker=True,
                              timeout_grace=2) as url:
                def check(content, timeout):
                    payload = {"content": content, "environment": ENVIRONMENT, "timeout_seconds": timeout}
                    request = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=15) as response:
                        return json.load(response)

                first = header + "theorem beforeBlock : True := trivial\n"
                warmed = check(first, 5)
                self.assertIs(warmed.get("okay"), True, warmed)
                original_pid, = starts.read_text().splitlines()

                expired = check(blocked, 1)
                self.assertTrue(started.is_file(), expired)
                self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
                self.assertEqual(expired.get("error"), "lean worker timeout after 1s", expired)
                self.assertNotIn("okay", expired)
                self.assertFalse(expired["info"]["cached_response"])
                self.assertEqual(starts.read_text().splitlines(), [original_pid])

                next_source = header + "theorem afterBlock : True := trivial\n"
                following = check(next_source, 5)
                self.assertIs(following.get("okay"), True, following)
                self.assertEqual(following["content"], next_source)
                self.assertFalse(following["info"]["cached_response"])
                old_pid, replacement_pid = starts.read_text().splitlines()
                self.assertEqual(old_pid, original_pid)
                self.assertNotEqual(replacement_pid, original_pid)

    def test_strict_import_reuses_the_runtime_discovered_at_warm_startup(self):
        sysroot = subprocess.check_output(["lean", "--print-prefix"], cwd=ROOT / "lean", text=True).strip()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            discoveries = root / "discoveries"
            launcher = root / "lean"
            launcher.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                                f"calls = Path({str(discoveries)!r})\n"
                                "already_started = calls.exists()\n"
                                "with calls.open('a') as log:\n    print('discover', file=log)\n"
                                "if already_started:\n    raise SystemExit(31)\n"
                                f"print({sysroot!r})\n")
            launcher.chmod(0o700)
            command = (sys.executable, "-c", WORKER_PROBE, directory, "discover-runtime")
            source = "import Lean\n#check Lean.Environment\ntheorem ready : True := trivial\n"
            with core_gateway(worker_prefix=command, reuse_worker=True) as url:
                for strict in (False, True):
                    payload = {"content": source, "environment": ENVIRONMENT, "ignore_imports": not strict}
                    request = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=15) as response:
                        result = json.load(response)
                    self.assertIs(result.get("okay"), strict, result)
                    if strict:
                        self.assertEqual(result["content"], source)
                        self.assertEqual(result["lean_messages"]["errors"], [])
                self.assertEqual(discoveries.read_text().splitlines(), ["discover"])
                self.assertEqual(len((root / "starts").read_text().splitlines()), 1)
    @unittest.skipUnless(Path("/proc/self/task").is_dir(), "requires Linux process thread counts")
    def test_http_pool_reuses_one_worker_without_accumulating_deadline_threads(self):
        with TemporaryDirectory() as directory:
            starts = Path(directory) / "starts"
            command = (sys.executable, "-c", WORKER_PROBE, directory, "observe")
            with core_gateway(worker_prefix=command, reuse_worker=True) as url:
                def check(number, *, expires=False):
                    source = f"import Init\ntheorem poolProof{number} : True := trivial\n"
                    timeout = 0.0001 if expires else 120
                    payload = {"content": source, "environment": ENVIRONMENT, "timeout_seconds": timeout}
                    request = Request(url + "/api/v1/check", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=15) as response:
                        result = json.load(response)
                    self.assertIs(result["info"]["cached_response"], False)
                    if expires:
                        self.assertEqual(result["error_type"], "LeanTimeout", result)
                    else:
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["content"], source)

                check(0)
                pid, = starts.read_text().splitlines()
                threads = Path(f"/proc/{pid}/task")
                initial = len(list(threads.iterdir()))
                for number in range(1, 33):
                    check(number)
                current = len(list(threads.iterdir()))
                self.assertLessEqual(current, initial + 2, f"threads grew from {initial} to {current}")
                check(33, expires=True)
                check(34)
                self.assertEqual(starts.read_text().splitlines(), [pid])

    def test_original_request_completes_on_a_fresh_lean_worker(self):
        cases = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        proof = next(row for row in cases if row["tool"] == "verify_proof" and row["okay"])
        payload = {**proof["args"], "environment": ENVIRONMENT}
        for mode in ("before-ready", "invalid-import-header", "mid-request",
                     "unterminated-reply", "unterminated-request"):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                command = (sys.executable, "-c", WORKER_PROBE, directory, mode)
                with core_gateway(worker_prefix=command) as url:
                    request = Request(url + "/api/v1/verify_proof", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=60) as response:
                        self.assertEqual(response.status, 200)
                        result = json.load(response)
                    self.assertIs(result.get("okay"), True, result)
                    self.assertEqual(result["failed_declarations"], [])
                    self.assertEqual(result["info"]["environment"], ENVIRONMENT)
                starts = (Path(directory) / "starts").read_text().splitlines()
                self.assertEqual(len(starts), 2, starts)
                self.assertNotEqual(*starts)
                if mode in ("mid-request", "unterminated-reply", "unterminated-request"):
                    interrupted = json.loads((Path(directory) / "interrupted-request").read_text())
                    self.assertEqual(interrupted["tool"], "verify_proof")
                    self.assertEqual(interrupted["args"]["formal_statement"], payload["formal_statement"])
