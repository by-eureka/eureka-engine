"""Pool scheduling, worker replacement and the public status counters."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
import subprocess
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from gateway.config import load
from gateway.pool import EnvPool, Pool, PoolClosed, QueueTimeout, Worker, WorkerStartError


class PoolTest(unittest.TestCase):
    def setUp(self):
        self.settings = load({"WORKER_BACKEND": "subprocess", "ENVIRONMENTS_FILE": "gateway/environments_test.json",
                              "MAX_WORKERS_PER_ENV": "1", "MAX_ATTEMPTS": "2", "RECYCLE_WORKERS": "never",
                              "ADMIN_TOKEN_FILE": os.devnull, "SUPABASE_SERVICE_KEY_FILE": os.devnull})
        self.env = replace(self.settings.environments[0], warm=0)
        self.settings.environments = [self.env]
        self.manager = Pool(self.settings)
        self.pool = self.manager.pools[self.env.name]

    def test_first_waiter_gets_the_next_available_worker(self):
        worker = Mock(spec=Worker)
        self.pool.idle.append(worker)
        first_lease = self.pool.acquire(time.monotonic() + 3)
        waiting = [threading.Event(), threading.Event()]
        order = []
        wait = self.pool.cond.wait
        local = threading.local()

        def observed_wait(timeout):
            waiting[local.index].set()
            return wait(timeout)

        def request(index):
            local.index = index
            lease = self.pool.acquire(time.monotonic() + 5)
            try:
                order.append(index)
                return lease
            finally:
                self.pool.release(lease, reusable=True)

        with patch.object(self.pool.cond, "wait", side_effect=observed_wait), ThreadPoolExecutor(2) as callers:
            first = callers.submit(request, 0)
            self.assertTrue(waiting[0].wait(3))
            second = callers.submit(request, 1)
            self.assertTrue(waiting[1].wait(3))
            self.assertEqual(self.manager.capacity(), (1, 1))
            self.assertEqual(self.manager.queue_status()["current_size"], 2)
            self.pool.release(first_lease, reusable=True)
            self.assertIs(first.result(timeout=5), worker)
            self.assertIs(second.result(timeout=5), worker)
        self.assertEqual(order, [0, 1])
        self.assertEqual(self.pool.snapshot(), {"queued": 0, "starting": 0, "warm": 1, "busy": 0})

    def test_timeout_and_shutdown_remove_waiters(self):
        worker = Mock(spec=Worker)
        self.pool.busy.add(worker)
        with self.assertRaises(QueueTimeout):
            self.pool.acquire(time.monotonic())
        self.assertEqual(self.pool.snapshot()["queued"], 0)
        self.manager.close()
        worker.kill.assert_called_once()
        with self.assertRaises(PoolClosed):
            self.pool.acquire(time.monotonic() + 10)
        self.assertEqual(self.pool.snapshot()["queued"], 0)

    def test_fill_respects_capacity_and_success_resets_consecutive_failures(self):
        self.pool.warm = 2
        self.pool.start_failures = 3
        worker = Mock(spec=Worker, name="worker")
        worker.name = "test-worker"
        worker.ready = {"import_ms": 9}
        with patch("gateway.pool.Worker", return_value=worker), patch("gateway.pool.threading.Thread") as thread:
            self.pool.fill()
            self.pool.fill()
            thread.assert_called_once()
            self.assertEqual(self.pool.snapshot()["starting"], 1)
        self.pool._start_one(worker)
        self.assertEqual(self.pool.snapshot(), {"queued": 0, "starting": 0, "warm": 1, "busy": 0})
        self.assertEqual(self.pool.start_failures, 0)
        self.pool.close()
        worker.kill.assert_called_once()

    def test_startup_failure_delays_retries_even_after_a_long_outage(self):
        worker = Mock(spec=Worker)
        worker.name = "test-worker"
        worker.start.side_effect = WorkerStartError("worker unavailable")
        for previous, expected_delay in [(0, 5), (1, 10), (3, 40), (4, 60), (1100, 60)]:
            with self.subTest(previous=previous), patch("gateway.pool.threading.Timer") as timer:
                self.pool.start_failures = previous
                self.pool.starting.add(worker)
                with self.assertLogs("pool", "ERROR"):
                    self.pool._start_one(worker)
                self.assertEqual(self.pool.snapshot()["starting"], 0)
                timer.assert_called_once_with(expected_delay, self.pool.fill)
                timer.return_value.start.assert_called_once()

    def test_worker_finishing_startup_after_close_is_never_leased(self):
        for failed in [True, False]:
            with self.subTest(failed=failed), patch("gateway.pool.threading.Timer") as timer:
                pool = EnvPool(self.env, self.settings)
                worker = Mock(spec=Worker)
                worker.name, worker.ready = "test-worker", {}
                pool.starting.add(worker)

                def close_during_start(_timeout):
                    pool.close()
                    if failed:
                        raise WorkerStartError("stopped")

                worker.start.side_effect = close_during_start
                pool._start_one(worker)
                timer.assert_not_called()
                self.assertTrue(worker.kill.called)
                self.assertEqual(pool.snapshot(), {"queued": 0, "starting": 0, "warm": 0, "busy": 0})

    def test_retirement_applies_after_requests_and_on_shutdown(self):
        self.settings.recycle = "always"
        worker = Mock(spec=Worker)
        worker.name = "test-worker"
        killed = threading.Event()
        worker.kill.side_effect = killed.set
        self.pool.busy.add(worker)
        self.pool.release(worker, reusable=True)
        self.assertTrue(killed.wait(3))
        self.assertEqual(self.pool.snapshot(), {"queued": 0, "starting": 0, "warm": 0, "busy": 0})
        self.settings.recycle = "never"
        self.pool.close()
        killed.clear()
        self.pool.release(worker, reusable=True)
        self.assertTrue(killed.wait(3))
        self.assertEqual(self.pool.snapshot()["warm"], 0)

    def test_retry_moves_to_new_worker_with_new_id_and_counts_wait_time(self):
        first = Mock(spec=Worker)
        first.name = "first"
        first.request.return_value = b'{"id":"a-different-job","result":{"okay":true}}'
        second = Mock(spec=Worker)
        second.request.side_effect = lambda rid, *_: json.dumps({"id": rid, "result": {"okay": False}}).encode()
        with (patch.object(self.pool, "acquire", side_effect=[first, second]),
              patch.object(self.pool, "release") as release,
              patch("gateway.pool.time.monotonic", side_effect=[10, 11, 15, 17, 18, 21, 22, 23])):
            outcome = self.manager.run(self.env, "check", {"content": "example : True := trivial"}, 3)
        self.assertEqual(outcome.result, {"okay": False})
        self.assertEqual((outcome.queue_ms, outcome.exec_ms), (4000, 3000))
        self.assertEqual(release.call_args_list, [call(first, reusable=False), call(second, reusable=True)])
        self.assertNotEqual(first.request.call_args.args[0], second.request.call_args.args[0])
        self.assertEqual(second.request.call_args.args[-1], 3 + self.settings.timeout_grace)
        self.assertEqual(self.manager.queue_status(), {"current_size": 0, "total_active": 0,
                                                       "avg_wait_time_ms": 2000, "total_queued": 2})

    def test_process_failure_retries_and_timeout_or_memory_limit_stops_early(self):
        for mode, calls, error in [("crash", 2, "All executors failed"), ("io", 2, "All executors failed"),
                                   ("closed-stdout", 2, "All executors failed"),
                                   ("timeout", 1, "LeanTimeout"), ("oom", 1, "LeanResourceExceeded")]:
            with self.subTest(mode=mode):
                workers = [Mock(spec=Worker) for _ in range(calls)]
                for worker in workers:
                    worker.name = "test-worker"
                    worker.request.return_value = None
                    worker.wait_exit.return_value = None if mode == "closed-stdout" else 17
                    worker.oom_killed.return_value = mode == "oom"
                    if mode == "timeout":
                        worker.request.side_effect = TimeoutError
                    elif mode == "io":
                        worker.request.side_effect = OSError("request pipe unavailable")
                with patch.object(self.pool, "acquire", side_effect=workers), patch.object(self.pool, "release") as release:
                    outcome = self.manager.run(self.env, "check", {}, 3)
                self.assertIn(error, outcome.result.get("error_type", outcome.result["error"]))
                self.assertEqual(release.call_args_list, [call(w, reusable=False) for w in workers])
                if mode == "closed-stdout":
                    for worker in workers:
                        self.assertLessEqual(worker.wait_exit.call_args.args[0], 1.0)
                        worker.oom_killed.assert_not_called()

    def test_invalid_worker_responses_exhaust_the_attempts(self):
        replies = {
            "incomplete JSON": lambda rid: b"incomplete",
            "non-object": lambda rid: b"null",
            "non-object result": lambda rid: json.dumps({"id": rid, "result": []}).encode(),
        }
        for label, reply in replies.items():
            with self.subTest(label=label):
                worker = Mock(spec=Worker)
                worker.name = "test-worker"
                worker.request.side_effect = lambda rid, *_: reply(rid)
                with patch.object(self.pool, "acquire", return_value=worker), patch.object(self.pool, "release") as release:
                    outcome = self.manager.run(self.env, "check", {}, 3)
                self.assertIn("All executors failed after 2", outcome.result["error"])
                self.assertEqual(release.call_args_list, [call(worker, reusable=False)] * 2)

    def test_queue_errors_do_not_run_or_charge_a_worker(self):
        for failure, text in [(QueueTimeout(), "No executor became available"), (PoolClosed(), "shutting down")]:
            with self.subTest(failure=failure), patch.object(self.pool, "acquire", side_effect=failure):
                outcome = self.manager.run(self.env, "check", {}, 3)
                self.assertIn(text, outcome.result["error"])
                self.assertEqual(outcome.exec_ms, 0)
        self.assertEqual(self.manager.queue_status()["total_queued"], 0)

    def test_missing_and_present_images_are_cached_and_expire(self):
        self.assertIsNone(self.manager.image_id(self.env))
        self.settings.backend = "docker"
        results = [subprocess.CompletedProcess([], 1, ""), subprocess.CompletedProcess([], 0, "sha256:sample\n")]
        with patch("gateway.pool.subprocess.run", side_effect=results) as inspect:
            with patch("gateway.pool.time.monotonic", return_value=100):
                self.assertFalse(self.manager.enabled(self.env))
                self.assertEqual(self.manager.available(), [])
                with patch.object(self.pool, "fill") as fill:
                    self.manager.start()
                    fill.assert_not_called()
            with patch("gateway.pool.time.monotonic", return_value=100 + self.manager.IMAGE_TTL):
                with patch.object(self.pool, "fill") as fill:
                    self.manager.start()
                    fill.assert_called_once()
                self.assertEqual(self.manager.image_id(self.env), "sha256:sample")
                self.assertTrue(self.manager.environment_status()[self.env.name]["image_present"])
            self.assertEqual(inspect.call_count, 2)
