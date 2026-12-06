"""Run a consumer command against a temporary real Engine HTTP gateway and compiled Lean worker.

Build lean/ with Lake first. The command receives EUREKA_ENGINE_URL and EUREKA_ENGINE_ENVIRONMENT.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENT = "core-contract"


@contextmanager
def core_gateway(*, supabase_url=None, publishable_key=None, service_key_file=None, worker_prefix=(),
                 imports="import Init", lean_path=None):
    worker = ROOT / "lean/.lake/build/bin/engine-worker"
    if not worker.is_file():
        raise RuntimeError("Build the Engine worker first: (cd lean && lake build)")
    with tempfile.TemporaryDirectory() as directory:
        state = Path(directory)
        catalog = state / "environments.json"
        toolchain = os.environ.get("ELAN_TOOLCHAIN") or (ROOT / "lean/lean-toolchain").read_text().strip()
        catalog.write_text(json.dumps({"environments": [{
            "name": ENVIRONMENT, "lean_toolchain": toolchain,
            "imports": imports, "description": "Core proof contract", "warm": 0,
        }]}))
        sysroot = subprocess.check_output(["lean", "--print-prefix"], cwd=ROOT / "lean", text=True).strip()
        env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR") if key in os.environ}
        env.update(HOST="127.0.0.1", PORT="0", DATA_DIR=str(state / "data"),
                   ENVIRONMENTS_FILE=str(catalog), WORKER_BACKEND="subprocess",
                   WORKER_COMMAND=shlex.join([*worker_prefix, str(worker), "--name", "{env}"]),
                   LEAN_SYSROOT=sysroot, ENGINE_IMPORTS=imports, MAX_WORKERS_PER_ENV="1",
                   COMPARATOR_ROOT=str(state / "unused-comparator"),
                   SUPABASE_SERVICE_KEY_FILE=str(state / "unused-service-key"),
                   ADMIN_TOKEN_FILE=str(state / "unused-admin-token"))
        if lean_path is not None:
            env["LEAN_PATH"] = str(lean_path)
        if supabase_url is not None:
            from urllib.parse import urlsplit
            if urlsplit(supabase_url).hostname != "127.0.0.1" or not publishable_key or not service_key_file:
                raise ValueError("Use a local Supabase test stack and its fixture keys.")
            env.update(REQUIRE_TACC="1", SUPABASE_URL=supabase_url, SUPABASE_ANON_KEY=publishable_key,
                       SUPABASE_SERVICE_KEY_FILE=str(service_key_file))
        log = state / "gateway.log"
        with log.open("w") as stream:
            proc = subprocess.Popen([sys.executable, "-m", "gateway.server"], cwd=ROOT,
                                    env=env, stdout=stream, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while proc.poll() is None and time.monotonic() < deadline:
                match = re.search(r"listening on (http://127\.0\.0\.1:\d+)", log.read_text())
                if match:
                    yield match[1]
                    return
                time.sleep(0.05)
            raise RuntimeError("Gateway did not start:\n" + log.read_text())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    with core_gateway() as url:
        result = subprocess.run(sys.argv[1:], env={**os.environ, "EUREKA_ENGINE_URL": url,
                                                   "EUREKA_ENGINE_ENVIRONMENT": ENVIRONMENT})
    sys.exit(result.returncode)
