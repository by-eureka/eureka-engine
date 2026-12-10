"""Worker pools: one per environment, each keeping warm Lean workers and dispatching requests.

A worker is a process speaking a line protocol on stdin/stdout. It prints one ready line
    {"event": "ready", "environment": ..., "imports": [...], "import_ms": N}
when its imports are loaded, then answers each request line
    {"id": ..., "tool": ..., "args": {...}}
with one response line {"id": ..., "result": {...}}, where result is the response body or a
fatal envelope (user_error / internal_error / error + error_type). Its stderr is relayed to the
gateway log. Two backends run workers: `docker` starts the environment's image in a locked-down
container, `subprocess` runs WORKER_COMMAND (the fake worker, or the real worker binary).

Each EnvPool keeps `warm` idle workers plus enough starting ones to cover queued requests, up to
MAX_WORKERS_PER_ENV. Requests take an idle worker in FIFO order. After a request the worker is
recycled: killed and replaced in the background (RECYCLE_WORKERS=always), or returned to the idle
list (never). A worker that crashes, times out or answers with an invalid line is never reused.
"""

import json
import logging
import os
import queue
import selectors
import shlex
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .config import Environment, Settings

log = logging.getLogger("pool")
MAX_LINE = 64 * 1024 * 1024  # responses can be tens of MB; larger ones are treated as invalid
EOF_EXIT_GRACE = 1.0  # let a worker's exit status arrive without waiting on a closed stream
WORKER_LABEL = "eureka-engine.worker=1"
WORKER_CHECKOUT_LABEL = f"eureka-engine.checkout={Path(__file__).resolve().parents[1]}"


class WorkerStartError(Exception):
    """The worker exited, printed something other than a ready line, or took too long."""


class QueueTimeout(Exception):
    """No worker became available before the request's queue deadline."""


class PoolClosed(Exception):
    """The gateway is shutting down."""


@dataclass
class Outcome:
    result: dict
    queue_ms: int
    exec_ms: int


class Worker:
    """One worker process. Methods other than kill() are called from one thread at a time."""

    def __init__(self, env: Environment, settings: Settings):
        self.env = env
        self.settings = settings
        self.name = f"eureka-{env.name}-{uuid.uuid4().hex[:8]}"
        self.proc: subprocess.Popen | None = None
        self.lines: queue.Queue[bytes | None] = queue.Queue()  # stdout lines; None once stdout closes
        self.ready: dict = {}
        self._stdin_lock = threading.Lock()
        self.killed = False

    def command(self) -> list[str]:
        s = self.settings
        if s.backend == "subprocess":
            return [part.replace("{env}", self.env.name) for part in shlex.split(s.worker_command)]
        return ["docker", "run", "--rm", "-i", "--init", "--network", "none", "--read-only",
                "--tmpfs", f"/tmp:size={s.worker_tmpfs_size}",
                "--memory", s.worker_memory, "--memory-swap", s.worker_memory,
                "--cpus", s.worker_cpus, "--pids-limit", s.worker_pids_limit,
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--user", s.worker_user, "--name", self.name, "--label", WORKER_LABEL,
                *s.worker_docker_args, "--label", WORKER_CHECKOUT_LABEL, self.env.image]

    def start(self, timeout: float) -> None:
        """Run the process and wait for its ready line."""
        deadline = time.monotonic() + timeout
        with self._stdin_lock:
            if self.killed:
                raise WorkerStartError("stopped before starting")
            self.proc = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE,
                                         env={**os.environ, "EUREKA_ENVIRONMENT": self.env.name})
        threading.Thread(target=self._read_stdout, name=f"{self.name}-stdout", daemon=True).start()
        threading.Thread(target=self._read_stderr, name=f"{self.name}-stderr", daemon=True).start()
        try:
            line = self.lines.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            self.kill()
            raise WorkerStartError(f"no ready line within {timeout:.0f}s")
        if line is None:
            code = self.wait_exit(max(0, min(EOF_EXIT_GRACE, deadline - time.monotonic())))
            self.kill()
            if code is None:
                raise WorkerStartError("closed stdout before becoming ready")
            raise WorkerStartError(f"exited with code {code} before becoming ready")
        try:
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("event") != "ready":
                raise ValueError("not a ready event")
        except ValueError as error:
            self.kill()
            raise WorkerStartError(f"bad ready line ({error}): {line[:200]!r}")
        if event.get("environment") not in (None, self.env.name):
            log.warning("%s: worker reports environment %r", self.name, event.get("environment"))
        self.ready = event

    def request(self, request_id: str, tool: str, args: dict, timeout: float) -> bytes | None:
        """Send one request and return the raw response line; None if the worker died first.

        Raises TimeoutError when the transfer and response exceed `timeout` seconds."""
        deadline = time.monotonic() + timeout
        line = json.dumps({"id": request_id, "tool": tool, "args": args}, ensure_ascii=False)
        pending = memoryview((line + "\n").encode())
        with self._stdin_lock:
            if self.killed:
                return None
            # Keep ownership of this fd if kill() closes the original stream.
            stdin = os.dup(self.proc.stdin.fileno())
        try:
            os.set_blocking(stdin, False)
            with selectors.DefaultSelector() as writer:
                writer.register(stdin, selectors.EVENT_WRITE)
                while pending:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not writer.select(remaining):
                        raise TimeoutError
                    try:
                        sent = os.write(stdin, pending)
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        return None
                    pending = pending[sent:]
        finally:
            os.close(stdin)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            return self.lines.get(timeout=remaining)
        except queue.Empty:
            raise TimeoutError

    def kill(self) -> None:
        """Stop the worker for good. Safe to call more than once and from any thread."""
        with self._stdin_lock:
            if self.killed:
                return
            self.killed = True
            if self.proc is None:
                return
        if self.settings.backend == "docker" and self.proc.poll() is None:
            # `docker run` is only the client; the container must be killed by name.
            subprocess.run(["docker", "kill", self.name], capture_output=True, timeout=60)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if self.proc.poll() is None:
            self.proc.kill()
        if self.wait_exit() is None:
            log.error("%s: process did not exit", self.name)
        self.proc.stdin.close()

    def wait_exit(self, timeout: float = 60) -> int | None:
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def oom_killed(self) -> bool:
        """Whether the worker died of its memory limit; call once the process has exited."""
        if self.settings.backend == "docker":
            # The container is usually gone already (--rm), so inspect is best-effort.
            probe = subprocess.run(["docker", "inspect", "--format", "{{.State.OOMKilled}}", self.name],
                                   capture_output=True, text=True, timeout=30)
            if probe.returncode == 0:
                return probe.stdout.strip() == "true"
        return self.proc.returncode in (137, -9)

    def _read_stdout(self) -> None:
        with self.proc.stdout as stdout:
            while True:
                line = stdout.readline(MAX_LINE)
                if not line.endswith(b"\n"):
                    break
                self.lines.put(line.rstrip(b"\r\n"))
        self.lines.put(None)

    def _read_stderr(self) -> None:
        with self.proc.stderr as stderr:
            for line in stderr:
                log.info("[%s] %s", self.name, line.decode(errors="replace").rstrip())


class EnvPool:
    """The workers of one environment. All state changes happen under `cond`."""

    def __init__(self, env: Environment, settings: Settings):
        self.env = env
        self.settings = settings
        self.warm = settings.warm_for(env)
        self.cond = threading.Condition()
        self.idle: list[Worker] = []
        self.busy: set[Worker] = set()
        self.starting: set[Worker] = set()  # workers waiting for their ready line
        self.waiters: deque[object] = deque()  # tickets of requests waiting for a worker, FIFO
        self.start_failures = 0  # consecutive, for backoff
        self.closed = False

    # -- starting workers -------------------------------------------------------------------

    def fill(self) -> None:
        """Start workers until idle + starting covers the warm count and every queued request."""
        with self.cond:
            self._fill_locked()

    def _fill_locked(self) -> None:
        if self.closed:
            return
        wanted = max(self.warm, len(self.waiters)) - len(self.idle) - len(self.starting)
        room = self.settings.max_workers - len(self.idle) - len(self.busy) - len(self.starting)
        for _ in range(min(wanted, room)):
            worker = Worker(self.env, self.settings)
            self.starting.add(worker)
            threading.Thread(target=self._start_one, args=(worker,), name=worker.name, daemon=True).start()

    def _start_one(self, worker: Worker) -> None:
        log.info("%s: starting", worker.name)
        began = time.monotonic()
        try:
            worker.start(self.settings.worker_start_timeout)
        except (WorkerStartError, OSError) as error:
            with self.cond:
                self.starting.discard(worker)
                self.start_failures += 1
                if self.closed:
                    return
                delays = (5, 10, 20, 40, 60)
                delay = delays[min(self.start_failures, len(delays)) - 1]
            log.error("%s: failed to start: %s; retrying in %.0fs", worker.name, error, delay)
            timer = threading.Timer(delay, self.fill)
            timer.daemon = True
            timer.start()
            return
        log.info("%s: ready in %.1fs (imports loaded in %s ms)", worker.name, time.monotonic() - began,
                 worker.ready.get("import_ms"))
        with self.cond:
            self.starting.discard(worker)
            self.start_failures = 0
            if not self.closed:
                self.idle.append(worker)
                self.cond.notify_all()
                return
        worker.kill()  # the pool closed while this one was starting

    # -- dispatch -----------------------------------------------------------------------------

    def acquire(self, deadline: float) -> Worker:
        """Wait for an idle worker, first come first served, until `deadline` (monotonic)."""
        ticket = object()
        with self.cond:
            self.waiters.append(ticket)
            self._fill_locked()
            try:
                while True:
                    if self.closed:
                        raise PoolClosed
                    if self.idle and self.waiters[0] is ticket:
                        worker = self.idle.pop(0)
                        self.busy.add(worker)
                        return worker
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise QueueTimeout
                    self.cond.wait(remaining)
            finally:
                self.waiters.remove(ticket)
                self.cond.notify_all()  # the next ticket may now be at the head

    def release(self, worker: Worker, reusable: bool) -> None:
        """Give a worker back: to the idle list if it may be reused, else kill it and refill."""
        with self.cond:
            self.busy.discard(worker)
            if reusable and self.settings.recycle == "never" and not self.closed:
                self.idle.append(worker)
                self.cond.notify_all()
                return
            self._fill_locked()
        threading.Thread(target=worker.kill, name=f"kill-{worker.name}", daemon=True).start()

    def snapshot(self) -> dict:
        with self.cond:
            return {"warm": len(self.idle), "busy": len(self.busy), "starting": len(self.starting),
                    "queued": len(self.waiters)}

    def close(self) -> None:
        with self.cond:
            self.closed = True
            workers = self.idle + list(self.busy) + list(self.starting)
            self.idle.clear()
            self.cond.notify_all()
        threads = [threading.Thread(target=w.kill) for w in workers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()


class Pool:
    """All environments' pools, image checks, and the request loop with retries."""

    IMAGE_TTL = 60.0

    def __init__(self, settings: Settings):
        self.settings = settings
        self.pools = {env.name: EnvPool(env, settings) for env in settings.environments}
        self.lock = threading.Lock()
        self.images: dict[str, tuple[float, str | None]] = {}  # image -> (checked at, id or None)
        self.total_queued = 0
        self.total_wait_ms = 0

    def start(self) -> None:
        for env in self.settings.environments:
            if self.enabled(env):
                self.pools[env.name].fill()

    def close(self) -> None:
        threads = [threading.Thread(target=pool.close) for pool in self.pools.values()]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    # -- images ---------------------------------------------------------------------------------

    def image_id(self, env: Environment) -> str | None:
        """The local Docker image id for the environment, cached for IMAGE_TTL; None if absent."""
        if self.settings.backend != "docker":
            return None
        with self.lock:
            cached = self.images.get(env.image)
            if cached and time.monotonic() - cached[0] < self.IMAGE_TTL:
                return cached[1]
        probe = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", env.image],
                               capture_output=True, text=True, timeout=60)
        image_id = probe.stdout.strip() if probe.returncode == 0 else None
        with self.lock:
            self.images[env.image] = (time.monotonic(), image_id)
        return image_id

    def enabled(self, env: Environment) -> bool:
        """Subprocess workers serve any environment; Docker ones need the image locally."""
        return self.settings.backend == "subprocess" or self.image_id(env) is not None

    def available(self) -> list[Environment]:
        return [env for env in self.settings.environments if self.enabled(env)]

    # -- requests -------------------------------------------------------------------------------

    def run(self, env: Environment, tool: str, args: dict, timeout: float) -> Outcome:
        """Run one request, moving to a fresh worker when one crashes or misbehaves."""
        pool = self.pools[env.name]
        queue_ms = exec_ms = 0
        attempts = 0
        while attempts < self.settings.max_attempts:
            attempts += 1
            queued_at = time.monotonic()
            try:
                worker = pool.acquire(queued_at + self.settings.queue_timeout)
            except QueueTimeout:
                return Outcome({"error": f"No executor became available for {env.name} "
                                         f"within {self.settings.queue_timeout:.0f}s"}, queue_ms, exec_ms)
            except PoolClosed:
                return Outcome({"error": "Gateway is shutting down"}, queue_ms, exec_ms)
            waited = int((time.monotonic() - queued_at) * 1000)
            queue_ms += waited
            with self.lock:
                self.total_queued += 1
                self.total_wait_ms += waited
            request_id = str(uuid.uuid4())
            started = time.monotonic()
            request_timeout = timeout + self.settings.timeout_grace
            try:
                line = worker.request(request_id, tool, args, request_timeout)
            except TimeoutError:
                exec_ms += int((time.monotonic() - started) * 1000)
                log.warning("%s: request did not finish within %.0fs, killing", worker.name,
                            request_timeout)
                pool.release(worker, reusable=False)
                return Outcome({"error": f"lean worker timeout after {timeout:g}s",
                                "error_type": "LeanTimeout"}, queue_ms, exec_ms)
            except OSError as error:
                exec_ms += int((time.monotonic() - started) * 1000)
                log.warning("%s: worker I/O failed (attempt %d): %s", worker.name, attempts, error)
                pool.release(worker, reusable=False)
                continue
            if line is None:
                remaining = started + request_timeout - time.monotonic()
                code = worker.wait_exit(max(0, min(EOF_EXIT_GRACE, remaining)))
                oom = code is not None and worker.oom_killed()
                exec_ms += int((time.monotonic() - started) * 1000)
                pool.release(worker, reusable=False)
                if oom:
                    log.warning("%s: killed by the memory limit", worker.name)
                    return Outcome({"error": "signal: killed (memory limit exceeded)",
                                    "error_type": "LeanResourceExceeded"}, queue_ms, exec_ms)
                if code is None:
                    log.warning("%s: closed stdout mid-request (attempt %d)", worker.name, attempts)
                else:
                    log.warning("%s: exited with code %s mid-request (attempt %d)", worker.name, code, attempts)
                continue
            exec_ms += int((time.monotonic() - started) * 1000)
            result = _parse_response(line, request_id)
            if result is None:
                log.warning("%s: invalid response line (attempt %d): %r", worker.name, attempts, line[:200])
                pool.release(worker, reusable=False)
                continue
            pool.release(worker, reusable=True)
            return Outcome(result, queue_ms, exec_ms)
        return Outcome({"error": f"All executors failed after {attempts} attempt(s)"}, queue_ms, exec_ms)

    # -- status -----------------------------------------------------------------------------------

    def environment_status(self) -> dict:
        return {name: {**pool.snapshot(), "image_present": self.enabled(pool.env)}
                for name, pool in self.pools.items()}

    def queue_status(self) -> dict:
        snapshots = [pool.snapshot() for pool in self.pools.values()]
        with self.lock:
            total_queued, total_wait = self.total_queued, self.total_wait_ms
        return {
            "current_size": sum(s["queued"] for s in snapshots),
            "total_active": sum(s["busy"] for s in snapshots),
            "avg_wait_time_ms": round(total_wait / total_queued, 2) if total_queued else 0.0,
            "total_queued": total_queued,
        }

    def capacity(self) -> tuple[int, int]:
        """(capacity, in flight) over the enabled environments."""
        enabled = [self.pools[env.name] for env in self.available()]
        return (self.settings.max_workers * len(enabled), sum(p.snapshot()["busy"] for p in enabled))


def _parse_response(line: bytes, request_id: str) -> dict | None:
    """The result of a response line for `request_id`, or None if the line is not one."""
    try:
        message = json.loads(line)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("id") != request_id:
        return None
    result = message.get("result")
    return result if isinstance(result, dict) else None
