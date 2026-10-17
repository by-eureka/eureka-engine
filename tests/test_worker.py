"""End-to-end tests of the Lean worker: every tool against the prebuilt Mathlib on this machine.

    python3 -m unittest tests.test_worker -v

Needs the built worker (lean/.lake/build/bin/engine-worker) and dev/project pointing at a
prebuilt Mathlib; the whole module is skipped otherwise. One worker is started for the module
(Mathlib imports once, about 6 s); each test sends a request and checks the response against
AXLE's documented behavior. Expected values marked "AXLE" were observed from axle.axiommath.ai.
"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from worker_client import Worker, lake_env  # noqa: E402

WORKER = ROOT / "lean/.lake/build/bin/engine-worker"
PROJECT = ROOT / "dev/project"
ENV = "lean-4.33.0"


def available() -> bool:
    return WORKER.is_file() and (PROJECT / "lakefile.toml").is_file() and (PROJECT / ".lake/packages/mathlib").is_dir()


@unittest.skipUnless(available(), "worker binary or dev project missing")
class WorkerTests(unittest.TestCase):
    worker: Worker

    @classmethod
    def setUpClass(cls):
        env = {**os.environ, "LEAN_PATH": lake_env(PROJECT, "LEAN_PATH"),
               "LEAN_SYSROOT": lake_env(PROJECT, "LEAN_SYSROOT"), "ENGINE_IMPORTS": "import Mathlib"}
        cls.worker = Worker([str(WORKER)], env)

    @classmethod
    def tearDownClass(cls):
        cls.worker.close()

    def run_tool(self, tool, **args):
        args.setdefault("environment", ENV)
        return self.worker.request(tool, args)

    # -- check ----------------------------------------------------------------------------------

    def test_check_matches_axle(self):
        r = self.run_tool("check", content="import Mathlib\n#eval 2+2\ntheorem foo : 1 = 1 := by sorry\n"
                                           "theorem bar : 2 = 2 := by\n  rfl\n  simp")
        self.assertFalse(r["okay"])
        self.assertEqual(r["failed_declarations"], ["foo"])  # AXLE
        self.assertEqual(r["lean_messages"]["errors"], ["-:6:2-6:6: error: No goals to be solved\n"])  # AXLE
        self.assertEqual(r["lean_messages"]["infos"], ["-:2:0-2:5: info: 4\n"])  # AXLE
        self.assertEqual(r["lean_messages"]["warnings"], ["-:3:8-3:11: warning: declaration uses `sorry`\n"])
        self.assertEqual(r["tool_messages"]["warnings"], ["Declaration 'foo' is incomplete (uses 'sorry' or has errors)"])
        self.assertIn("-:3:26: info: unsolved goals at sorry:\n⊢ 1 = 1", r["tool_messages"]["infos"])
        self.assertTrue(r["content"].endswith("\n"))

    def test_check_header_substitution_and_selection(self):
        r = self.run_tool("check", content="theorem a : 1 = 1 := by\n  rfl\ntheorem b : 2 = 2 := by\n  simp\n  rfl\n"
                                           "theorem c : 3 = 3 := sorry", names=["b"])
        self.assertTrue(r["content"].startswith("import Mathlib\n"))
        # `simp` closes the goal, so `b`'s proof is complete despite the error at `rfl` (as AXLE).
        self.assertEqual(r["failed_declarations"], [])
        self.assertEqual(r["lean_messages"]["errors"], ["-:6:2-6:5: error: No goals to be solved\n"])
        self.assertEqual(r["lean_messages"]["warnings"], [])  # c's sorry was not elaborated

    def test_check_user_errors(self):
        self.assertEqual(self.run_tool("check")["user_error"], "invalid args: content: String expected")
        self.assertIn("No declaration named 'nope'", self.run_tool("check", content="theorem a : 1 = 1 := rfl", names=["nope"])["user_error"])
        self.assertIn("unknown option 'nope'", self.run_tool("check", content="#eval 1", global_options={"nope": 1})["user_error"])

    def test_timeout(self):
        r = self.run_tool("check", content="set_option maxRecDepth 100000 in\nset_option maxHeartbeats 0 in\n"
                                           "theorem t : Nat.Prime 1000003 := by decide", timeout_seconds=2)
        self.assertEqual(r.get("error_type"), "LeanTimeout")
        self.assertEqual(r["error"], "lean worker timeout after 2.0s")
        # The worker keeps serving afterwards.
        self.assertTrue(self.run_tool("check", content="theorem after : 1 = 1 := rfl")["okay"])

    # -- verify_proof ------------------------------------------------------------------------------

    def test_verify_find_the_answer_and_negation(self):
        r = self.run_tool("verify_proof",
                          formal_statement="import Mathlib\ndef answer : Nat := sorry\ntheorem main (n : Nat) : n + 0 = n := sorry\ntheorem q : answer = 3 := sorry",
                          content="import Mathlib\ndef answer : Nat := 3\ntheorem main (n : Nat) : n + 0 = n := by simp\ntheorem q : answer = 3 := rfl",
                          verify_negation=True)
        self.assertTrue(r["okay"])
        self.assertEqual(r["failed_declarations"], [])
        self.assertFalse(r["negation"]["okay"])
        self.assertIn("Theorem 'q' does not match expected signature: expected type ∀ (answer : ℕ), ¬answer = 3, got answer = 3",
                      r["negation"]["tool_messages"]["errors"])  # AXLE
        self.assertIn("Theorem 'main' does not match expected signature: expected type ¬∀ (n : ℕ), n + 0 = n, got ∀ (n : ℕ), n + 0 = n",
                      r["negation"]["tool_messages"]["errors"])  # AXLE
        self.assertEqual(r["_formal_declarations"], {"theorems": ["main", "q"], "definitions": ["answer"]})

    def test_verify_failures(self):
        r = self.run_tool("verify_proof", formal_statement="theorem foo : 2 = 2 := by sorry", content="theorem foo : 1 = 1 := rfl")
        self.assertEqual(r["tool_messages"]["errors"], ["Theorem 'foo' does not match expected signature: expected type 2 = 2, got 1 = 1"])
        r = self.run_tool("verify_proof", formal_statement="theorem foo : 1 = 1 := by sorry\ntheorem bar : 2 = 2 := sorry",
                          content="theorem foo : 1 = 1 := by native_decide")
        self.assertIn("Missing required declaration 'bar'", r["tool_messages"]["errors"])
        self.assertTrue(any("native_decide" in e and "not in the allowed set" in e for e in r["tool_messages"]["errors"]))
        r = self.run_tool("verify_proof", formal_statement="theorem t (n : Nat) : n = n := sorry", content="def t (n : Nat) : n = n := rfl")
        self.assertEqual(r["tool_messages"]["errors"], ["Kind mismatch for 't': candidate has def but expected theorem"])

    def test_verify_permitted_sorries_and_statement_axioms(self):
        r = self.run_tool("verify_proof", formal_statement="theorem foo (a b : Nat) : a + b = b + a := by sorry",
                          content="theorem helper : True := sorry\ntheorem foo (a b : Nat) : a + b = b + a := by\n  have := helper\n  omega",
                          permitted_sorries=["helper"])
        self.assertTrue(r["okay"], r["tool_messages"])
        r = self.run_tool("verify_proof", formal_statement="axiom ax : 1 = 2\ntheorem t : 1 = 2 := sorry",
                          content="axiom ax : 1 = 2\ntheorem t : 1 = 2 := ax", allow_statement_axioms=True)
        self.assertTrue(r["okay"], r["tool_messages"])
        r = self.run_tool("verify_proof", formal_statement="axiom ax : 1 = 2\ntheorem t : 1 = 2 := sorry",
                          content="axiom ax : 1 = 2\ntheorem t : 1 = 2 := ax")
        self.assertFalse(r["okay"])

    def test_verify_sorried_def_not_unfolded(self):
        r = self.run_tool("verify_proof", formal_statement="def F : Nat → Type := sorry\ntheorem T : ∀ n, Nonempty (F n) := sorry",
                          content="def F : Nat → Type := fun _ => Unit\ntheorem T : ∀ n, Nonempty (F n) := fun n => ⟨()⟩")
        self.assertTrue(r["okay"], r["tool_messages"])

    # -- extraction ----------------------------------------------------------------------------------

    def test_extract_decls_matches_axle(self):
        r = self.run_tool("extract_decls", content="import Mathlib\nnamespace Foo\ndef double (n : Nat) : Nat := 2 * n\n"
                                                   "theorem double_pos (n : Nat) (h : n > 0) : double n > 0 := by\n  unfold double\n  omega\n"
                                                   "example : double 1 = 2 := rfl\ninstance : Inhabited Nat := ⟨0⟩\nend Foo")
        docs = r["documents"]
        self.assertEqual(set(docs), {"Foo.double", "Foo.double_pos", "_example_7_0", "Foo.instInhabitedNat"})
        d = docs["Foo.double"]
        self.assertEqual((d["kind"], d["index"], d["line_pos"], d["signature"], d["type"]), ("def", 1, 3, "def double (n : Nat) : Nat", "ℕ → ℕ"))
        self.assertEqual(d["type_hash"], 2546708756)  # AXLE
        self.assertEqual(d["content"], "import Mathlib\n\nnamespace Foo\n\ndef double (n : Nat) : Nat := 2 * n\n\nend Foo")  # AXLE
        t = docs["Foo.double_pos"]
        self.assertEqual(t["type"], "∀ n > 0, Foo.double n > 0")  # AXLE
        self.assertEqual(t["type_hash"], 4043201878)  # AXLE
        self.assertEqual(t["tactic_counts"], {"Lean.Parser.Tactic.omega": 1, "Lean.Parser.Tactic.unfold": 1})
        self.assertEqual(sorted(t["local_value_dependencies"]), ["Foo.double", "Foo.double_pos._proof_1"])  # AXLE
        self.assertEqual(t["local_syntactic_dependencies"], ["Foo.double"])
        e = docs["_example_7_0"]
        self.assertEqual((e["kind"], e["type"], e["signature"]), ("example", "Foo.double 1 = 2", "example : double 1 = 2"))

    def test_extract_decls_modes(self):
        content = "theorem a : 1 = 1 := rfl\ndef b := 2\ntheorem c : 2 = 2 := by\n  decide"
        r = self.run_tool("extract_decls", content=content, elaborate=False)
        self.assertEqual(set(r["documents"]), {"a", "b", "c"})
        self.assertEqual(r["documents"]["a"]["type"], "")
        r = self.run_tool("extract_decls", content=content, names=["c"])
        self.assertEqual(list(r["documents"]), ["c"])
        self.assertEqual(r["documents"]["c"]["content"], "")
        r = self.run_tool("extract_theorems", content=content)
        self.assertEqual(set(r["documents"]), {"a", "c"})
        self.assertEqual(r["documents"]["a"]["theorem_messages"], r["documents"]["a"]["declaration_messages"])

    def test_extract_proof_states_matches_axle(self):
        r = self.run_tool("extract_proof_states", content="import Mathlib\ntheorem foo (n : Nat) : n + 0 = n := by\n"
                                                          "  induction n with\n  | zero => rfl\n  | succ k ih => simp")
        self.assertEqual(r["proof_states"], [
            {"line": 2, "proof_state": "n : ℕ\n⊢ n + 0 = n"}, {"line": 3, "proof_state": "n : ℕ\n⊢ n + 0 = n"},
            {"line": 4, "proof_state": "no goals"}, {"line": 5, "proof_state": "no goals"}])  # AXLE
        self.assertFalse(r["truncated"])

    # -- transformations ---------------------------------------------------------------------------

    def test_rename_matches_axle_examples(self):
        r = self.run_tool("rename", content="theorem helper : 1 + 1 = 2 := by simp\nexample : 2 = 1 + 1 := helper.symm\n\nnamespace nm\n\n"
                                            "theorem helper : 1 + 1 = 2 := by simp\ntheorem thm : 2 = 1 + 1 := helper.symm\n\nend nm\n"
                                            "inductive enum\n| caseA\n| caseB\nexample : enum := enum.caseA",
                          declarations={"helper": "outside_helper", "nm.helper": "nm.inside_helper", "nm.thm": "nm.inside_theorem", "enum": "caseEnum"})
        self.assertEqual(r["lean_messages"]["errors"], [])
        self.assertIn("example : 2 = 1 + 1 := outside_helper.symm", r["content"])
        self.assertIn("theorem inside_theorem : 2 = 1 + 1 := inside_helper.symm", r["content"])
        self.assertIn("example : caseEnum := caseEnum.caseA", r["content"])

    def test_theorem2lemma_and_theorem2sorry(self):
        r = self.run_tool("theorem2lemma", content="theorem foo : 1 = 1 := by rfl\ntheorem main : 2 = 2 := by sorry", names=["foo"])
        self.assertEqual(r["content"], "import Mathlib\nlemma foo : 1 = 1 := by rfl\ntheorem main : 2 = 2 := by sorry\n")
        r = self.run_tool("theorem2sorry", content="import Mathlib\ntheorem left_as_exercise : 1 = 1 := rfl\ntheorem the_tricky_one : 2 = 2 := by\n  rfl",
                          names=["left_as_exercise"])
        self.assertEqual(r["content"], "import Mathlib\ntheorem left_as_exercise : 1 = 1 := sorry\ntheorem the_tricky_one : 2 = 2 := by\n  rfl\n")
        r = self.run_tool("theorem2sorry", content="theorem a : 1 = 1 := rfl\ndef b := 2\ntheorem c : 2 = 2 := by\n  decide",
                          indices=[-1], theorems_only=False)
        self.assertIn("theorem c : 2 = 2 := sorry", r["content"])

    def test_have2sorry_recovers_types(self):
        r = self.run_tool("have2sorry", content="import Mathlib\ntheorem foo : 1 = 1 ∧ 2 = 2 := by\n  have h1 : 1 = 1 := by rfl\n"
                                                "  have h2 := (rfl : 2 = 2)\n  have : True := trivial\n  exact ⟨h1, h2⟩")
        self.assertIn("have h1 : 1 = 1 := sorry\n  have h2 : 2 = 2 := sorry\n  have : True := sorry", r["content"])
        self.assertEqual(r["lean_messages"]["errors"], [])

    def test_have2lemma_matches_axle_demo(self):
        r = self.run_tool("have2lemma", content="import Mathlib\ntheorem example_theorem (p q r : Prop) : p ∧ r → p ∨ q := by\n  intro hpr\n"
                                                "  have h1 : p := by simp_all\n  have h2 : r := by simp_all\n  left\n  assumption",
                          reconstruct_callsite=True, include_whole_context=False)
        self.assertIn("lemma example_theorem.h1 (p r : Prop) (hpr : p ∧ r) : p := sorry", r["content"])  # AXLE demo
        self.assertIn("lemma example_theorem.h2 (p r : Prop) (hpr : p ∧ r) (h1 : p) : r := sorry", r["content"])  # AXLE demo
        self.assertIn("have h1 : p := example_theorem.h1 p r hpr", r["content"])  # AXLE demo
        self.assertEqual(r["lemma_names"], ["example_theorem.h1", "example_theorem.h2"])
        self.assertEqual(r["lean_messages"]["errors"], [])

    def test_sorry2lemma_matches_axle_demo(self):
        r = self.run_tool("sorry2lemma", content="import Mathlib\ntheorem foo (p q : Prop) : p → q := by\n  intro hp\n  sorry\n"
                                                 "theorem multiple (n : Nat) : 1 = 1 ∧ 2 = 2 := by constructor <;> sorry", reconstruct_callsite=True)
        self.assertIn("lemma foo.sorried (p q : Prop) (hp : p) : q := sorry", r["content"])  # AXLE
        self.assertIn("constructor <;> (first | exact multiple.sorried n | exact multiple.sorried_1 n)", r["content"])  # AXLE demo
        self.assertEqual(r["lemma_names"], ["foo.sorried", "multiple.sorried", "multiple.sorried_1"])
        self.assertEqual(r["lean_messages"]["errors"], [])

    def test_normalize_matches_axle_demo(self):
        r = self.run_tool("normalize", content="import Mathlib\nopen Option\n\nnamespace test\nopen Option\n\nlemma some_lemma (α : Type) (x : α) :\n"
                                               "    Option.getD (some x) x = x := by\n  simp [getD]\n\nend test",
                          normalizations=["remove_sections", "remove_opens", "expand_decl_names", "remove_duplicates"])
        self.assertIn("lemma test.some_lemma (α : Type) (x : α) :\n    Option.getD (Option.some x) x = x := by\n  simp [Option.getD]", r["content"])
        self.assertEqual(r["lean_messages"]["errors"], [])
        self.assertEqual(r["normalize_stats"], {"expand_decl_names": 2, "remove_sections": 2, "remove_opens": 2})
        r = self.run_tool("normalize", content="import Mathlib\nsection\ntheorem foo : 1 = 1 := rfl\nend\nopen Nat in\ntheorem bar : succ 0 = 1 := rfl")
        self.assertEqual(r["content"], "import Mathlib\ntheorem foo : 1 = 1 := rfl\nopen Nat\ntheorem bar : succ 0 = 1 := rfl\n")
        r = self.run_tool("normalize", content="import Mathlib\nnamespace MyNS\nscoped infix:65 \" ⊹ \" => HAdd.hAdd\nend MyNS\n\nopen MyNS\n\ndef x : Nat := (1 ⊹ 2) + 3",
                          normalizations=["expand_scoped_notations"])
        self.assertIn("def x : Nat := (HAdd.hAdd 1 2) + 3", r["content"])

    def test_merge_matches_axle_demo(self):
        r = self.run_tool("merge", documents=[
            "import Mathlib\n\nopen Lean\n\ntheorem D : (1 = 1 ∧ 2 = 2) ∧ True := rfl\ntheorem A : 2 = 2 := rfl\n\ntheorem B : 1 = 1 := rfl\ntheorem C2 : 1 = 1 ∧ 2 = 2 := ⟨B, A⟩\n",
            "import Mathlib\n\nopen Lean.Elab\nset_option maxHeartbeats 200000\n\ntheorem A : 4 = 4 := rfl\ntheorem B : 1 = 1 := rfl\ntheorem C1 : 1 = 1 ∧ 2 = 2 := ⟨B, A⟩\ntheorem D : (1 = 1 ∧ 2 = 2) ∧ True := ⟨C1, trivial⟩\n"])
        c = r["content"]
        self.assertIn("theorem A_1 : 4 = 4 := rfl", c)
        self.assertIn("theorem D : (1 = 1 ∧ 2 = 2) ∧ True := ⟨C2, trivial⟩", c)
        self.assertNotIn("theorem C1", c)
        self.assertEqual(r["lean_messages"]["errors"], [])
        self.assertLess(c.index("theorem C2"), c.index("theorem D"))

    # -- repair / simplify / disprove -------------------------------------------------------------

    def test_repair_proofs(self):
        r = self.run_tool("repair_proofs", content="set_option fake_option true in\ntheorem foo : 1 = 1 := by rfl\n"
                                                   "theorem incomplete (n : Nat) : n + 0 = n ∧ n = n := by\n  constructor\n"
                                                   "theorem one_liner : True ∧ True := by constructor\ntheorem extra : 1 = 1 := by\n  rfl\n  simp\n"
                                                   "theorem check_prime : Nat.Prime 7 := by\n  native_decide",
                          repairs=["remove_unknown_options", "insert_sorries", "remove_extraneous_tactics", "replace_unsafe_tactics"])
        c = r["content"]
        self.assertNotIn("fake_option", c)
        self.assertIn("  constructor\n  all_goals sorry", c)
        self.assertIn("by constructor; all_goals sorry", c)  # AXLE docs
        self.assertIn("theorem extra : 1 = 1 := by\n  rfl\n", c)
        self.assertIn("decide +kernel", c)
        self.assertEqual(r["lean_messages"]["errors"], [])
        self.assertEqual(r["repair_stats"]["insert_sorries"], 2)
        r = self.run_tool("repair_proofs", content="theorem simple_eq : 1 + 1 = 2 := by\n  sorry", repairs=["apply_terminal_tactics"])
        self.assertIn("by\n  grind", r["content"])
        self.assertTrue(r["okay"])

    def test_simplify_theorems_matches_axle_docs(self):
        r = self.run_tool("simplify_theorems", content="import Mathlib\n\ntheorem foo (a b : Nat) :\n    a ≤ a + b := by\n"
                                                       "  have h : a + 0 ≤ a + b := by\n    apply Nat.add_le_add_left ;\n    exact Nat.zero_le _\n  simp\n"
                                                       "theorem bar : 1 = 1 := by rfl <;> rfl\ntheorem triv (arg : ℕ) : True := trivial")
        c = r["content"]
        self.assertIn("theorem foo (a b : Nat) :\n    a ≤ a + b := by\n  simp", c)
        self.assertIn("theorem bar : 1 = 1 := by rfl\n", c)
        self.assertIn("theorem triv (_ : ℕ) : True := trivial", c)
        self.assertEqual(r["lean_messages"]["errors"], [])

    def test_disprove_matches_axle_example(self):
        r = self.run_tool("disprove", content="import Mathlib\ntheorem solid_fact : 1 = 1 := rfl\ntheorem bold_claim : 2 = 3 := sorry")
        self.assertEqual(r["disproved_theorems"], ["bold_claim"])
        self.assertEqual(r["negated"], {"solid_fact": "¬1 = 1", "bold_claim": "¬2 = 3"})  # AXLE
        self.assertEqual(r["results"]["solid_fact"], "Disprove: failed to prove negation.")  # AXLE
        self.assertTrue(r["results"]["bold_claim"].startswith("Disprove: goal is false! Proof of negation by plausible.\n\n"))  # AXLE
        self.assertIn("Found a counter-example!", r["results"]["bold_claim"])


if __name__ == "__main__":
    unittest.main()
