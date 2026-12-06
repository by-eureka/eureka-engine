"""Read back the version catalog the gateway serves from resident image metadata."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gateway.config import ROOT


SCRIPT = ROOT / "scripts/record-versions.py"


class ImageMetadata(unittest.TestCase):
    def test_record_valid_images_and_keep_prior_metadata_when_an_image_cannot_be_read(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        catalog = root / "environments.json"
        names = ("core", "math", "missing", "unreadable", "broken", "bad-exclusions", "library", "unselected")
        entries = [{"name": name, "image": f"worker:{name}", "lean_version": "previous"} for name in names]
        entries[0]["subdir"] = "nested"
        catalog.write_text(json.dumps({"environments": entries}))
        mathlib_rev = "a" * 40
        def manifest(packages, toolchain, excluded=""):
            return json.dumps({"packages": packages}) + "\n@@\n" + toolchain + "\n@@\n" + excluded
        outputs = {
            "worker:core": manifest([], "leanprover/lean4:v4.35.0"),
            "worker:math": manifest([{"name": "mathlib", "rev": mathlib_rev, "inputRev": "v4.34.0"}],
                                    "leanprover/lean4:v4.34.0", '["Clash"]'),
            "worker:broken": "not json@@toolchain@@",
            "worker:bad-exclusions": manifest([], "4.28.0", "unfinished"),
            "worker:library": manifest([{"name": "mathlib", "rev": mathlib_rev}, {"name": "local"}], "4.33.0"),
        }
        def docker(command, **kwargs):
            if command[1] == "image":
                self.assertEqual(command[:3], ["docker", "image", "inspect"])
                self.assertNotEqual(command[3], "worker:unselected")
                return subprocess.CompletedProcess(command, int(command[3] == "worker:missing"))
            self.assertEqual(command[:7], ["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh"])
            image = command[7]
            self.assertEqual(command[-1], "/project/nested" if image == "worker:core" else "/project")
            return subprocess.CompletedProcess(command, int(image == "worker:unreadable"), outputs.get(image, ""))
        recorder = runpy.run_path(str(SCRIPT))["main"]
        out, errors = StringIO(), StringIO()
        with patch.dict(recorder.__globals__, CATALOG=catalog), patch.object(subprocess, "run", side_effect=docker), \
                patch.object(sys, "argv", [str(SCRIPT), *names[:-1]]), redirect_stdout(out), redirect_stderr(errors):
            recorder()
        records = {e["name"]: e for e in json.loads(catalog.read_text())["environments"]}
        self.assertEqual((records["core"]["lean_version"], records["core"]["mathlib"], records["core"]["dependencies"]),
                         ("4.35.0", None, []))
        self.assertEqual(records["math"]["mathlib"], {"rev": mathlib_rev, "input_rev": "v4.34.0"})
        self.assertEqual(records["math"]["excluded_modules"], ["Clash"])
        self.assertEqual(records["library"]["dependencies"], [
            {"name": "mathlib", "rev": mathlib_rev[:12], "input_rev": ""}, {"name": "local", "rev": "", "input_rev": ""}])
        self.assertIsNone(records["library"]["excluded_modules"])
        for original in entries:
            if original["name"] in ("missing", "unreadable", "broken", "bad-exclusions", "unselected"):
                self.assertEqual(records[original["name"]], original)
        for name in ("unreadable", "broken", "bad-exclusions"):
            self.assertIn(name, errors.getvalue())
        self.assertIn("3 environment(s) recorded", out.getvalue())

    def test_cli_without_resident_images_preserves_the_catalog_bytes(self):
        catalog = ROOT / "environments.json"
        before = catalog.read_bytes()
        with patch.object(sys, "argv", [str(SCRIPT)]), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1)), \
                patch.object(Path, "write_text") as write, redirect_stdout(StringIO()) as output:
            runpy.run_path(str(SCRIPT), run_name="__main__")
        self.assertIn("0 environment(s) recorded", output.getvalue())
        write.assert_not_called()
        self.assertEqual(catalog.read_bytes(), before)
