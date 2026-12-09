import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gateway.comparator import ComparatorConfig, REJECTIONS, _prepare_sources, run_comparator


class ComparatorAdapter(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.work = root / "work"
        self.work.mkdir()
        config = {"COMPARATOR_ROOT": str(root), "COMPARATOR_PACKAGES": str(root / "packages"),
                  "COMPARATOR_TEMPLATE": str(root / "template"), "COMPARATOR_TIMEOUT": "45",
                  "COMPARATOR_ENVIRONMENT": "test-env", "COMPARATOR_WORKDIR": str(self.work)}
        env = patch.dict(os.environ, config)
        env.start()
        self.addCleanup(env.stop)
        self.cfg = ComparatorConfig.from_env()
        self.cfg.template.mkdir()
        for name in ("lakefile.toml", "lake-manifest.json", "lean-toolchain", "Proofs.lean"):
            (self.cfg.template / name).write_text("template " + name)
        (self.cfg.template / "config.json").write_text('{"option": true}')
        prepare = patch("gateway.comparator._prepare_sources",
                        return_value=("import Mathlib\n\ntheorem keep : True := by sorry\n",
                                      "import Mathlib\n\ntheorem keep : True := by trivial\n"))
        self.prepare = prepare.start()
        self.addCleanup(prepare.stop)

    def judge(self, theorems=("keep",)):
        return run_comparator(self.cfg, "import Nat\n\ntheorem keep : True := by sorry",
                              "import Nat\ntheorem keep : True := by trivial", list(theorems), ["value"])

    def test_reports_each_missing_host_prerequisite(self):
        cfg = self.cfg
        self.assertEqual(cfg.environment, "test-env")
        for binary in (cfg.binary, cfg.lean4export):
            self.assertIn(str(binary), cfg.available())
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.touch()
        self.assertIn(str(cfg.packages), cfg.available())
        (cfg.packages / "mathlib").mkdir(parents=True)
        config = cfg.template / "config.json"
        config.unlink()
        self.assertIn(str(cfg.template), cfg.available())
        config.write_text("{}")
        for tool in ("landrun", "systemd-run", "lake"):
            with self.subTest(tool=tool), patch("gateway.comparator.shutil.which",
                                               side_effect=lambda name: None if name == tool else name):
                self.assertEqual(cfg.available(), f"{tool} is not in PATH")
        with patch("gateway.comparator.shutil.which", side_effect=lambda name: name):
            self.assertIsNone(cfg.available())

    def test_matches_the_comparator_to_the_template_toolchain(self):
        toolchain = self.cfg.template / "lean-toolchain"
        for value, environment, bundled in (
            ("leanprover/lean4:v4.33.0", "lean-4.33.0", False),
            ("not-a-release", "lean-4.33.0", False),
            ("leanprover/lean4:v4.35.0", "lean-4.35.0", True),
            ("leanprover/lean4:v4.36.1", "lean-4.36.1", True),
        ):
            with self.subTest(toolchain=value), patch.dict(os.environ):
                del os.environ["COMPARATOR_ENVIRONMENT"]
                toolchain.write_text(value + "\n")
                cfg = ComparatorConfig.from_env()
                self.assertEqual(cfg.environment, environment)
                self.assertIs(cfg.bundled, bundled)
        self.assertEqual(ComparatorConfig.from_env().environment, "test-env")

    def test_prepares_both_original_sources_with_the_toolchain_parser(self):
        path = "/lean/bin"
        statement = "import Init\ndef text := \"one\nimport quoted text\ntwo\"\n"
        candidate = statement.replace("two", "three")
        expected = [source.replace("import Init", "import Mathlib", 1) for source in (statement, candidate)]

        def parse(command, *, cwd, env, input, capture_output, text, timeout, check):
            self.assertEqual(command[:2], ["lean", "--run"])
            self.assertEqual(Path(command[2]).name, "comparator_header.lean")
            self.assertEqual(env["PATH"], path)
            self.assertEqual(cwd, self.work)
            self.assertEqual(json.loads(input), [statement, candidate])
            self.assertTrue(capture_output and text and check)
            self.assertEqual(timeout, 45)
            return subprocess.CompletedProcess(command, 0, json.dumps(expected), "")

        with patch("gateway.comparator.subprocess.run", side_effect=parse):
            self.assertEqual(_prepare_sources(self.work, path, 45, statement, candidate), tuple(expected))

    def test_reports_parser_failure_without_launching_comparator(self):
        errors = (
            (subprocess.CalledProcessError(1, ["lean"], stderr="invalid Lean import\n"), "invalid Lean import"),
            (subprocess.CalledProcessError(1, ["lean"], output="could not compile parser\n"),
             "could not compile parser"),
            (ValueError("invalid parser reply"), "invalid parser reply"),
            (OSError("compiler missing"), "compiler missing"),
        )
        for error, detail in errors:
            with self.subTest(detail=detail), patch("gateway.comparator.subprocess.run") as run:
                self.prepare.side_effect = error
                result = self.judge()
                self.assertEqual(result.verdict, "error")
                self.assertEqual(result.report, f"could not prepare Lean import headers: {detail}")
                run.assert_not_called()
                self.assertEqual(list(self.work.iterdir()), [])

    def test_bundled_comparator_uses_lake_and_mounts_the_packages_read_only(self):
        (self.cfg.template / "lean-toolchain").write_text("leanprover/lean4:v4.35.0\n")
        self.cfg = ComparatorConfig.from_env()
        (self.cfg.packages / "mathlib").mkdir(parents=True)
        with patch("gateway.comparator.shutil.which", side_effect=lambda name: None if name == "bwrap" else name):
            self.assertEqual(self.cfg.available(), "bwrap is not in PATH")
        with patch("gateway.comparator.shutil.which", side_effect=lambda name: name):
            self.assertIsNone(self.cfg.available())

        def complete(command, *, capture_output, text, timeout):
            work = Path(command[command.index("--working-directory") + 1])
            packages = work / ".lake/packages"
            self.assertTrue(capture_output)
            self.assertTrue(text)
            self.assertTrue(packages.is_dir())
            self.assertFalse(packages.is_symlink())
            mount = command.index("--ro-bind")
            self.assertEqual(command[mount + 1:mount + 3], [str(self.cfg.packages.resolve()), str(packages)])
            self.assertEqual(command[-5:], ["--", "lake", "comparator", "--config", "config.json"])
            self.assertIn("--property=RuntimeMaxSec=45", command)
            self.assertEqual(timeout, 105)
            self.assertEqual(json.loads((work / "config.json").read_text()),
                             {"option": True, "theorem_names": ["keep"], "definition_names": ["value"]})
            return subprocess.CompletedProcess(command, 0, "Your solution is okay!", "")

        with patch("gateway.comparator.subprocess.run", side_effect=complete):
            self.assertEqual(self.judge().verdict, "accepted")
        self.assertEqual(list(self.work.iterdir()), [])

    def test_verifies_the_declared_names_in_an_isolated_template_copy(self):
        def complete(command, *, capture_output, text, timeout):
            work = Path(command[command.index("--working-directory") + 1])
            self.assertTrue(capture_output)
            self.assertTrue(text)
            self.assertEqual(work.parent, self.work)
            self.assertEqual(command[-4:], ["lake", "env", str(self.cfg.binary), "config.json"])
            self.assertIn("--property=RuntimeMaxSec=45", command)
            self.assertEqual(timeout, 105)
            self.assertEqual((work / ".lake/packages").readlink(), self.cfg.packages)
            self.assertEqual((work / "Proofs/Challenge.lean").read_text(),
                             "import Mathlib\n\ntheorem keep : True := by sorry\n")
            self.assertEqual((work / "Proofs/Solution.lean").read_text(),
                             "import Mathlib\n\ntheorem keep : True := by trivial\n")
            self.assertEqual(json.loads((work / "config.json").read_text()),
                             {"option": True, "theorem_names": ["keep"], "definition_names": ["value"]})
            return subprocess.CompletedProcess(command, 0, "Your solution is okay!", "")

        with patch("gateway.comparator.subprocess.run", side_effect=complete):
            result = self.judge()
        self.assertTrue(result.okay)
        self.assertEqual(result.verdict, "accepted")
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(json.loads((self.cfg.template / "config.json").read_text()), {"option": True})

    def test_bundled_comparator_uses_definition_targets_without_theorems(self):
        self.cfg.bundled = True
        statement = "def completedValue : Nat := sorry"
        candidate = "def completedValue : Nat := 7"

        def complete(command, **_):
            work = Path(command[command.index("--working-directory") + 1])
            self.assertEqual(json.loads((work / "config.json").read_text()),
                             {"option": True, "theorem_names": [], "definition_names": ["completedValue"]})
            return subprocess.CompletedProcess(command, 0, "Your solution is okay!", "")

        with patch("gateway.comparator.subprocess.run", side_effect=complete) as run:
            empty = run_comparator(self.cfg, candidate, candidate, [], [])
            self.assertEqual(empty.verdict, "error")
            self.assertIn("no theorem or definition hole", empty.report)
            run.assert_not_called()

            verdict = run_comparator(self.cfg, statement, candidate, [], ["completedValue"])
            self.assertTrue(verdict.okay)
            self.assertEqual(verdict.verdict, "accepted")
            run.assert_called_once()
        self.assertEqual(list(self.work.iterdir()), [])

    def test_distinguishes_proof_rejection_from_execution_failure(self):
        examples = [(1, "", marker, "rejected") for marker in REJECTIONS]
        examples.extend([
            (1, "Building Proofs.Solution", "Solution.lean:3: error: unsolved goals", "rejected"),
            (1, "Building Proofs.Solution", "lake unavailable", "error"),
            (1, "Building Proofs.Solution", "Solution.lean:3: warning: diagnostic", "error"),
            (1, "", "PANIC: " + REJECTIONS[0], "error"),
            (1, "Your solution is okay!", "process failed", "error"),
            (0, "no verdict", "", "error"),
        ])
        for code, out, err, verdict in examples:
            process = subprocess.CompletedProcess([], code, out, err)
            with self.subTest(out=out, err=err), patch("gateway.comparator.subprocess.run", return_value=process):
                result = self.judge()
                self.assertFalse(result.okay)
                self.assertEqual(result.verdict, verdict)
                self.assertEqual(result.report, (out + "\n" + err).strip())
                self.assertEqual(list(self.work.iterdir()), [])

    def test_no_theorems_timeout_and_long_diagnostic(self):
        with patch("gateway.comparator.subprocess.run", side_effect=subprocess.TimeoutExpired("lake", 105)) as run:
            empty = self.judge(())
            self.assertEqual(empty.verdict, "error")
            self.assertIn("no theorem", empty.report)
            run.assert_not_called()
            timed_out = self.judge()
            self.assertFalse(timed_out.okay)
            self.assertIn("45s", timed_out.report)
        self.assertEqual(list(self.work.iterdir()), [])
        with patch("gateway.comparator.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 1, "a" * 70000, "final diagnostic")):
            failure = self.judge()
        self.assertEqual(len(failure.report), 65536)
        self.assertTrue(failure.report.endswith("final diagnostic"))
