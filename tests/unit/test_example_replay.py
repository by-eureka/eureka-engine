"""Contracts between the published guides, replay runner and worker line protocol."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docs import verify_examples as replay


class ExampleReplay(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "docs/environments").mkdir(parents=True)
        (self.root / "gateway").mkdir()
        self.release = {"index_digest": "sha256:" + "1" * 64, "platforms": ["linux/arm64"]}
        self.releases = {"first": self.release, "second": {**self.release, "platforms": ["linux/amd64", "linux/arm64"]}}
        (self.root / "docs/image-releases.json").write_text(json.dumps(self.releases))
        (self.root / "gateway/tools.json").write_text(json.dumps({"check": {
            "http_example": """curl -d '{"environment":"first","content":"example : True := by trivial"}' example.test""",
            "example_response": '{"okay":true,"lean_messages":{"errors":[]}}'}}))
        self.proof = "theorem correct : True := by trivial"
        for name in self.releases:
            (self.root / f"docs/environments/{name}.md").write_text(f"# Example\n\n```lean\n{self.proof}\n```\n")
        self.enterContext(patch.object(replay, "ROOT", self.root))

    def test_tool_and_version_guides_produce_worker_requests_and_independent_verdicts(self):
        cases = replay.tool_examples()
        self.assertEqual(cases, {"first": [({"id": "check", "tool": "check", "args": {"content": "example : True := by trivial"}},
                                          {"okay": True, "lean_messages": {"errors": []}})]})
        check, complete, placeholder = replay.version_examples("first")
        self.assertEqual(check[0], {"id": "check", "tool": "check", "args": {"content": self.proof}})
        self.assertEqual(check[1]["lean_messages"], {"errors": []})
        for case, source, verdict in [(complete, self.proof, True), (placeholder, "theorem correct : True := by sorry", False)]:
            self.assertEqual(case[0]["tool"], "verify_proof")
            self.assertEqual(case[0]["args"], {"formal_statement": "theorem correct : True := by sorry", "content": source})
            self.assertEqual(case[1], {"okay": verdict})
        page = self.root / "docs/environments/first.md"
        for body in ("# No example", "```lean\n#check Nat\n```"):
            page.write_text(body)
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "first:"):
                replay.version_examples("first")

    def test_replay_starts_a_pinned_worker_and_compares_correlated_results(self):
        cases = replay.tool_examples()["first"]
        ready = {"event": "ready", "environment": "first"}
        answer = {"id": "check", "result": {"okay": True, "lean_messages": {"errors": [], "infos": []}}}
        for platforms in (["linux/arm64"], ["linux/amd64", "linux/arm64"]):
            stdout = "\n".join(map(json.dumps, [ready, answer]))
            with self.subTest(platforms=platforms), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout)) as docker:
                replay.run_examples("first", {**self.release, "platforms": platforms}, cases)
                command, = docker.call_args.args
                platform = ["--platform", "linux/arm64"] if len(platforms) == 1 else []
                self.assertEqual(command, ["docker", "run", "--rm", "-i", "--network", "none", *platform,
                                           "debganguly/eureka-engine@" + self.release["index_digest"]])
                self.assertEqual([json.loads(line) for line in docker.call_args.kwargs["input"].splitlines()], [cases[0][0]])
                self.assertTrue(docker.call_args.kwargs["check"])

    def test_replay_rejects_incomplete_or_mismatched_transcripts(self):
        ready = {"event": "ready", "environment": "first"}
        good = {"id": "check", "result": {"okay": True, "lean_messages": {"errors": []}}}
        cases = replay.tool_examples()["first"]
        for transcript, error in [
            ([], "ready"), ([{"event": "other"}], "ready"), ([{**ready, "environment": "old"}], "ready"),
            ([ready], "shorter"), ([ready, good, good], "longer"),
            ([ready, {**good, "id": "other"}], "reply ID"),
            ([ready, {**good, "result": {"okay": 1}}], "expected True"),
            ([ready, {**good, "result": {"okay": True, "lean_messages": {}}}], "errors is missing"),
            ([ready, {**good, "result": {"okay": False}}], "received False"),
        ]:
            stdout = "\n".join(map(json.dumps, transcript))
            with self.subTest(error=error), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout)):
                with self.assertRaisesRegex(ValueError, error):
                    replay.run_examples("first", self.release, cases)

    def test_cli_validates_all_names_before_running_and_replays_each_selection_once(self):
        for flags, names, ids in [
            ([], ["first"], ["check"]),
            (["--version-guides"], ["first", "second"], ["check", "complete", "placeholder"]),
            (["--version-guides", "second", "second"], ["second"], ["check", "complete", "placeholder"])]:
            with self.subTest(flags=flags), patch.object(sys, "argv", ["verify_examples.py", *flags]), patch.object(replay, "run_examples") as run:
                replay.main()
                self.assertEqual([c.args[0] for c in run.call_args_list], names)
                for invocation in run.call_args_list:
                    name, release, cases = invocation.args
                    self.assertEqual(release, self.releases[name])
                    self.assertEqual([request["id"] for request, _ in cases], ids)
        errors = io.StringIO()
        with patch.object(sys, "argv", ["verify_examples.py", "--version-guides", "unknown-example"]), redirect_stderr(errors):
            with self.assertRaises(SystemExit) as rejected:
                runpy.run_path(replay.__file__, run_name="__main__")
        self.assertEqual(rejected.exception.code, 2)
        self.assertIn("Unknown environment unknown-example", errors.getvalue())


class CompilerCompatibility(unittest.TestCase):
    def test_image_build_selects_the_matching_lean_api(self):
        script = Path(replay.__file__).parents[1] / "docker/compat-variant.py"
        for version, variant in (("4.21.0", "pre-raw"), ("4.22.0", "pre-raw"), ("4.23.0", "pre-raw-treemap"),
                                 ("4.24.1", "pre-raw-treemap"), ("4.25.0-rc1", "current"), ("4.35.0", "current")):
            out = io.StringIO()
            with self.subTest(version=version), patch.object(sys, "argv", [str(script), version]), redirect_stdout(out):
                runpy.run_path(str(script), run_name="__main__")
                self.assertEqual(out.getvalue().strip(), variant)
        with patch.object(sys, "argv", [str(script), "unknown"]), self.assertRaisesRegex(SystemExit, "bad version unknown"):
            runpy.run_path(str(script), run_name="__main__")
