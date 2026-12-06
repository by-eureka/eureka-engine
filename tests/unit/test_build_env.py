"""Exercise the local image builder without touching Docker or the operator's tags."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class BuildEnvironment(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        scripts = self.root / "docker"
        scripts.mkdir()
        for filename in ("build-env.sh", "compat-variant.py"):
            shutil.copy2(ROOT / "docker" / filename, scripts)
        catalog = json.loads((ROOT / "environments.json").read_text())
        self.canary = catalog["environments"][0]["name"]
        (self.root / "environments.json").write_text(json.dumps({"environments": catalog["environments"][:2]}))
        (self.root / "scripts").mkdir()
        shutil.copy2(ROOT / "scripts/validate-catalog.sh", self.root / "scripts")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        docker = self.bin / "docker"
        docker.write_text("""#!/bin/sh
echo "$1" >> calls
case "$1" in
    build)
        echo 'plain build output'
        if [ "$BUILD_STATUS" != 0 ]; then echo '#1 ERROR build failed' >&2; fi
        exit "$BUILD_STATUS" ;;
    image) echo 'built existing tag'; exit 0 ;;
    *) exit 2 ;;
esac
""")
        docker.chmod(0o755)

    def build(self, target, status):
        return subprocess.run([self.root / "docker/build-env.sh", target], capture_output=True, text=True,
                              env=dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", BUILD_STATUS=str(status)))

    def test_failed_build_with_an_existing_tag_stops_the_catalog(self):
        run = self.build("--all", 23)
        self.assertEqual(run.returncode, 23, run.stdout + run.stderr)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["build"])
        self.assertIn("#1 ERROR build failed", run.stdout)
        self.assertEqual((self.root / f"logs/build-{self.canary}.log").read_text(),
                         "plain build output\n#1 ERROR build failed\n")

    def test_successful_build_with_no_progress_matches_inspects_its_tag(self):
        run = self.build(self.canary, 0)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["build", "image"])
        self.assertIn("built existing tag", run.stdout)
        self.assertNotIn("plain build output", run.stdout)
        self.assertEqual((self.root / f"logs/build-{self.canary}.log").read_text(), "plain build output\n")

    def test_unwritable_log_fails_a_successful_build(self):
        (self.root / f"logs/build-{self.canary}.log").mkdir(parents=True)
        run = self.build(self.canary, 0)
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["build"])

    def test_catalog_does_not_smoke_an_image_that_appears_after_a_failed_build(self):
        # The first lookup misses. A later lookup would find a tag from another build.
        docker = self.bin / "docker"
        docker.write_text("""#!/bin/sh
echo "$1" >> calls
case "$1" in
    image) if [ -f seen ]; then exit 0; else touch seen; exit 1; fi ;;
    info) echo / ;;
    build) exit 23 ;;
    *) exit 2 ;;
esac
""")
        for cmd, stub in [("pgrep", "exit 1"), ("df", "echo 100"), ("curl", f'echo \'"{self.canary}"\'')]:
            path = self.bin / cmd
            path.write_text("#!/bin/sh\n" + stub + "\n")
            path.chmod(0o755)
        run = subprocess.run([self.root / "scripts/validate-catalog.sh", self.canary],
                             env=dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}"),
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        verdict = (self.root / "logs/catalog-validation.tsv").read_text().splitlines()[-1].split("\t")
        self.assertEqual((verdict[0], *verdict[2:]), (self.canary, "failed", "skipped", "no"))
        calls = (self.root / "calls").read_text().splitlines()
        self.assertEqual(calls.count("build"), 1)
        self.assertEqual(calls.count("image"), 1)
