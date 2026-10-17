#!/usr/bin/env python3
"""Talk to an engine worker directly, for development and tests.

    python3 tests/worker_client.py [--worker CMD] [--env-path DIR] REQUEST.json ...
    python3 tests/worker_client.py --tool check --content 'theorem foo : 1 = 1 := rfl'

Each REQUEST.json holds {"tool": ..., "args": {...}} (or a list of them). The worker
is started once; LEAN_PATH comes from `lake env` in --env-path (default dev/project,
which points at the prebuilt Mathlib on this machine). Prints each response as
indented JSON. Standard library only.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def lake_env(project: Path, var: str) -> str:
    """A variable from `lake env` in the project (LEAN_PATH, LEAN_SYSROOT)."""
    out = subprocess.run(["lake", "env", "printenv", var], cwd=project, capture_output=True, text=True,
                         env={**os.environ, "PATH": f"{Path.home()}/.elan/bin:{os.environ['PATH']}"})
    if out.returncode:
        sys.exit(out.stderr)
    return out.stdout.strip()


class Worker:
    def __init__(self, cmd, env):
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
                                     bufsize=1)
        line = self.proc.stdout.readline()
        if not line:
            sys.exit("worker exited before becoming ready")
        self.ready = json.loads(line)

    def request(self, tool, args, id="1"):
        self.proc.stdin.write(json.dumps({"id": id, "tool": tool, "args": args}) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f"worker died (exit {self.proc.poll()})")
        return json.loads(line)["result"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=30)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", default=str(ROOT / "lean/.lake/build/bin/engine-worker"))
    ap.add_argument("--env-path", default=str(ROOT / "dev/project"))
    ap.add_argument("--imports", default="import Mathlib")
    ap.add_argument("--tool")
    ap.add_argument("--content")
    ap.add_argument("--arg", action="append", default=[], help="extra JSON field, key=json")
    ap.add_argument("--jsonl", action="store_true", help="one compact JSON response per line")
    ap.add_argument("requests", nargs="*")
    a = ap.parse_args()
    project = Path(a.env_path)
    env = {**os.environ, "LEAN_PATH": lake_env(project, "LEAN_PATH"),
           "LEAN_SYSROOT": lake_env(project, "LEAN_SYSROOT"), "ENGINE_IMPORTS": a.imports}
    t0 = time.time()
    w = Worker([a.worker], env)
    print(f"ready in {time.time() - t0:.1f}s: {json.dumps(w.ready)}", file=sys.stderr)
    reqs = []
    for path in a.requests:
        data = json.loads(Path(path).read_text())
        reqs.extend(data if isinstance(data, list) else [data])
    if a.tool:
        args = {"content": a.content, "environment": "dev"}
        for kv in a.arg:
            k, v = kv.split("=", 1)
            args[k] = json.loads(v)
        reqs.append({"tool": a.tool, "args": args})
    for i, r in enumerate(reqs):
        t0 = time.time()
        res = w.request(r["tool"], r["args"], str(i))
        print(f"--- {r['tool']} ({time.time() - t0:.2f}s)", file=sys.stderr, flush=True)
        print(json.dumps(res, ensure_ascii=False) if a.jsonl else json.dumps(res, indent=1, ensure_ascii=False), flush=True)
    w.close()


if __name__ == "__main__":
    main()
