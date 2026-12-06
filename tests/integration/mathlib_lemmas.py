"""Lift lemmas through the HTTP worker with the pinned Mathlib command parser."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from urllib.request import Request, urlopen

from tests.integration.core_gateway import ENVIRONMENT, ROOT, core_gateway


class MathlibLemmaContract(unittest.TestCase):
    def test_exported_names_and_reconstructed_proofs(self):
        package = Path(os.environ["MATHLIB_DIR"]).resolve(strict=True)
        toolchain = (ROOT / "lean/lean-toolchain").read_text().strip()
        catalog = json.loads((ROOT / "environments.json").read_text())
        runtime = next(e for e in catalog["environments"] if e["lean_toolchain"] == toolchain)
        pin = next(d["rev"] for d in runtime["dependencies"] if d["name"] == "mathlib")
        rev = subprocess.check_output(["git", "-C", package, "rev-parse", "HEAD"], text=True).strip()
        self.assertTrue(rev.startswith(pin))
        self.assertEqual((package / "lean-toolchain").read_text().strip(), toolchain)
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            env = dict(os.environ, ELAN_TOOLCHAIN=toolchain, LEAN_PATH=tmp)

            def compile_lean(cwd, name, output=None):
                args = ["lean", "-o", str(output), name] if output else ["lean", name]
                run = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=90)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

            for module in ("Mathlib/Tactic/Linter/DirectoryDependency", "Mathlib/Tactic/Linter/Header", "Mathlib/Tactic/Lemma"):
                target = build / (module + ".olean")
                target.parent.mkdir(parents=True, exist_ok=True)
                compile_lean(package, module + ".lean", target)

            header = "import Mathlib.Tactic.Lemma"
            with core_gateway(imports=header, lean_path=build) as base:
                def call(tool, source, **args):
                    payload = dict(content=source, environment=ENVIRONMENT, **args)
                    request = Request(base + "/api/v1/" + tool, data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=60) as response:
                        result = json.load(response)
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    return result

                for tool, block, name, proof in [
                    ("have2lemma", "theorem answer.{u} (α : Type u) (x : α) : x = x := by\n"
                     "  have h : x = x := rfl\n  exact h", "h", "example : 3 = 3 := Demo.answer.h_1 Nat 3"),
                    ("have2lemma", "namespace Other\ndef val (n : Nat) := n + 1\nend Other\n"
                     "open Other in\ntheorem answer (n : Nat) : val n = val n := by\n"
                     "  let k := val n\n  have h : k = val n := Eq.refl k\n  exact h", "h",
                     "example (n : Nat) : Demo.Other.val n = n + 1 := @Demo.answer.h_1 n"),
                    ("have2lemma", 'theorem answer (x : Nat) (hx : x = 0) : True := by\n'
                     '  let x := "new"\n  have h : x = "new" := Eq.refl x\n  exact True.intro', "h",
                     'example (n : Nat) (h : n = 0) : "new" = "new" := @Demo.answer.h_1 n h'),
                    ("sorry2lemma", "theorem answer : (True → True) ∧ (False → False) := by\n"
                     "  constructor <;> (intro h; sorry)", "sorried",
                     "example : True → True := Demo.answer.sorried_1\nexample : False → False := Demo.answer.sorried_2"),
                ]:
                    with self.subTest(tool=tool):
                        source = f"{header}\nset_option autoImplicit false\nnamespace Demo\nlemma answer.{name} : ¬False := id\n{block}\nend Demo"
                        opts = {"include_have_body": True} if tool == "have2lemma" else {}
                        result = call(tool, source, reconstruct_callsite=True, **opts)
                        expected = ["Demo.answer.h_1"] if tool == "have2lemma" else ["Demo.answer.sorried_1", "Demo.answer.sorried_2"]
                        self.assertEqual(result["lemma_names"], expected)
                        self.assertEqual(result["tool_messages"]["warnings"], [])
                        (build / "Lifted.lean").write_text(result["content"])
                        (build / "Reader.lean").write_text(f"import Lifted\nexample : ¬False := Demo.answer.{name}\n{proof}\n")
                        compile_lean(build, "Lifted.lean", build / "Lifted.olean")
                        compile_lean(build, "Reader.lean")

                source = header + "\nnamespace Demo\nlemma first : True := trivial\nlemma second : True := first\nend Demo\n"
                changed = call("theorem2lemma", source, target="theorem", names=["Demo.second"])["content"]
                self.assertEqual(changed, source.replace("lemma second", "theorem second"))
                restored = call("theorem2lemma", changed, target="lemma", names=["Demo.second"])["content"]
                self.assertEqual(restored, source)
                (build / "RoundTrip.lean").write_text(restored)
                (build / "Reader.lean").write_text("import RoundTrip\nexample : True ∧ True := ⟨Demo.first, Demo.second⟩\n")
                compile_lean(build, "RoundTrip.lean", build / "RoundTrip.olean")
                compile_lean(build, "Reader.lean")
