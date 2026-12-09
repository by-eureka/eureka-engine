"""Check orphan cleanup's Docker commands without touching a host's workers."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class StopCheckout(unittest.TestCase):
    def test_cleanup_leaves_other_checkouts_and_unowned_workers_running(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        dev = root / "dev's worktree"
        stable = root / "stable worktree"
        scripts = dev / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(ROOT / "scripts/stop.sh", scripts)
        alias = root / "dev alias"
        alias.symlink_to(dev, target_is_directory=True)
        tools = root / "bin"
        tools.mkdir()
        for name, text in {
            "id": '#!/bin/sh\nprintf "%s\\n" "$TEST_GROUPS"\n',
            "sg": '#!/bin/sh\n[ "$1" = docker ] && [ "$2" = -c ] && exec sh -c "$3"\n',
            "docker": '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

path = Path(os.environ["TEST_DOCKER_STATE"])
workers = json.loads(path.read_text())
operation, *args = sys.argv[1:]
if operation == "ps":
    option, flag, scope = args
    assert (option, flag) == ("-q", "--filter")
    for worker, labels in workers.items():
        if scope.removeprefix("label=") in labels:
            print(worker)
elif operation == "kill":
    for worker in args:
        del workers[worker]
    path.write_text(json.dumps(workers))
else:
    raise SystemExit(f"unexpected Docker operation: {operation}")
''',
        }.items():
            command = tools / name
            command.write_text(text)
            command.chmod(0o700)

        state = root / "workers.json"
        workers = {
            "dev1": ["eureka-engine.worker", f"eureka-engine.checkout={dev}"],
            "dev2": ["eureka-engine.worker", f"eureka-engine.checkout={dev}"],
            "stable": ["eureka-engine.worker", f"eureka-engine.checkout={stable}"],
            "old": ["eureka-engine.worker"],
        }
        expected = {name: workers[name] for name in ("stable", "old")}
        for groups in ("user docker", "user"):
            with self.subTest(groups=groups):
                state.write_text(json.dumps(workers))
                env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}",
                       "TEST_GROUPS": groups, "TEST_DOCKER_STATE": str(state)}
                run = subprocess.run([alias / "scripts/stop.sh"], cwd=root, env=env,
                                     capture_output=True, text=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertEqual(json.loads(state.read_text()), expected)
                self.assertIn("killed 2 worker container(s)", run.stdout)
                again = subprocess.run([alias / "scripts/stop.sh"], cwd=root, env=env,
                                       capture_output=True, text=True, timeout=10)
                self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
                self.assertEqual(json.loads(state.read_text()), expected)
                self.assertEqual(again.stdout, "")
