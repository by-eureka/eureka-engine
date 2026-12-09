"""Serialize the checkout's gateway lifecycle without running Docker."""
import fcntl
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]


class GatewayLauncher(unittest.TestCase):
    def fixture(self, groups):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        scripts = root / "scripts"
        tools = root / "bin"
        scripts.mkdir()
        tools.mkdir()
        for name in ("start.sh", "stop.sh"):
            shutil.copy2(ROOT / "scripts" / name, scripts)
        commands = {
            "id": '''#!/bin/sh
echo "$PPID" >> "$TEST_LAUNCH/checks"
while [ ! -e "$TEST_LAUNCH/release" ]; do sleep 0.01; done
echo "$TEST_GROUPS"
''',
            "sg": '#!/bin/sh\n[ "$1" = docker ] && [ "$2" = -c ] && exec sh -c "$3"\n',
            "nohup": '#!/bin/sh\necho "$$" >> "$TEST_LAUNCH/started"\nexec sleep 30\n',
            "docker": '#!/bin/sh\n[ "$1" = ps ]\n',
        }
        for name, script in commands.items():
            path = tools / name
            path.write_text(script)
            path.chmod(0o700)
        env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "WORKER_BACKEND": "docker",
               "TEST_GROUPS": groups, "TEST_LAUNCH": str(root)}
        return root, env

    def launch(self, root, env, name):
        proc = subprocess.Popen([root / "scripts" / name], cwd=root, env=env,
                                start_new_session=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)

        def cleanup():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate(timeout=5)

        self.addCleanup(cleanup)
        return proc

    @staticmethod
    def wait_for_lines(path, count, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if path.exists() and len(path.read_text().splitlines()) >= count:
                return True
            time.sleep(0.01)
        return False

    def test_concurrent_launches_share_one_gateway(self):
        for groups in ("user docker", "user"):
            with self.subTest(groups=groups):
                root, env = self.fixture(groups)
                checks = root / "checks"
                first = self.launch(root, env, "start.sh")
                self.assertTrue(self.wait_for_lines(checks, 1, 5), "first launcher did not reach the Docker group check")
                second = self.launch(root, env, "start.sh")
                self.wait_for_lines(checks, 2, 0.6)
                (root / "release").touch()
                output = []
                for proc in (first, second):
                    stdout, _ = proc.communicate(timeout=5)
                    self.assertEqual(proc.returncode, 0, stdout)
                    output.append(stdout)
                joined = "".join(output)
                self.assertEqual(joined.count("started gateway (pid "), 1, joined)
                self.assertEqual(joined.count("gateway already running (pid "), 1, joined)
                self.assertTrue(self.wait_for_lines(root / "started", 1, 5))
                self.assertEqual((root / "started").read_text(), (root / "logs/gateway.pid").read_text())
                with (root / "logs/gateway.lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_stop_waits_for_the_checkout_launch_lock(self):
        root, env = self.fixture("user docker")
        (root / "logs").mkdir()
        (root / "release").touch()
        with (root / "logs/gateway.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            stop = self.launch(root, env, "stop.sh")
            with self.assertRaises(subprocess.TimeoutExpired):
                stop.communicate(timeout=0.6)
            self.assertFalse((root / "checks").exists(), "stop checked Docker before the startup lock was released")
        stdout, _ = stop.communicate(timeout=5)
        self.assertEqual(stop.returncode, 0, stdout)
        self.assertTrue((root / "checks").is_file())
