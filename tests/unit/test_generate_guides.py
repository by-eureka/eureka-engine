"""Test the executable examples and release metadata used when building the guides."""
import ast
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import re
import runpy
import shlex
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

DOCS = Path(__file__).resolve().parents[2] / "docs"
with patch.object(sys, "path", [str(DOCS), *sys.path]):
    from docs import generate
    from environments import directory, environment_page


def python_request(markdown, tool):
    code = re.search(r"^```python\n(.*?)^```", markdown, re.S | re.M)[1]
    call, = [node for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == tool]
    return {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}


class PublishedToolExamples(unittest.TestCase):
    def test_command_line_explains_how_to_check_without_overwriting_the_guides(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["generate.py", "--help"]), redirect_stdout(output), self.assertRaises(SystemExit) as stop:
            runpy.run_path(str(DOCS / "generate.py"), run_name="__main__")
        self.assertEqual(stop.exception.code, 0)
        self.assertIn("--check", output.getvalue())
        self.assertIn("without writing", output.getvalue())

    def test_first_curl_request_and_python_example_preserve_lean_prime_names(self):
        proof = "theorem add_zero' (n : Nat) : n + 0 = n := by\n  rfl"
        first = {"content": proof, "environment": "fixture", "options": {"enabled": True}}
        extra = {"content": "example : True := trivial"}
        curl = "curl -sS example.invalid -d "
        tool = {**generate.TOOLS["check"], "http_example": curl + shlex.quote(json.dumps(first))
                + "\n\n" + curl + shlex.quote(json.dumps(extra))}
        markdown = generate.page("check", tool)
        self.assertIn("Another request", markdown)
        self.assertIn(shlex.quote(json.dumps(extra)), markdown)
        self.assertEqual(python_request(markdown, "check"), first)

    def test_reference_sections_keep_required_fields_custom_order_and_cli_instructions(self):
        tool = {**generate.TOOLS["check"], "deprecated": "Use the new tool.",
                "inputs": [{"name": "proof", "type": "textarea", "required": True, "details": "A proof."},
                           {"name": "trace", "type": "checkbox", "default": False},
                           {"name": "limit", "type": "number", "default": 2}],
                "outputs": [{"name": "message", "type": "text", "optional": True, "description": "Optional detail"}],
                "sections": {"Guide": "One example", "__inputs__": "", "__outputs__": "",
                             "__http__": "", "__response__": "", "__cli__": ""},
                "cli_examples": ["axle check Proof.lean"]}
        page = generate.page("check", tool)
        self.assertIn("Use the new tool.", page)
        self.assertLess(page.index("## Guide"), page.index("## Input Parameters"))
        self.assertLess(page.index("## Output Fields"), page.index("## CLI"))
        self.assertIn("str · required", page)
        self.assertIn("default: `False`", page)
        self.assertIn("default: `2`", page)
        self.assertIn("text · optional", page)
        self.assertEqual(page.count("## HTTP API"), 1)
        self.assertEqual(page.count("## Example Response"), 1)
        self.assertIn("axle check Proof.lean", page)
        self.assertNotIn("## Python API", page)

    def test_default_sections_include_a_single_executable_example_and_omit_an_empty_cli(self):
        tool = {**generate.TOOLS["verify_proof"], "sections": {}, "cli_examples": [], "python_example": "",
                "inputs": [{"name": "strict", "type": "checkbox", "default": True}]}
        page = generate.page("verify_proof", tool)
        args = python_request(page, "verify_proof")
        self.assertIn("formal_statement", args)
        self.assertIn("default: `True`", page)
        self.assertNotIn("## CLI", page)
        self.assertNotIn("Additional client options", page)
        self.assertIn("verify-in-ci.md", page)
        self.assertNotIn("verify-in-ci.md", generate.page("extract_decls", generate.TOOLS["extract_decls"]))
        self.assertEqual(generate.fmt_default(None), "")
        for command in ("curl nowhere", "curl nowhere -d"):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "Missing JSON example for verify_proof"):
                generate.python_section("verify_proof", {**tool, "http_example": command})


class EnvironmentGuides(unittest.TestCase):
    def setUp(self):
        self.envs = {e["name"]: e for e in json.loads((DOCS.parent / "environments.json").read_text())["environments"]}
        self.releases = json.loads((DOCS / "image-releases.json").read_text())
        self.base = self.envs["lean-4.35.0"]
        self.release = self.releases[self.base["name"]]

    def test_catalog_shows_the_compiler_mathlib_pin_and_platform_specific_download(self):
        base = self.base
        spec = {**base, "name": "new-lib", "repo_url": "https://example.org/new.git", "revision": "fixed",
                "imports": "import Mathlib\nimport New", "subdir": "lean", "excluded_modules": ["Collision"]}
        release = {**self.release, "platforms": ["linux/amd64"], "compressed_layer_bytes": {"linux/amd64": 2**30}}
        listing = directory([base, spec], {base["name"]: release})
        self.assertIn("1.0 GiB (`linux/amd64`)", listing)
        self.assertIn(release["mathlib_commit"], listing)
        self.assertIn("[new-lib](new-lib.md)", listing)
        self.assertIn("Awaiting image", listing)
        draft = environment_page(spec, None, [spec, base])
        self.assertIn("https://example.org/new/tree/fixed/lean", draft)
        self.assertIn(".excluded_modules", draft)
        self.assertIn("uses the same compiler", draft)
        self.assertNotIn("docker pull", draft)
        self.assertIn("import New", draft)
        for platforms, flag in [(["linux/amd64"], " --platform linux/amd64"), (["linux/amd64", "linux/arm64"], "")]:
            text = environment_page(base, {**release, "platforms": platforms}, [base])
            self.assertIn('docker pull' + flag + ' "$IMAGE"', text)
            self.assertIn(release["index_digest"], text)
        without_size = environment_page(base, {**release, "compressed_layer_bytes": {}}, [base])
        self.assertIn(release["index_digest"], without_size)
        self.assertNotIn("compressed layers total", without_size)

    def test_specialist_example_uses_its_own_source_and_mismatched_releases_cannot_be_advertised(self):
        env = self.envs["cslib"]
        source = (DOCS / "examples/cslib.lean").read_text().strip()
        text = environment_page(env, None, [env])
        self.assertIn(source, text)
        for wrong in [{"index_digest": "latest"}, {"toolchain": "other"}, {"project_revision": "other"}]:
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "Release metadata does not match"):
                environment_page(self.base, {**self.release, **wrong}, [self.base])

    def test_build_writes_checks_and_reports_stale_or_obsolete_generated_files(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            docs = root / "docs"
            (docs / "templates").mkdir(parents=True)
            (docs / "templates/docker.md.in").write_text("pin={EXAMPLE_INDEX_DIGEST}{EXAMPLE_PLATFORM_FLAG}\n")
            (docs / "image-releases.json").write_text(json.dumps({self.base["name"]: self.release}))
            (root / "environments.json").write_text(json.dumps({"environments": [self.base]}))
            def build(*args):
                with patch.object(sys, "argv", ["generate.py", *args]), redirect_stdout(io.StringIO()):
                    generate.main()
            with patch.multiple(generate, ROOT=root, OUT=docs / "tools", TOOLS={"check": generate.TOOLS["check"]}):
                build()
                generated = docs / "tools/check.md"
                original = generated.read_text()
                self.assertIn("# check", original)
                self.assertIn(self.release["index_digest"], (docs / "setup/docker.md").read_text())
                self.assertTrue((docs / "environments/index.md").is_file())
                build("--check")
                generated.write_text("stale")
                with self.assertRaisesRegex(SystemExit, "Regenerate docs/tools/check.md"):
                    build("--check")
                self.assertEqual(generated.read_text(), "stale")
                build()
                self.assertEqual(generated.read_text(), original)
                (docs / "environments/removed.md").write_text("old compiler")
                with self.assertRaisesRegex(SystemExit, "obsolete.*removed.md"):
                    build("--check")
