"""Worker wire protocol and process cleanup, with in-memory pipes and no Docker daemon."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

from gateway.config import load
from gateway.pool import Worker, WorkerStartError


class WorkerProcess(unittest.TestCase):
    def setUp(self):
        self.settings = load({"WORKER_BACKEND": "subprocess", "ENVIRONMENTS_FILE": "gateway/environments_test.json",
                              "ADMIN_TOKEN_FILE": os.devnull, "SUPABASE_SERVICE_KEY_FILE": os.devnull})
        self.env = self.settings.environments[0]
        self.worker = Worker(self.env, self.settings)

    def pipes(self, output, diagnostics=b""):
        process = Mock(spec=subprocess.Popen)
        process.stdin = io.BytesIO()
        process.stdout = io.BytesIO(output)
        process.stderr = io.BytesIO(diagnostics)
        process.wait.return_value = 0
        return process

    @contextmanager
    def request_pipe(self, process):
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb", buffering=0) as reader, os.fdopen(write_fd, "wb", buffering=0) as writer:
            process.stdin = writer
            yield reader

    def test_ready_then_request_with_unicode_and_eof(self):
        event = {"event": "ready", "environment": self.env.name, "import_ms": 8}
        response = b'{"id":"one","result":{"okay":true}}'
        process = self.pipes(json.dumps(event).encode() + b"\r\n" + response + b"\n")
        self.settings.worker_command = 'test-worker --env {env} --label "two words"'
        with patch("gateway.pool.subprocess.Popen", return_value=process) as launch:
            self.worker.start(3)
        self.assertEqual(self.worker.ready, event)
        self.assertEqual(launch.call_args.args[0], ["test-worker", "--env", self.env.name, "--label", "two words"])
        self.assertEqual(launch.call_args.kwargs["env"]["EUREKA_ENVIRONMENT"], self.env.name)
        args = {"content": "theorem α : True := trivial"}
        with self.request_pipe(process) as reader:
            self.assertEqual(self.worker.request("one", "check", args, 3), response)
            self.assertIsNone(self.worker.request("after-eof", "check", {}, 3))
            process.stdin.close()
            sent = reader.read()
        self.assertTrue(sent.endswith(b"\n"))
        first, second = map(json.loads, sent.splitlines())
        self.assertEqual(first, {"id": "one", "tool": "check", "args": args})
        self.assertEqual(second, {"id": "after-eof", "tool": "check", "args": {}})

    def test_unexpected_ready_environment_is_logged_and_remains_visible(self):
        process = self.pipes(b'{"event":"ready","environment":"a-different-version"}\n')
        with patch("gateway.pool.subprocess.Popen", return_value=process), self.assertLogs("pool", "WARNING") as logs:
            self.worker.start(3)
        self.assertIn("a-different-version", logs.output[0])
        self.assertEqual(self.worker.ready["environment"], "a-different-version")

    def test_stdout_requires_a_newline_within_the_line_limit(self):
        first = b'{"id":"first","result":{}}'
        second = b'{"id":"second","result":{}}'
        for remainder, limit in ((second, 1024), (second + b" \n", len(second))):
            with self.subTest(limit=limit):
                worker = Worker(self.env, self.settings)
                worker.proc = self.pipes(first + b"\n" + remainder)
                with patch("gateway.pool.MAX_LINE", limit):
                    worker._read_stdout()
                self.assertEqual(worker.lines.get_nowait(), first)
                self.assertIsNone(worker.lines.get_nowait())
                self.assertTrue(worker.lines.empty())

    def test_startup_failures_have_a_diagnostic_and_release_the_process(self):
        for line in (b"not JSON\n", b'{"event":"loading"}\n', b"[]\n"):
            with self.subTest(line=line):
                worker = Worker(self.env, self.settings)
                process = self.pipes(line)
                with patch("gateway.pool.subprocess.Popen", return_value=process):
                    with self.assertRaisesRegex(WorkerStartError, "bad ready line"):
                        worker.start(3)
                self.assertTrue(process.stdin.closed)
        process = self.pipes(b"")
        process.wait.return_value = 9
        with patch("gateway.pool.subprocess.Popen", return_value=process):
            with self.assertRaisesRegex(WorkerStartError, "code 9"):
                self.worker.start(3)
        self.assertTrue(process.stdin.closed)

    def test_ready_timeout_retires_the_worker(self):
        process = self.pipes(b"")
        with (patch("gateway.pool.subprocess.Popen", return_value=process),
              patch.object(self.worker.lines, "get", side_effect=queue.Empty)):
            with self.assertRaisesRegex(WorkerStartError, "no ready line"):
                self.worker.start(2)
        self.assertTrue(process.stdin.closed)

    def test_startup_eof_does_not_extend_the_ready_deadline(self):
        process = self.pipes(b"")
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("worker", 0.2), 0]
        with (patch("gateway.pool.subprocess.Popen", return_value=process),
              self.assertRaisesRegex(WorkerStartError, "closed stdout before becoming ready")):
            self.worker.start(0.2)
        self.assertLessEqual(process.wait.call_args_list[0].kwargs["timeout"], 0.2)
        process.kill.assert_called_once()
        self.assertTrue(process.stdin.closed)

    def test_stopping_before_start_prevents_process_creation(self):
        self.worker.kill()
        with patch("gateway.pool.subprocess.Popen") as launch:
            with self.assertRaisesRegex(WorkerStartError, "stopped before starting"):
                self.worker.start(2)
        launch.assert_not_called()

    def test_stopping_during_spawn_reaps_the_process(self):
        process = self.pipes(b'{"event":"ready"}\n')
        process.poll.return_value = None
        starting = threading.Event()
        may_publish = threading.Event()
        stopping = threading.Event()

        def spawn(*_args, **_kwargs):
            starting.set()
            if not may_publish.wait(5):
                raise RuntimeError("test did not finish the spawn")
            return process

        def stop():
            stopping.set()
            self.worker.kill()

        with patch("gateway.pool.subprocess.Popen", side_effect=spawn), ThreadPoolExecutor(2) as threads:
            startup = threads.submit(self.worker.start, 3)
            try:
                self.assertTrue(starting.wait(3))
                shutdown = threads.submit(stop)
                self.assertTrue(stopping.wait(3))
                with self.assertRaises(TimeoutError):
                    shutdown.result(timeout=0.1)
            finally:
                may_publish.set()
            shutdown.result(timeout=3)
            startup.result(timeout=3)
        process.kill.assert_called_once()
        self.assertTrue(process.stdin.closed)

    def test_no_reply_and_closed_input_have_different_outcomes(self):
        process = self.pipes(b"")
        self.worker.proc = process
        with self.request_pipe(process) as reader:
            with patch.object(self.worker.lines, "get", side_effect=queue.Empty), self.assertRaises(TimeoutError):
                self.worker.request("one", "check", {}, 3)
            reader.close()
            self.assertIsNone(self.worker.request("two", "check", {}, 3))
            self.worker.kill()
            self.assertIsNone(self.worker.request("after-kill", "check", {}, 3))

    def test_send_and_response_share_one_deadline(self):
        process = self.pipes(b"")
        self.worker.proc = process
        self.worker.lines.put(b"ready reply")
        with self.request_pipe(process):
            with self.assertRaises(TimeoutError):
                self.worker.request("expired", "check", {}, 0)
            with patch("gateway.pool.time") as clock, self.assertRaises(TimeoutError):
                clock.monotonic.side_effect = [10, 10, 13]
                self.worker.request("used-budget", "check", {}, 3)
        self.assertEqual(self.worker.lines.get_nowait(), b"ready reply")

    def test_pipe_that_stops_reading_expires_during_request_transfer(self):
        process = self.pipes(b"")
        self.worker.proc = process
        with self.request_pipe(process), self.assertRaises(TimeoutError):
            self.worker.request("stalled", "check", {"content": " " * (4 * 1024 * 1024)}, 0.25)

    def test_write_retries_and_preserves_partial_progress(self):
        process = self.pipes(b"")
        self.worker.proc = process
        self.worker.lines.put(b"response")
        write = os.write
        attempts = 0

        def interrupted_write(fd, pending):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise BlockingIOError
            return write(fd, pending[:7] if attempts == 2 else pending)

        with self.request_pipe(process) as reader, patch("gateway.pool.os.write", side_effect=interrupted_write):
            self.assertEqual(self.worker.request("resume", "check", {}, 3), b"response")
            process.stdin.close()
            self.assertEqual(json.loads(reader.read()), {"id": "resume", "tool": "check", "args": {}})
        self.assertEqual(attempts, 3)

    def test_docker_invocation_uses_configured_name_image_and_resource_bounds(self):
        self.settings.backend = "docker"
        self.settings.worker_docker_args = ["--label", "fixture=pool"]
        cmd = self.worker.command()
        self.assertEqual(cmd[:2], ["docker", "run"])
        root = Path(__file__).resolve().parents[2]
        labels = [value for flag, value in zip(cmd, cmd[1:]) if flag == "--label"]
        self.assertEqual(labels, ["eureka-engine.worker=1", "fixture=pool", f"eureka-engine.checkout={root}"])
        self.assertEqual(cmd[-1], self.env.image)
        for flag, value in [("--name", self.worker.name), ("--memory", self.settings.worker_memory),
                            ("--cpus", self.settings.worker_cpus), ("--user", self.settings.worker_user)]:
            self.assertEqual(cmd[cmd.index(flag) + 1], value)

    def test_stop_reaps_a_stuck_docker_client_only_once(self):
        self.settings.backend = "docker"
        process = self.pipes(b"")
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("docker", 10), 137]
        self.worker.proc = process
        with patch("gateway.pool.subprocess.run") as stop:
            self.worker.kill()
            self.worker.kill()
        stop.assert_called_once_with(["docker", "kill", self.worker.name], capture_output=True, timeout=60)
        process.kill.assert_called_once()
        self.assertTrue(process.stdin.closed)

    def test_normal_container_stop_and_exit_timeout(self):
        self.settings.backend = "docker"
        process = self.pipes(b"")
        process.poll.side_effect = [None, 0]
        self.worker.proc = process
        with patch("gateway.pool.subprocess.run"):
            self.worker.kill()
        process.kill.assert_not_called()
        worker = Worker(self.env, self.settings)
        process = self.pipes(b"")
        process.poll.return_value = 0
        process.wait.side_effect = subprocess.TimeoutExpired("worker", 60)
        worker.proc = process
        with self.assertLogs("pool", "ERROR"):
            worker.kill()
        self.assertTrue(process.stdin.closed)

    def test_memory_exit_uses_inspect_or_the_process_exit_code(self):
        process = self.pipes(b"")
        self.worker.proc = process
        self.settings.backend = "docker"
        for code, stdout, exit_code, expected in [
            (0, "true\n", 0, True), (0, "false\n", 137, False),
            (1, "", 137, True), (1, "", -9, True), (1, "", 1, False),
        ]:
            with self.subTest(inspect=code, exit=exit_code):
                process.returncode = exit_code
                with patch("gateway.pool.subprocess.run", return_value=subprocess.CompletedProcess([], code, stdout)):
                    self.assertEqual(self.worker.oom_killed(), expected)
        self.settings.backend = "subprocess"
        process.returncode = -9
        self.assertTrue(self.worker.oom_killed())

    def test_stderr_is_drained_and_closed(self):
        self.worker.proc = self.pipes(b"", b"import finished\n")
        with self.assertLogs("pool", "INFO") as captured:
            self.worker._read_stderr()
        self.assertIn("import finished", captured.output[0])
        self.assertTrue(self.worker.proc.stderr.closed)
