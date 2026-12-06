"""Check the files readers take offline and the catalog a self-hosted gateway loads."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from docs import export
from docs.examples import prepare_self_host as installer
from gateway.config import load_environments
from tests.test_docs import Links


class OfflineExport(unittest.TestCase):
    def test_nested_guide_links_manifests_and_sources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            (docs / "setup").mkdir(parents=True)
            (root / "gateway").mkdir()
            tools = b'{"tools":[]}\n'
            (root / "gateway/tools.json").write_bytes(tools)
            (docs / "index.md").write_text("# Index\n")
            markdown = """# Install Ω
[Manifest](/v1/docs/pages.json)
[Source](/v1/docs/raw/index.md)
[Tools](/v1/tools)
[Home](/v1/docs#home)
[Parameters](https://by-eureka.org/v1/docs/index?lang=en&view=full#intro)
[Local](#install)
[Relative](../index.md?file=readme.md#intro)
[Other server](https://example.org/v1/docs/index)
[Live API](/v1/status)
"""
            (docs / "setup/install.md").write_text(markdown)
            out = root / "offline"
            with patch.object(export, "ROOT", root), redirect_stdout(StringIO()):
                export.export(out)
            links = Links((out / "setup/install.html").read_text()).links
            for target in ("../pages.json", "../raw/index.md", "../tools.json", "../index.html#home", "../index.html?file=readme.md#intro",
                           "../index.html?lang=en&view=full#intro", "install.html#install",
                           "https://example.org/v1/docs/index", "/v1/status"):
                with self.subTest(target=target):
                    self.assertIn(target, links)
            self.assertEqual((out / "tools.json").read_bytes(), tools)
            self.assertEqual((out / "raw/setup/install.md").read_text(), markdown)
            short = json.loads((out / "pages.json").read_text())
            full = json.loads((out / "all.json").read_text())
            self.assertEqual([p["html_url"] for p in short["pages"]], ["index.html", "setup/install.html"])
            self.assertNotIn("markdown", short["pages"][1])
            self.assertEqual(full["pages"][1]["markdown"], markdown)

    def test_cli_exports_the_shipping_guides(self):
        with TemporaryDirectory() as tmp, patch.object(sys, "argv", ["export.py", tmp]), redirect_stdout(StringIO()):
            with patch.object(sys, "path", list(sys.path)):
                runpy.run_path(export.__file__, run_name="__main__")
            self.assertIn("Prepare your first environment", (Path(tmp) / "setup/installation.html").read_text())
            self.assertTrue((Path(tmp) / "raw/setup/installation.md").is_file())


class SelfHostInstallation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        source = self.root / "checkout"
        (source / "docs").mkdir(parents=True)
        template = json.loads((installer.ROOT / "environments.json").read_text())["environments"][0]
        self.images = {"native": "sha256:" + "1" * 64, "multi": "sha256:" + "2" * 64}
        releases = {name: {"index_digest": digest, "platforms": ["linux/amd64"] if name == "native"
                        else ["linux/amd64", "linux/arm64"]} for name, digest in self.images.items()}
        entries = [{**template, "name": name} for name in ("multi", "native", "unpublished")]
        (source / "environments.json").write_text(json.dumps({"environments": entries}))
        (source / "docs/image-releases.json").write_text(json.dumps(releases))
        self.state = self.root / "state"
        self.enterContext(patch.object(installer, "ROOT", source))
        self.pull = self.enterContext(patch.object(installer.subprocess, "run"))
        self.enterContext(redirect_stdout(StringIO()))

    def test_gateway_loads_the_selected_images_in_order_and_reuses_its_token(self):
        installer.prepare(self.state, ["multi", "native", "multi"])
        prefix = "debganguly/eureka-engine@"
        self.assertEqual(self.pull.call_args_list, [
            call(["docker", "pull", prefix + self.images["multi"]], check=True),
            call(["docker", "pull", "--platform", "linux/amd64", prefix + self.images["native"]], check=True)])
        catalog = self.state / "environments.json"
        self.assertEqual([(e.name, e.warm, e.image) for e in load_environments(catalog)],
                         [(name, 0, prefix + self.images[name]) for name in ("multi", "native")])
        token = self.state / "admin.token"
        first = token.read_bytes()
        self.assertRegex(first.decode().strip(), r"^[0-9a-f]{64}$")
        self.assertEqual(token.stat().st_mode & 0o777, 0o600)
        installer.prepare(self.state, ["native"])
        self.assertEqual([e.name for e in load_environments(catalog)], ["native"])
        self.assertEqual(token.read_bytes(), first)

    def test_unknown_and_unpublished_environments_stop_before_the_first_pull(self):
        for name in ("unknown", "unpublished"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                installer.prepare(self.state, ["native", name])
        self.pull.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_failed_pull_or_catalog_rename_keeps_the_previous_installation(self):
        installer.prepare(self.state, ["native"])
        before = {p.name: p.read_bytes() for p in self.state.iterdir()}
        self.pull.side_effect = [None, subprocess.CalledProcessError(1, "docker")]
        with self.assertRaises(subprocess.CalledProcessError):
            installer.prepare(self.state, ["native", "multi"])
        self.assertEqual({p.name: p.read_bytes() for p in self.state.iterdir()}, before)
        self.pull.side_effect = None
        with patch.object(Path, "replace", side_effect=OSError("disk full")), self.assertRaisesRegex(OSError, "disk full"):
            installer.prepare(self.state, ["multi"])
        self.assertEqual({p.name: p.read_bytes() for p in self.state.iterdir()}, before)

    def test_empty_existing_token_is_reported_and_catalog_is_preserved(self):
        self.state.mkdir()
        token = self.state / "admin.token"
        token.write_text("\n")
        catalog = self.state / "environments.json"
        catalog.write_text("previous catalog")
        with self.assertRaisesRegex(ValueError, "empty"):
            installer.prepare(self.state, ["native"])
        self.assertEqual(token.read_text(), "\n")
        self.assertEqual(catalog.read_text(), "previous catalog")

    def test_cli_loads_its_catalog_and_reports_unknown_environment(self):
        source_name = next(iter(json.loads((Path(installer.__file__).resolve().parents[1] / "image-releases.json").read_text())))
        argv = ["prepare_self_host.py", "--state-dir", str(self.state), source_name]
        with patch.object(sys, "argv", argv):
            runpy.run_path(installer.__file__, run_name="__main__")
        self.assertEqual([entry.name for entry in load_environments(self.state / "environments.json")], [source_name])
        errors = StringIO()
        with patch.object(sys, "argv", [*argv[:-1], "missing-env"]), redirect_stderr(errors), self.assertRaises(SystemExit) as stopped:
            runpy.run_path(installer.__file__, run_name="__main__")
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("No pinned worker for missing-env", errors.getvalue())
