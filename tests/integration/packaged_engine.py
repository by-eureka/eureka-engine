"""Verify Mathlib over HTTP using the candidate image built by the release workflow."""
import json
import os
import shlex
import subprocess
import unittest
from urllib.request import Request, urlopen
from uuid import uuid4

from tests.integration.core_gateway import MODULE_HEADER, MODULE_PROBE, ROOT, gateway_process
from tests.integration.plausible import MUTUAL_SAMPLE_SOURCE, assert_mutual_sample_outcomes


class PackagedEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = os.environ["EUREKA_ENGINE_ENVIRONMENT"]
        image = os.environ["EUREKA_ENGINE_IMAGE"]
        cls.image_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                                               text=True).strip()
        catalog = json.loads((ROOT / "environments.json").read_text())
        environment = next(row for row in catalog["environments"] if row["name"] == cls.name)
        cls.imports = environment["imports"]
        cls.environment = dict(environment, image=image, warm=0)
        cls.worker_label = f"eureka-engine.packaged-test={uuid4().hex}"
        settings = {"WORKER_BACKEND": "docker", "RECYCLE_WORKERS": "never",
                    "WORKER_DOCKER_ARGS": f"--label {cls.worker_label}"}
        cls.base = cls.enterClassContext(gateway_process(cls.environment, settings))

    def run_tool(self, tool, *, base=None, **args):
        body = dict(environment=self.name, **args)
        req = Request(f"{base or self.base}/api/v1/{tool}", data=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=360) as response:
            result = json.load(response)
        self.assertRegex(self.image_id, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(result["info"]["environment"], self.name)
        self.assertEqual(result["info"]["_executor_docker_image_id"], self.image_id)
        return result

    def test_mathlib_proof_states_include_all_branches_and_the_last_comment(self):
        source = (f"{self.imports}\ntheorem states (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 ∧ True := by\n"
                  "  constructor\n  all_goals\n    skip\n    first | ring | trivial -- both goals close\n"
                  "def next := (7 : ℤ)\n")
        result = self.run_tool("extract_proof_states", content=source, ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertFalse(result["truncated"], result)
        first_line = len(self.imports.splitlines()) + 1
        states = {row["line"]: row["proof_state"] for row in result["proof_states"]}
        self.assertEqual(set(states), set(range(first_line, first_line + 5)), result)
        self.assertIn("case left", states[first_line + 3])
        self.assertIn("⊢ True", states[first_line + 3])
        self.assertEqual(states[first_line + 4], "no goals")

    def test_mathlib_proof_states_show_the_outer_goal_at_eof(self):
        source = (f"{self.imports}\ntheorem pending : False → False := by\n"
                  "  have h : True := by\n    trivial")
        tactic_line = source.count("\n") + 1
        tactic = {"line": tactic_line, "proof_state": "no goals"}
        empty_line = {"line": tactic_line + 1, "proof_state": "h : True\n⊢ False → False"}
        for ending, expected in (("", [tactic]), ("\n", [tactic, empty_line])):
            with self.subTest(ending=ending):
                content = source + ending
                result = self.run_tool("extract_proof_states", content=content, ignore_imports=False)
                errors = result["lean_messages"]["errors"]
                self.assertTrue(any("unsolved goals" in message for message in errors), result)
                self.assertFalse(result["truncated"], result)
                self.assertEqual(result["content"], content)
                self.assertEqual(result["proof_states"][-len(expected):], expected, result)

    def test_mathlib_proof_states_map_a_proof_after_header_substitution(self):
        body = "theorem square_shift (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := by\n  ring\n"
        source = "/- License -/\nimport Init\n\n" + body
        result = self.run_tool("extract_proof_states", content=source)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertFalse(result["truncated"], result)
        first_line = len(self.imports.splitlines()) + 1
        self.assertEqual(result["source_map"], {
            "input": {"line": 4, "column": 0},
            "content": {"line": first_line, "column": 0},
        }, result)
        self.assertEqual(result["content"], self.imports + "\n" + body)
        self.assertEqual([row["line"] for row in result["proof_states"]], list(range(first_line, first_line + 3)))
        self.assertIn("x : ℤ", result["proof_states"][0]["proof_state"])
        self.assertEqual(result["proof_states"][-1]["proof_state"], "no goals")

    def test_packaged_async_proof_states_keep_crlf_source(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in contract["additional_cases"]
                 if row["name"] == "read nested goals with asynchronous elaboration")
        content = case["args"]["content"].replace("\n", "\r\n")
        result = self.run_tool(case["tool"], content=content, ignore_imports=False)
        self.assertEqual(result["content"], content)
        for field, expected in case["expected"].items():
            self.assertEqual(result[field], expected, field)
        self.assertTrue(any(case["leanError"] in message for message in result["lean_messages"]["errors"]), result)

    def test_packaged_proof_states_keep_comment_lines(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in contract["additional_cases"]
                 if row["name"] == "keep proof states across comments and blank lines")
        result = self.run_tool(case["tool"], **case["args"])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["content"], case["args"]["content"])
        for field, expected in case["expected"].items():
            self.assertEqual(result[field], expected, field)

    def test_packaged_simplification_preserves_proof_layout(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "simplify unused tactics without changing proof layout")
        for ending in ("\n", "\r\n"):
            with self.subTest(ending=repr(ending)):
                args = dict(case["args"], content=case["args"]["content"].replace("\n", ending))
                result = self.run_tool(case["tool"], **args)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["content"], case["expected"]["content"].replace("\n", ending))
                self.assertEqual(result["simplification_stats"]["remove_unused_tactics"],
                                 case["expected"]["simplification_stats"]["remove_unused_tactics"])
                candidate = result["content"] + case["consumer"] + ending
                verdict = self.run_tool("verify_proof", content=candidate,
                                        formal_statement=case["formal_statement"], ignore_imports=False)
                self.assertIs(verdict["okay"], True, verdict)
                self.assertEqual(verdict["failed_declarations"], [])

    def test_packaged_check_reports_shared_and_remaining_goals(self):
        contracts = ROOT / "tests/contracts"
        tools = json.loads((contracts / "tool-results.json").read_text())["additional_cases"]
        proofs = json.loads((contracts / "proof-results.json").read_text())
        shared, = (row for row in tools if row["name"] == "check reports every goal at a shared sorry")
        remaining, = (row for row in proofs if row["name"] == "unfinished proof reports only the remaining goal")

        for case, okay, failed, infos in (
            (shared, True, shared["expected"]["failed_declarations"], shared["expected"]["tool_messages"]["infos"]),
            (remaining, False, remaining["failed_declarations"], remaining["tool_infos"]),
        ):
            with self.subTest(case=case["name"]):
                result = self.run_tool("check", **dict(case["args"], ignore_imports=False))
                self.assertIs(result["okay"], okay, result)
                self.assertEqual(result["failed_declarations"], failed, result)
                self.assertEqual(bool(result["lean_messages"]["errors"]), not okay, result)
                self.assertEqual(result["tool_messages"]["infos"], infos, result)

    def test_mathlib_verification_from_the_candidate_image(self):
        declaration = self.imports + "\ntheorem square_shift (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := "
        formal = declaration + "by sorry"
        settings = {"WORKER_BACKEND": "docker", "RECYCLE_WORKERS": "always"}
        with gateway_process(self.environment, settings) as base:
            with urlopen(base + "/v1/environments", timeout=10) as response:
                self.assertEqual([row["name"] for row in json.load(response)], [self.name])
            for proof, okay, failed in [("by ring", True, []), ("by sorry", False, ["square_shift"])]:
                with self.subTest(proof=proof):
                    result = self.run_tool("verify_proof", base=base, formal_statement=formal,
                                           content=declaration + proof)
                    self.assertIs(result.get("okay"), okay, result)
                    self.assertEqual(result["failed_declarations"], failed)

    def test_mathlib_verification_preserves_structure_defaults(self):
        structure = f"{self.imports}\nstructure Settings where\n  size : ℕ\n  count : ℕ := 0\n"
        theorem = "theorem keeps (n : ℤ) : (n + 1) ^ 2 = n ^ 2 + 2 * n + 1 := by "
        formal = structure + theorem + "sorry\n"
        for value, okay in [("size * 0", True), ("size", False)]:
            with self.subTest(default=value):
                candidate = structure.replace(":= 0", f":= {value}") + theorem + "ring\n"
                result = self.run_tool("verify_proof", content=candidate, formal_statement=formal)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertIs(result["okay"], okay, result)
                self.assertEqual(result["failed_declarations"], [] if okay else ["Settings"])
                self.assertEqual(result["tool_messages"]["errors"], [] if okay else [
                    "Definition 'Settings' does not match expected signature: default value for field 'count' has changed"
                ])

    def test_reused_mathlib_worker_keeps_request_declarations_local(self):
        cases = (
            (True, self.imports, "Nat", "37"),
            (False, "import Mathlib.Data.Nat.Basic", "Bool", "true"),
            (True, self.imports, "String", '"second request"'),
        )
        for ignore_imports, imports, type_name, value in cases:
            with self.subTest(ignore_imports=ignore_imports, type_name=type_name):
                source = (f"{imports}\ndef eurekaWarmValue : {type_name} := {value}\n"
                          f"theorem eurekaWarmProof : eurekaWarmValue = {value} := rfl\n")
                result = self.run_tool("check", content=source, ignore_imports=ignore_imports)
                self.assertIs(result["okay"], True, result)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["failed_declarations"], [], result)
                with urlopen(self.base + "/v1/status", timeout=10) as response:
                    pool = json.load(response)["environments"][self.name]
                self.assertEqual(pool["warm"], 1, pool)
        containers = subprocess.check_output(["docker", "ps", "-q", "--filter", f"label={self.worker_label}"],
                                             text=True, timeout=10).splitlines()
        self.assertEqual(len(containers), 1, containers)
        labels = subprocess.check_output(["docker", "inspect", "--format", "{{json .Config.Labels}}", containers[0]],
                                         text=True, timeout=10)
        self.assertEqual(json.loads(labels).get("eureka-engine.checkout"), str(ROOT.resolve()))

    @unittest.skipUnless(os.environ.get("COMPARATOR_TEMPLATE") and os.environ.get("COMPARATOR_PACKAGES"),
                         "the host Comparator template and packages are not configured")
    def test_mathlib_proof_verdicts_from_bundled_comparator(self):
        settings = {
            "WORKER_BACKEND": "docker",
            "COMPARATOR_TEMPLATE": os.environ["COMPARATOR_TEMPLATE"],
            "COMPARATOR_PACKAGES": os.environ["COMPARATOR_PACKAGES"],
            "COMPARATOR_TIMEOUT": "180",
            **{key: os.environ[key] for key in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ},
        }
        statement = self.imports + "\ntheorem checkedByComparator : True := "
        definition = self.imports + "\ndef completedValue : Nat := "
        definition_hole = definition + "sorry\n"
        multiline = ('/- α header comment -/\n' + self.imports + '\n'
                     'def copiedText : String := "alpha\nimport expected content\nomega"\n'
                     'theorem staysExact : copiedText = "alpha\\nimport expected content\\nomega" := ')
        cases = (
            ("complete theorem", statement + "sorry\n", statement + "trivial\n", "accepted"),
            ("theorem with a placeholder", statement + "sorry\n", statement + "sorry\n", "rejected"),
            ("complete definition", definition_hole, definition + "7\n", "accepted"),
            ("definition with a changed type", definition_hole,
             self.imports + "\ndef completedValue : Bool := true\n", "rejected"),
            ("definition with a placeholder", definition_hole, definition_hole, "rejected"),
            ("multiline string with an import-like line", multiline + "sorry\n", multiline + "rfl\n", "accepted"),
            ("changed multiline string with an import-like line", multiline + "sorry\n",
             multiline.replace("\nimport expected content\n", "\nimport changed content\n") + "rfl\n", "rejected"),
        )
        with gateway_process(self.environment, settings) as base:
            for label, formal, candidate, verdict in cases:
                with self.subTest(case=label):
                    result = self.run_tool("verify_proof", base=base, formal_statement=formal,
                                           content=candidate, use_comparator=True)
                    self.assertNotIn("_formal_declarations", result)
                    self.assertEqual(result["comparator"]["verdict"], verdict, result["comparator"]["report"])
                    self.assertIs(result["comparator"]["okay"], verdict == "accepted")
                    self.assertIs(result["okay"], verdict == "accepted")

            catalog = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
            names = ("verification matches repeated generated theorems after written proof repairs",
                     "verification matches repeated generated opaque definitions after filling their values")
            for name in names:
                with self.subTest(case=name):
                    case, = (row for row in catalog if row["name"] == name)
                    args = {field: source.replace("import Init", self.imports, 1)
                            for field, source in case["args"].items()}
                    checked = self.run_tool("verify_proof", base=base, **args)
                    self.assertIs(checked["okay"], True, checked)
                    judged = self.run_tool("verify_proof", base=base, use_comparator=True, **args)
                    self.assertIs(judged["okay"], False, judged)
                    self.assertEqual(judged["comparator"]["verdict"], "error")
                    self.assertIn("Macro-scoped declarations require separate challenge and solution names",
                                  judged["comparator"]["report"])
                    self.assertNotIn("_formal_declarations", judged)

        source = (self.imports + "\ntheorem shift_zero (f : α → ℤ) (x : α) : "
                  "f x + 0 = f x := by ring")
        for overrides, okay in [({}, False), ({"autoImplicit": True}, True)]:
            with self.subTest(overrides=overrides):
                result = self.run_tool("check", content=source, mathlib_options=True, global_options=overrides)
                self.assertIs(result["okay"], okay, result)
                self.assertEqual(result["failed_declarations"], [] if okay else ["shift_zero"])
                self.assertEqual(bool(result["lean_messages"]["errors"]), not okay)

    def test_plausible_distinguishes_a_witness_from_a_setup_error(self):
        source = (f"{self.imports}\nopaque «Found a counter-example!» : Type := Unit\n"
                  "theorem certain (_ : «Found a counter-example!») : True := trivial\n"
                  "theorem impossible (x : Unit) : x ≠ x := sorry\n")
        result = self.run_tool("disprove", content=source, terminal_tactics=[], ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["disproof_outcomes"], {"certain": "inconclusive", "impossible": "counterexample"})
        self.assertEqual(result["disproved_theorems"], ["impossible"])
        self.assertIn("Found a counter-example!\nx := ()", result["results"]["impossible"])

    def test_packaged_plausible_keeps_mutual_disproofs_in_scope(self):
        source = MUTUAL_SAMPLE_SOURCE.replace("import Plausible", self.imports, 1)
        result = self.run_tool("disprove", content=source, terminal_tactics=[], ignore_imports=False)
        assert_mutual_sample_outcomes(self, result)

    def test_strict_mathlib_import_from_the_candidate_image(self):
        source = ("import Mathlib.Tactic.Ring\n"
                  "theorem strict_square (x : Int) : (x + 1)^2 = x^2 + 2*x + 1 := by ring\n")
        verified = self.run_tool("verify_proof", formal_statement=source.replace("by ring", "sorry"),
                                 content=source, ignore_imports=False)
        self.assertIs(verified["okay"], True, verified)
        self.assertEqual(verified["failed_declarations"], [])
        self.assertEqual(verified["content"], source)

    def test_mathlib_verifier_checks_macro_generated_declarations(self):
        rows = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        cases = {row["name"]: row for row in rows}
        for name in ("omitted macro-generated theorem fails verification",
                     "unfinished macro-generated proof fails verification",
                     "generated theorem verifies without the parser helper",
                     "negation of a macro-generated theorem verifies",
                     "unfinished generated theorem in a mixed mutual block fails verification",
                     "verification reports stable selectors for unfinished generated proofs",
                     "verification matches repeated generated theorems after written proof repairs",
                     "verification matches repeated generated opaque definitions after filling their values",
                     "verification accepts reordered macro-generated structures and their proofs",
                     "verification rejects a changed field in reordered macro-generated structures"):
            with self.subTest(case=name):
                case = cases[name]
                args = dict(case["args"], ignore_imports=False)
                for field in ("formal_statement", "content"):
                    args[field] = args[field].replace("import Init", self.imports, 1)
                result = self.run_tool("verify_proof", **args)
                self.assertIn("lean_messages", result, result)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertIs(result["okay"], case["okay"], result)
                self.assertEqual(result["failed_declarations"], case["failed_declarations"])
                if "tool_errors" in case:
                    self.assertEqual(result["tool_messages"]["errors"], case["tool_errors"])
                if "negation" in case:
                    self.assertEqual(result["negation"], case["negation"])

    def test_mathlib_verifier_skips_permitted_macro_generated_lemmas(self):
        contract = ROOT / "tests/contracts/tool-results.json"
        cases = json.loads(contract.read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "verification skips a permitted macro-generated proof")
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                args = dict(case["args"], ignore_imports=ignore_imports)
                for field in ("formal_statement", "content"):
                    args[field] = args[field].replace("import Init", self.imports, 1)
                args["content"] = args["content"].replace("theorem $", "lemma $")
                result = self.run_tool("verify_proof", **args)
                self.assertIs(result["okay"], True, result)
                self.assertEqual(result["failed_declarations"], [], result)
                self.assertEqual(result["lean_messages"]["errors"], [], result)

    def test_mathlib_verifies_reformatted_hygienic_types(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "verify reformatted generated types, constructors, and projections")
        args = dict(case["args"])
        for field in ("formal_statement", "content"):
            args[field] = args[field].replace("import Init", self.imports, 1)
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool("verify_proof", ignore_imports=ignore_imports, **args)
                self.assertEqual({key: result[key] for key in case["expected"]}, case["expected"], result)

    def test_mathlib_permits_one_named_hygienic_proof(self):
        contract = ROOT / "tests/contracts"
        tools = json.loads((contract / "tool-results.json").read_text())
        proofs = json.loads((contract / "proof-results.json").read_text())
        allowed = next(row for row in tools["additional_cases"]
                       if row["name"] == "permit one hygienic proof by its public name")
        rejected = next(row for row in proofs
                        if row["name"] == "reject the unpermitted hygienic proof from another invocation")
        expected_failure = {field: rejected[field] for field in ("okay", "failed_declarations")}
        for case, expected in ((allowed, allowed["expected"]), (rejected, expected_failure)):
            args = dict(case["args"])
            for field in ("formal_statement", "content"):
                args[field] = args[field].replace("import Init", self.imports, 1)
            for ignore_imports in (True, False):
                with self.subTest(case=case["name"], ignore_imports=ignore_imports):
                    result = self.run_tool("verify_proof", ignore_imports=ignore_imports, **args)
                    self.assertEqual({field: result[field] for field in expected}, expected, result)
                    self.assertEqual(result["lean_messages"]["errors"], [])

    def test_mathlib_full_file_check_reports_macro_generated_declarations(self):
        contract = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        cases = [case for case in contract if case["name"].startswith("full-file check reports")]
        self.assertEqual(len(cases), 2)
        for case in cases:
            with self.subTest(case=case["name"]):
                source = case["args"]["content"].replace("import Init", self.imports, 1)
                result = self.run_tool("check", content=source, ignore_imports=False)
                self.assertIs(result["okay"], case["okay"], result)
                self.assertEqual(result["failed_declarations"], case["failed_declarations"], result)
                self.assertEqual(not result["lean_messages"]["errors"], case["okay"], result)

    def test_mathlib_check_selects_macro_generated_lemmas(self):
        contract = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        cases = [case for case in contract if case["name"].startswith("selected check ")]
        self.assertEqual(len(cases), 3)
        for case in cases:
            for ignore_imports in (True, False):
                with self.subTest(case=case["name"], ignore_imports=ignore_imports):
                    args = dict(case["args"], ignore_imports=ignore_imports)
                    args["content"] = (args["content"].replace("import Init", self.imports, 1)
                                       .replace("theorem $", "lemma $"))
                    result = self.run_tool("check", **args)
                    self.assertIs(result["okay"], case["okay"], result)
                    self.assertEqual(result["failed_declarations"], case["failed_declarations"], result)
                    self.assertEqual(not result["lean_messages"]["errors"], case["okay"], result)

    def test_mathlib_extraction_replays_a_macro_generated_lemma(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "extract a theorem emitted by a command macro")
        source = (case["args"]["content"].replace("import Init", self.imports, 1)
                  .replace("theorem $result", "lemma $result"))
        result = self.run_tool("extract_theorems", content=source, ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        document = result["documents"][case["document"]]
        self.assertEqual(document["kind"], "theorem", document)
        self.assertIn("proven : witness = 2", document["signature"], document)
        self.assertIn("makeClaim proven", document["content"], document)
        self.assertNotIn("def unused", document["content"], document)
        check = self.run_tool("check", content=document["content"] + "\n" + case["consumer"], ignore_imports=False)
        self.assertIs(check["okay"], True, check)
        self.assertEqual(check["failed_declarations"], [], check)

    def test_mathlib_disproof_selects_a_macro_generated_theorem(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "disproof selects one theorem emitted by a command macro")
        args = dict(case["args"], ignore_imports=False)
        source = args.pop("content").replace("import Init", self.imports, 1)
        for keyword in ("theorem", "lemma"):
            with self.subTest(keyword=keyword):
                content = source.replace("theorem $first", f"{keyword} $first", 1)
                result = self.run_tool("disprove", content=content, **args)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["disproved_theorems"], case["expected"]["disproved_theorems"], result)
                self.assertEqual(result["negated"], case["expected"]["negated"], result)
                self.assertEqual(result["disproof_outcomes"], {"Trials.disputed": "counterexample"}, result)
                self.assertEqual(list(result["results"]), ["Trials.disputed"], result)
                self.assertIn("Found a counter-example!", result["results"]["Trials.disputed"])

    def test_mathlib_uses_the_public_name_for_hygienic_disproofs(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "disproof uses the public name of a hygienic theorem")
        args = case["args"]
        source = args["content"].replace("import Init", self.imports, 1)
        for ignore_imports in (True, False):
            checked = self.run_tool("check", content=source, ignore_imports=ignore_imports)
            self.assertEqual(checked["failed_declarations"], ["hidden", *args["names"]], checked)
            for selection in ({"names": args["names"]}, {"indices": [-1]}):
                with self.subTest(ignore_imports=ignore_imports, selection=selection):
                    result = self.run_tool("disprove", content=source, ignore_imports=ignore_imports,
                                           terminal_tactics=args["terminal_tactics"], **selection)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["disproved_theorems"], args["names"], result)
                    self.assertEqual(result["negated"], case["expected"]["negated"], result)
                    self.assertEqual(list(result["results"]), args["names"], result)
                    self.assertEqual(list(result["disproof_outcomes"]), args["names"], result)

    def test_mathlib_verifier_preserves_public_module_exports(self):
        source = ("module\npublic import Mathlib.Tactic.Ring\n"
                  "public theorem square_shift (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := by ring\n")
        formal = source.replace("by ring", "sorry")
        for spelling, exported in [("public theorem", True), ("theorem", False)]:
            with self.subTest(spelling=spelling):
                verified = self.run_tool("verify_proof", formal_statement=formal,
                                         content=source.replace("public theorem", spelling), ignore_imports=False)
                self.assertEqual(verified["lean_messages"]["errors"], [], verified)
                self.assertIs(verified["okay"], exported, verified)
                self.assertEqual(verified["failed_declarations"], [] if exported else ["square_shift"])
                self.assertEqual(verified["tool_messages"]["errors"], [] if exported else [
                    "Visibility mismatch for 'square_shift': candidate declaration is private but expected public",
                ])

    def test_option_repair_preserves_unselected_mathlib_declarations(self):
        first = "def chosen (x : ℤ) := (x + 1)^2\n"
        second = "def neighbor (x : ℤ) := x^2 + 2*x + 1\n"
        pending = "def neighbor (x : ℤ) := set_option eurekaUnknownNeighbor true in x^2 + 2*x + 1\n"
        source = f"{self.imports}\nset_option eurekaUnknownWrapper true in\n" + first + pending
        args = dict(ignore_imports=False, repairs=["remove_unknown_options"], theorems_only=False)
        staged = self.run_tool("repair_proofs", content=source, names=["chosen"], **args)
        self.assertIs(staged["okay"], False, staged)
        self.assertEqual(staged["content"], f"{self.imports}\n" + first + pending)
        self.assertEqual(staged["repair_stats"]["remove_unknown_options"], 1)
        completed = self.run_tool("repair_proofs", content=staged["content"], indices=[1], **args)
        self.assertIs(completed["okay"], True, completed)
        self.assertEqual(completed["content"], f"{self.imports}\n" + first + second)
        self.assertEqual(completed["repair_stats"]["remove_unknown_options"], 1)
        proof = "\nexample (x : ℤ) : chosen x = neighbor x := by unfold chosen neighbor; ring\n"
        checked = self.run_tool("check", content=completed["content"] + proof, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [], checked)

    def test_mathlib_erases_a_written_macro_proof(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "erase a proof written as a command macro argument")
        args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool("theorem2sorry", ignore_imports=ignore_imports, **args)
                self.assertEqual(result["tool_messages"]["errors"], [])
                self.assertEqual(result["tool_messages"]["warnings"], [])
                self.assertIn(case["contains"], result["content"])
                check = self.run_tool("check", content=result["content"] + "\n" + case["consumer"],
                                      ignore_imports=ignore_imports)
                self.assertIs(check["okay"], True, check)
                self.assertEqual(check["failed_declarations"], case["unfinished"])

    def test_mathlib_erases_a_written_macro_have(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "erase a written have in a generated theorem")
        args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool(case["tool"], ignore_imports=ignore_imports, **args)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["tool_messages"]["warnings"], [], result)
                self.assertIn(case["contains"], result["content"])
                check = self.run_tool("check", content=result["content"] + "\n" + case["consumer"],
                                      ignore_imports=ignore_imports)
                self.assertTrue(check["okay"], check)
                self.assertEqual(check["failed_declarations"], case["unfinished"])
                repaired = self.run_tool("repair_proofs", content=result["content"], names=args["names"],
                                         repairs=["apply_terminal_tactics"],
                                         terminal_tactics=case["repair"]["terminal_tactics"],
                                         ignore_imports=ignore_imports)
                self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], case["repair"]["applied"])
                verdict = self.run_tool("verify_proof", content=repaired["content"], formal_statement=args["content"],
                                        ignore_imports=ignore_imports)
                self.assertTrue(verdict["okay"], verdict)
                self.assertEqual(verdict["failed_declarations"], [])

    def test_mathlib_lifts_written_macro_proof_goals(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        for name in ("lift a written have from a generated theorem",
                     "lift a written placeholder from a generated theorem"):
            case = next(row for row in contract["additional_cases"] if row["name"] == name)
            args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
            for ignore_imports in (True, False):
                with self.subTest(name=name, ignore_imports=ignore_imports):
                    result = self.run_tool(case["tool"], ignore_imports=ignore_imports, **args)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["warnings"], [], result)
                    self.assertEqual(result["lemma_names"], case["expected"]["lemma_names"])
                    self.assertIn(case["contains"], result["content"])
                    candidate = result["content"] + "\n" + case["consumer"]
                    checked = self.run_tool("check", content=candidate, ignore_imports=ignore_imports)
                    self.assertTrue(checked["okay"], checked)
                    self.assertEqual(checked["failed_declarations"], case.get("unfinished", []))
                    if case.get("unfinished"):
                        repaired = self.run_tool("repair_proofs", content=candidate,
                                                 names=result["lemma_names"], repairs=["apply_terminal_tactics"],
                                                 terminal_tactics=["rfl"], ignore_imports=ignore_imports)
                        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1, repaired)
                        candidate = repaired["content"]
                    verified = self.run_tool("verify_proof", content=candidate,
                                             formal_statement=args["content"], ignore_imports=ignore_imports)
                    self.assertTrue(verified["okay"], verified)
                    self.assertEqual(verified["failed_declarations"], [])

    def test_mathlib_simplifies_a_written_macro_proof(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "simplify the selected written proof of a generated theorem")
        args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool(case["tool"], ignore_imports=ignore_imports, **args)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["simplification_stats"]["remove_unused_haves"], 1)
                self.assertIn("have spare : True := True.intro", result["content"])
                self.assertIn(case["contains"], result["content"])
                verified = self.run_tool("verify_proof", content=result["content"] + "\n" + case["consumer"],
                                         formal_statement=args["content"], ignore_imports=ignore_imports)
                self.assertTrue(verified["okay"], verified)
                self.assertEqual(verified["failed_declarations"], [])

    def test_mathlib_repairs_extra_tactics_written_in_a_macro(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "remove an extra tactic from a generated theorem's written proof")
        args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
        statement = case["formal_statement"].replace("import Init", self.imports, 1)
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool(case["tool"], ignore_imports=ignore_imports, **args)
                self.assertTrue(result["okay"], result)
                self.assertEqual(result["repair_stats"]["remove_extraneous_tactics"], 1)
                self.assertIn(case["contains"], result["content"])
                verified = self.run_tool("verify_proof", content=result["content"] + "\n" + case["consumer"],
                                         formal_statement=statement, ignore_imports=ignore_imports)
                self.assertTrue(verified["okay"], verified)
                self.assertEqual(verified["failed_declarations"], [])

    def test_mathlib_completes_a_placeholder_inserted_in_a_macro(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {case["name"]: case for case in contract["additional_cases"]}
        for name in (
            "insert and complete a placeholder in a generated theorem's written proof",
            "repair a generated proof whose name extends a complete sibling",
        ):
            case = cases[name]
            args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
            statement = case["formal_statement"].replace("import Init", self.imports, 1)
            insertion = dict(args, repairs=["insert_sorries"])
            for ignore_imports in (True, False):
                with self.subTest(case=name, ignore_imports=ignore_imports):
                    staged = self.run_tool(case["tool"], ignore_imports=ignore_imports, **insertion)
                    self.assertTrue(staged["okay"], staged)
                    self.assertEqual(staged["repair_stats"]["insert_sorries"], 1)
                    self.assertIn(case["contains"].replace("skip; trivial", "skip; sorry"), staged["content"])
                    rejected = self.run_tool("verify_proof", content=staged["content"], formal_statement=statement,
                                             ignore_imports=ignore_imports)
                    self.assertFalse(rejected["okay"], rejected)
                    self.assertEqual(rejected["failed_declarations"], args["names"])
                    finished = self.run_tool("repair_proofs", content=staged["content"], names=args["names"],
                                             repairs=["apply_terminal_tactics"], terminal_tactics=["trivial"],
                                             ignore_imports=ignore_imports)
                    self.assertEqual(finished["repair_stats"]["apply_terminal_tactics"], 1, finished)
                    self.assertIn(case["contains"], finished["content"])
                    verified = self.run_tool("verify_proof", content=finished["content"] + "\n" + case["consumer"],
                                             formal_statement=statement, ignore_imports=ignore_imports)
                    self.assertTrue(verified["okay"], verified)
                    self.assertEqual(verified["failed_declarations"], [])

    def test_packaged_erasure_keeps_an_inferred_where_helper(self):
        source = (f"{self.imports}\nnamespace Erasure\n"
                  "def square (n : _) := helper (Int.ofNat n)\n"
                  "where helper x := (x + 1)^2\nend Erasure\n")
        result = self.run_tool("theorem2sorry", content=source, ignore_imports=False, theorems_only=False,
                               names=["Erasure.square"])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["tool_messages"]["warnings"], [], result)
        self.assertEqual(result["content"].count(":= sorry"), 1)
        proof = ("\nexample : Nat → ℤ := Erasure.square\n"
                 "example (x : ℤ) : Erasure.square.helper x = x^2 + 2*x + 1 := by\n"
                 "  unfold Erasure.square.helper\n  ring\n")
        checked = self.run_tool("check", content=result["content"] + proof, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], ["Erasure.square"])

    def test_packaged_erasure_keeps_section_parameters_alongside_where_helpers(self):
        source = (f"{self.imports}\nnamespace SectionErasure\nsection\n"
                  "variable (x : ℤ)\ndef square : ℤ := helper x\n"
                  "where helper (y : ℤ) : ℤ := (y + 1)^2\nend\nend SectionErasure\n")
        erased = self.run_tool("theorem2sorry", content=source, ignore_imports=False, theorems_only=False,
                               names=["SectionErasure.square"])
        self.assertEqual(erased["lean_messages"]["errors"], [], erased)
        self.assertEqual(erased["tool_messages"]["warnings"], [], erased)
        self.assertNotIn(":= helper x", erased["content"])
        proof = ("\nexample : ℤ → ℤ := SectionErasure.square\n"
                 "example (y : ℤ) : SectionErasure.square.helper y = y^2 + 2*y + 1 := by\n"
                 "  unfold SectionErasure.square.helper\n  ring\n")
        checked = self.run_tool("check", content=erased["content"] + proof, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], ["SectionErasure.square"])

    def test_packaged_erasure_preserves_universe_parameter_order(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "erase a definition while preserving universe parameter order")
        args = case["args"].copy()
        args["content"] = args["content"].replace("import Init", self.imports, 1)
        erased = self.run_tool(case["tool"], **args, ignore_imports=False)
        self.assertEqual(erased["lean_messages"]["errors"], [], erased)
        self.assertEqual(erased["tool_messages"]["warnings"], [], erased)
        self.assertIn(case["contains"], erased["content"])
        checked = self.run_tool("check", content=erased["content"] + "\n" + case["consumer"],
                                ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], ["UniverseErasure.answer"])

    def test_repair_selects_a_reported_mathlib_instance_name(self):
        statement = "(x + 1)^2 = x^2 + 2*x + 1"
        source = (f"{self.imports}\nnamespace PackagedSelection\n"
                  f"class Certificate (x : ℤ) where\n  proof : {statement}\n"
                  "namespace Left\ninstance (x : ℤ) : Certificate x := by\n  constructor\n  sorry\nend Left\n"
                  "namespace Right\ninstance (x : ℤ) : Certificate x := ⟨by ring⟩\nend Right\nend PackagedSelection\n")
        extracted = self.run_tool("extract_decls", content=source, ignore_imports=False)
        instances = [(name, row["line_pos"]) for name, row in extracted["documents"].items()
                     if row["kind"] == "instance"]
        left, right = [name for name, _ in sorted(instances, key=lambda item: item[1])]
        selected = self.run_tool("check", content=source, names=[left], theorems_only=False, ignore_imports=False)
        self.assertIs(selected["okay"], True, selected)
        self.assertEqual(selected["failed_declarations"], [left])
        repaired = self.run_tool("repair_proofs", content=source, names=[left], theorems_only=False,
                                 ignore_imports=False, repairs=["apply_terminal_tactics"], terminal_tactics=["ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        self.assertIn("instance (x : ℤ) : Certificate x := ⟨by ring⟩", repaired["content"])
        consumer = (f"\nexample (x : ℤ) : {statement} := ({left} x).proof\n"
                    f"example (x : ℤ) : {statement} := ({right} x).proof\n")
        checked = self.run_tool("verify_proof", content=repaired["content"] + consumer,
                                formal_statement=source, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_configured_module_from_the_candidate_image(self):
        settings = {"WORKER_BACKEND": "docker",
                    "WORKER_DOCKER_ARGS": shlex.join(["--env", f"ENGINE_IMPORTS={MODULE_HEADER}"])}
        with gateway_process(dict(self.environment, imports=MODULE_HEADER), settings) as base:
            result = self.run_tool("check", base=base, content=MODULE_PROBE)
            self.assertIs(result["okay"], True, result)
            self.assertEqual(result["lean_messages"]["errors"], [])
            self.assertEqual(result["content"], MODULE_HEADER + "\n" + MODULE_PROBE)

    def test_simplification_preserves_mathlib_definitions(self):
        source = (self.imports + "\nnamespace Packaged\ndef score : ℤ := by\n"
                  "  have h : ℤ := 7\n  first | exact h | exact 2\n"
                  "def spare : ℤ := by\n  have unused : ℤ := 99\n  exact 5\nend Packaged\n")
        result = self.run_tool("simplify_theorems", content=source, theorems_only=False,
                               simplifications=["remove_unused_haves"], ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [])
        self.assertEqual(result["simplification_stats"]["remove_unused_haves"], 1)
        proof = "example : Packaged.score ^ 2 + Packaged.spare = 54 := by norm_num [Packaged.score, Packaged.spare]"
        checked = self.run_tool("check", content=result["content"] + "\n" + proof, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_mathlib_simplification_preserves_proof_dependencies(self):
        goal = "(x + 1)^2 = x^2 + 2*x + 1"
        source = (f"{self.imports}\naxiom alternate (x : ℤ) : {goal}\n"
                  f"theorem target (x : ℤ) : {goal} := by\n"
                  f"  first\n  | have h : {goal} := by ring\n    exact h\n  | exact alternate x\n"
                  f"theorem dependent (x : ℤ) : {goal} := target x\n"
                  "theorem spare : True := by\n  have unused : Nat := 3\n  exact True.intro\n")
        result = self.run_tool("simplify_theorems", content=source, names=["target", "spare"],
                               simplifications=["remove_unused_haves"], ignore_imports=False)
        self.assertEqual(result["content"], source.replace("  have unused : Nat := 3\n", ""), result)
        self.assertEqual(result["simplification_stats"]["remove_unused_haves"], 1, result)
        verified = self.run_tool("verify_proof", content=result["content"], formal_statement=source,
                                 ignore_imports=False)
        self.assertIs(verified["okay"], True, verified)
        self.assertEqual(verified["failed_declarations"], [])

    def test_mathlib_simp_hints_preserve_comments_between_arguments(self):
        declaration = "theorem keepsTrivia (n : ℤ) : n + 0 = n := "
        source = (f"{self.imports}\nset_option linter.unusedSimpArgs true\n{declaration}by\n"
                  "  simp only [Int.mul_one /- keep α, -/\n    , Int.add_zero]\n")
        simplified = self.run_tool("simplify_theorems", content=source, ignore_imports=False,
                                   simplifications=["apply_linter_hints"])
        expected = source.replace("Int.mul_one /-", " /-").replace("    , Int.add_zero", "     Int.add_zero")
        self.assertEqual(simplified["content"], expected, simplified)
        self.assertEqual(simplified["simplification_stats"]["apply_linter_hints"], 1)
        self.assertEqual(simplified["lean_messages"]["errors"], [], simplified)
        witness = simplified["content"] + "example : (7 : ℤ) + 0 = 7 := keepsTrivia 7\n"
        verdict = self.run_tool("verify_proof", content=witness, formal_statement=source, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)

    def test_mathlib_rename_preserves_section_local_notation(self):
        source = (f"{self.imports}\nnamespace ScopedRename\nsection\n"
                  'local notation "polynomial" => (0 : ℤ)\n'
                  "def shifted (x : ℤ) := (x + 1)^2\n"
                  "def evaluate (x : ℤ) := shifted x\nend\nend ScopedRename\n")
        renamed = self.run_tool("rename", content=source, ignore_imports=False,
                                declarations={"ScopedRename.shifted": "ScopedRename.polynomial"})
        self.assertEqual(renamed["lean_messages"]["errors"], [], renamed)
        self.assertIn("def «polynomial» (x : ℤ)", renamed["content"])
        consumer = ("\nexample (x : ℤ) : ScopedRename.evaluate x = x^2 + 2*x + 1 := by\n"
                    "  unfold ScopedRename.evaluate ScopedRename.polynomial\n  ring\n")
        checked = self.run_tool("check", content=renamed["content"] + consumer, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [], checked)

    def test_mathlib_renames_a_written_macro_argument(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "rename a declaration named by a command macro")
        args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool("rename", ignore_imports=ignore_imports, **args)
                self.assertEqual(result["tool_messages"]["errors"], [])
                self.assertEqual(result["lean_messages"]["errors"], [])
                self.assertIn(case["contains"], result["content"])
                checked = self.run_tool("check", content=result["content"] + "\n" + case["consumer"],
                                        ignore_imports=ignore_imports)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], [])

    def test_mathlib_renames_through_term_local_opens(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "move an opened declaration into another namespace")
        args = dict(case["args"], content=case["args"]["content"].replace("import Init", self.imports, 1))
        renamed = self.run_tool("rename", ignore_imports=False, **args)
        self.assertEqual(renamed["tool_messages"]["errors"], [], renamed)
        self.assertEqual(renamed["lean_messages"]["errors"], [], renamed)
        self.assertIn(case["contains"], renamed["content"])
        checked = self.run_tool("check", content=renamed["content"] + "\n" + case["consumer"], ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [], checked)

    def test_mathlib_expands_aliases_and_quotes_local_notation(self):
        source = (f"{self.imports}\nnamespace NamedProof\n"
                  "def gift : ℤ × ℤ := (7, 9)\nend NamedProof\nsection\nopen NamedProof (gift)\n"
                  'local notation "NamedProof.gift" => ((42 : ℤ), (44 : ℤ))\n'
                  "def chosen := gift\nend\nopen NamedProof renaming gift → reward\n"
                  "def projected (NamedProof : Nat) := reward.snd\n")
        rewritten = self.run_tool("normalize", content=source, ignore_imports=False,
                                  normalizations=["expand_decl_names", "expand_scoped_notations", "remove_opens"])
        self.assertEqual(rewritten["lean_messages"]["errors"], [], rewritten)
        self.assertEqual(rewritten["tool_messages"]["warnings"], [], rewritten)
        self.assertEqual(rewritten["normalize_stats"], {"expand_decl_names": 2, "remove_opens": 2})
        self.assertIn("def chosen := NamedProof.«gift»", rewritten["content"])
        proof = "\nexample (x : ℤ) : (chosen.1 + projected 0) * x = 16*x := by unfold chosen projected NamedProof.gift; ring\n"
        checked = self.run_tool("check", content=rewritten["content"] + proof, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [], checked)

    def test_mathlib_normalization_keeps_local_notation_out_of_ambient_values(self):
        source = (
            f"{self.imports}\nnotation (priority := low) \"SHIFTVAL\" => (2 : ℤ)\n"
            "namespace Choice\nsection Local\n"
            "local notation (priority := high) \"SHIFTVAL\" => (7 : ℤ)\ndef selected := SHIFTVAL\n"
            "theorem shift (x : ℤ) : (x + selected)^2 = x^2 + 2*x*selected + selected^2 := by ring\n"
            "end Local\ndef ambient := SHIFTVAL\nend Choice\n"
            "namespace Independent\ndef value := (11 : ℤ)\nend Independent\n"
        )
        result = self.run_tool("normalize", content=source, ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["normalize_stats"], {"remove_sections": 2})
        self.assertIn("def Independent.value", result["content"])
        consumer = ("example : Choice.selected = 7 ∧ Choice.ambient = 2 ∧ Independent.value = 11 := ⟨rfl, rfl, rfl⟩\n"
                    "example (x : ℤ) : (x + 7)^2 = x^2 + 2*x*7 + 7^2 := Choice.shift x\n")
        verified = self.run_tool("verify_proof", content=result["content"] + consumer,
                                 formal_statement=source, ignore_imports=False)
        self.assertIs(verified["okay"], True, verified)

    def test_mathlib_normalization_rejects_a_replacement_diagnostic(self):
        source = (f"{self.imports}\nnamespace NormDiagnostics\n"
                  "theorem diagnosticWitness (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := by ring\n"
                  "#check diagnosticWitness\nend NormDiagnostics\nopen MissingNormalizeNamespace\n")
        original = self.run_tool("check", content=source, ignore_imports=False)
        errors = original["lean_messages"]["errors"]
        self.assertEqual(len(errors), 1, original)
        self.assertIn("MissingNormalizeNamespace", errors[0])
        result = self.run_tool("normalize", content=source, ignore_imports=False,
                               normalizations=["remove_sections", "remove_opens"])
        self.assertEqual(result["content"], source)
        self.assertEqual(result["lean_messages"]["errors"], errors)
        self.assertEqual(result["normalize_stats"], {})

    def test_generated_instance_name_round_trips_in_mathlib(self):
        source = (self.imports + "\nnamespace Packaged\n"
                  "instance : Inhabited (Option ℤ) := ⟨some 11⟩\nend Packaged\n")
        extracted = self.run_tool("extract_decls", content=source)
        self.assertEqual(extracted["lean_messages"]["errors"], [], extracted)
        (name,) = extracted["documents"]
        self.assertTrue(name.startswith("Packaged.inst"), name)
        document = extracted["documents"][name]
        self.assertEqual(document["kind"], "instance", document)
        self.assertIs(type(document["type_hash"]), int, document)

        selected = self.run_tool("extract_decls", content=source, names=[name], ignore_imports=False)
        self.assertEqual(selected["lean_messages"]["errors"], [], selected)
        self.assertEqual(set(selected["documents"]), {name}, selected)
        for field in ("type", "type_hash", "declaration", "external_value_dependencies"):
            self.assertEqual(selected["documents"][name][field], document[field], field)

        reader = f"\nexample : @default (Option ℤ) {name} = some 11 := rfl\n"
        checked = self.run_tool("check", content=document["content"] + reader, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_lifted_shared_have_retains_both_mathlib_proofs(self):
        source = (f"{self.imports}\ntheorem answer : (∀ x : ℤ, x = x) ∧ (∀ x : ℚ, x = x) := by\n"
                  "  constructor <;> intro x\n  all_goals\n    have h : x = x := by ring\n    exact h\n")
        lifted = self.run_tool("have2lemma", content=source, ignore_imports=False, include_have_body=True,
                               reconstruct_callsite=True, include_whole_context=False)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
        self.assertEqual(lifted["lemma_names"], ["answer.h", "answer.h_1"])
        verdict = self.run_tool("verify_proof", formal_statement=source, content=lifted["content"], ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_proof_erasure_preserves_inferred_rational_types(self):
        statement = "(1 : ℚ) - 2 = -1"
        proof = f"(show {statement} from by norm_num)"
        for tool, declaration, options in (
            ("theorem2sorry", f"def answer := {proof}\n", {"theorems_only": False}),
            ("have2sorry", f"theorem answer : {statement} := by\n  have h := {proof}\n  exact h\n", {}),
        ):
            with self.subTest(tool=tool):
                erased = self.run_tool(tool, content=f"{self.imports}\n{declaration}", ignore_imports=False, **options)
                self.assertEqual(erased["lean_messages"]["errors"], [], erased)
                self.assertEqual(erased["content"].count(":= sorry"), 1)
                checked = self.run_tool("check", content=erased["content"] + f"\nexample : {statement} := answer\n",
                                        ignore_imports=False)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], ["answer"])

    def test_normalized_notation_from_the_candidate_image(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        for case in contract["additional_cases"]:
            if case["tool"] != "normalize":
                continue
            with self.subTest(case=case["name"]):
                result = self.run_tool("normalize", **case["args"], ignore_imports=False)
                self.assertEqual(result["lean_messages"]["errors"], [])
                self.assertEqual(result["normalize_stats"], case["expected"]["normalize_stats"])
                checked = self.run_tool("check", content=result["content"] + "\n" + case["consumer"],
                                        ignore_imports=False)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], [])

    def test_mathlib_disproof_uses_the_enclosing_universe(self):
        source = (f"{self.imports}\ninductive Domain where\n  | known\n  | other\n"
                  "section\nuniverse u\ntheorem inside (x : Domain) : x ≠ x := sorry\nend\n"
                  "theorem outside (x : Domain) : x ≠ x := sorry\n")
        tactic = "exact (by let T := Type u; exact fun h => h Domain.known rfl)"
        result = self.run_tool("disprove", content=source, ignore_imports=False, terminal_tactics=[tactic])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["disproof_outcomes"], {"inside": "negation_proved", "outside": "inconclusive"},
                         result)

    def test_packaged_disproof_keeps_command_local_universes(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        for name in ("disproof keeps universes local to the selected command",
                     "disproof keeps universes emitted by command macros"):
            with self.subTest(name=name):
                case, = (case for case in contract["additional_cases"] if case["name"] == name)
                result = self.run_tool(case["tool"], **case["args"])
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                for field, expected in case["expected"].items():
                    self.assertEqual(result[field], expected, field)

    def test_disproof_checks_the_proof_from_the_candidate_image(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in contract["additional_cases"] if case["name"] == "kernel-checked disproof fallback")
        result = self.run_tool(case["tool"], **case["args"])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        for field, expected in case["expected"].items():
            self.assertEqual(result[field], expected, field)

    def test_mathlib_disproof_reports_a_reusable_integer_negation(self):
        source = f"{self.imports}\ntheorem answer : (1 : ℤ) - 2 = 0 := sorry\n"
        result = self.run_tool("disprove", content=source, ignore_imports=False, terminal_tactics=["norm_num"])
        self.assertEqual(result["disproved_theorems"], ["answer"], result)
        candidate = f"{self.imports}\ntheorem answer : {result['negated']['answer']} := by norm_num\n"
        verdict = self.run_tool("verify_proof", formal_statement=source, content=candidate,
                                ignore_imports=False, verify_negation=True)
        self.assertEqual(verdict["lean_messages"]["errors"], [], verdict)
        self.assertIs(verdict["negation"]["okay"], True, verdict)

    def test_mathlib_disproof_prints_the_scoped_instance_in_its_negated_goal(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "print a disproof goal with its scoped instance")
        args = dict(case["args"], ignore_imports=False)
        args["content"] = args["content"].replace("import Init", self.imports, 1)
        result = self.run_tool(case["tool"], **args)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        prefix, _, _ = args["content"].partition("theorem ordinary ")
        formal = prefix + "open scoped Scores\ntheorem wrong : Rating.amount = 0 := sorry\n"
        candidate = (prefix + f"theorem wrong : {result['negated']['wrong']} := by decide\n"
                     f"example : {result['negated']['wrongNotation']} := by decide\n")
        verdict = self.run_tool("verify_proof", formal_statement=formal, content=candidate,
                                ignore_imports=False, verify_negation=True)
        self.assertEqual(verdict["lean_messages"]["errors"], [], verdict)
        self.assertIs(verdict["negation"]["okay"], True, verdict)

    def test_mathlib_disproof_runs_a_tactic_sequence(self):
        header = f"{self.imports}\ninductive Domain where\n  | known\n  | other\n"
        source = header + "theorem claim (_ : Domain) : (2 : ℤ) = 3 := sorry\n"
        script = "intro h -- assume the claim\nhave bad := h Domain.known\nnorm_num at bad"
        result = self.run_tool("disprove", content=source, ignore_imports=False, terminal_tactics=[script])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["disproof_outcomes"], {"claim": "negation_proved"}, result)
        self.assertIn(script, result["results"]["claim"])
        body = "\n".join("  " + line for line in script.splitlines())
        candidate = header + f"theorem claim : {result['negated']['claim']} := by\n{body}\n"
        verdict = self.run_tool("verify_proof", formal_statement=source, content=candidate,
                                ignore_imports=False, verify_negation=True)
        self.assertEqual(verdict["lean_messages"]["errors"], [], verdict)
        self.assertIs(verdict["negation"]["okay"], True, verdict)

    def test_mathlib_merge_preserves_simp_rules(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {row["name"]: row for row in catalog["additional_cases"]}
        for name in ("merge duplicate proofs while preserving a simp registration",
                     "merge convertible proofs while preserving the original simp rewrite",
                     "merge an explicit simp alias without changing its rewrite"):
            with self.subTest(name=name):
                case = cases[name]
                documents = [doc.replace("import Init", self.imports, 1) for doc in case["args"]["documents"]]
                merged = self.run_tool(case["tool"], documents=documents, ignore_imports=False)
                self.assertEqual(merged["lean_messages"]["errors"], [], merged)
                if "contains" in case:
                    self.assertIn(case["contains"], merged["content"])
                checked = self.run_tool("check", content=merged["content"] + "\n" + case["consumer"],
                                        ignore_imports=False)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], [])

    def test_mathlib_merge_keeps_alternate_proof_text_inside_comments(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "keep comment delimiters in an alternate proof")
        documents = [doc.replace("import Init", self.imports, 1) for doc in case["args"]["documents"]]
        merged = self.run_tool(case["tool"], **dict(case["args"], documents=documents, ignore_imports=False))
        self.assertEqual(merged["lean_messages"]["errors"], [], merged)
        self.assertIn(case["contains"], merged["content"])
        checked = self.run_tool("check", content=merged["content"] + "\n" + case["consumer"],
                                ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_mathlib_merge_keeps_generated_proofs_together(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in contract["additional_cases"]
                    if row["name"] == "merge complete proofs from the same command macro")
        documents = [text.replace("import Init", self.imports, 1) for text in case["args"]["documents"]]
        for ignore_imports in (True, False):
            with self.subTest(ignore_imports=ignore_imports):
                result = self.run_tool("merge", documents=documents, ignore_imports=ignore_imports)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["tool_messages"]["errors"], [], result)
                self.assertEqual(result["content"].count("pair_for left right from "), 1)
                self.assertIn(case["contains"], result["content"])
                candidate = result["content"] + "\n" + case["consumer"]
                verdict = self.run_tool("verify_proof", content=candidate, formal_statement=documents[0],
                                        ignore_imports=ignore_imports)
                self.assertIs(verdict["okay"], True, verdict)
                self.assertEqual(verdict["failed_declarations"], [])

    def test_mathlib_merge_uses_a_proof_with_a_renamed_universe(self):
        signature = ("{{α : Type {level}}} [CommRing α] (x : α) : "
                     "(x + 1)^2 = x^2 + 2 * x + 1")
        first = f"{self.imports}\ntheorem expansion.{{u}} {signature.format(level='u')} := sorry\n"
        second = f"{self.imports}\ntheorem proved.{{v}} {signature.format(level='v')} := by ring\n"
        result = self.run_tool("merge", documents=[first, second], ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertIn("merging `proved` into `expansion` (document 2)", result["tool_messages"]["infos"])
        self.assertIn("theorem expansion.{u}", result["content"])
        self.assertNotIn("sorry", result["content"])
        consumer = f"\nuniverse w\nexample {signature.format(level='w')} := expansion.{{w}} x\n"
        checked = self.run_tool("check", content=result["content"] + consumer, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [], checked)

    def test_lifted_mathlib_proof_keeps_its_local_tactic_option(self):
        equation = "(n + 1)^2 = n^2 + 2*n + 1"
        statement = f"∀ n : ℤ, {equation}"
        source = (
            f"{self.imports}\ntheorem answer : {statement} :=\n"
            "  set_option tactic.hygienic false in by\n"
            f"    have h : {statement} := by\n"
            f"      intro\n      show {equation}\n      ring\n"
            "    exact h\n"
        )
        lifted = self.run_tool("have2lemma", content=source, include_have_body=True,
                               include_whole_context=False, reconstruct_callsite=True)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
        self.assertEqual(lifted["tool_messages"]["errors"], [], lifted)
        self.assertEqual(lifted["lemma_names"], ["answer.h"], lifted)
        consumer = f"\nexample (n : ℤ) : {equation} := answer.h n\n"
        checked = self.run_tool("check", content=lifted["content"] + consumer)
        self.assertIs(checked["okay"], True, checked)

    def test_mathlib_lifting_preserves_references_in_the_lemma_namespace(self):
        rows = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        cases = {row["name"]: row for row in rows}
        names = (
            "lift a proof without capturing a name in the lemma namespace",
            "lift a hole without changing its proposition in the lemma namespace",
            "lift a proof without replacing its instance in the lemma namespace",
            "lift selected mutual proofs with separate global references",
        )
        for name in names:
            with self.subTest(case=name):
                case = cases[name]
                args = dict(case["args"], ignore_imports=False)
                args["content"] = args["content"].replace("import Init", self.imports, 1)
                lifted = self.run_tool(case["tool"], **args)
                self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
                self.assertEqual(lifted["lemma_names"], case["expected"]["lemma_names"])
                if "contains" in case:
                    self.assertIn(case["contains"], lifted["content"])
                checked = self.run_tool("check", content=lifted["content"] + "\n" + case["consumer"],
                                        ignore_imports=False)
                unfinished = case.get("unfinished", [])
                self.assertEqual(checked["lean_messages"]["errors"], [], checked)
                self.assertEqual(checked["failed_declarations"], unfinished, checked)

    def test_mathlib_lifting_quotes_a_keyword_binder(self):
        equation = "(«match» + 1)^2 = «match»^2 + 2 * «match» + 1"
        source = (f"{self.imports}\ntheorem expanded («match» : ℤ) : {equation} := by\n"
                  f"  have h : {equation} := by ring\n  exact h\n")
        lifted = self.run_tool("have2lemma", content=source, ignore_imports=False,
                               include_have_body=True, reconstruct_callsite=True)
        self.assertEqual(lifted["lemma_names"], ["expanded.h"])
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
        self.assertIn("expanded.h «match»", lifted["content"])
        consumer = "\nexample (x : ℤ) : (x + 1)^2 = x^2 + 2 * x + 1 := expanded x\n"
        checked = self.run_tool("verify_proof", formal_statement=source,
                                content=lifted["content"] + consumer, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [], checked)

    def test_lifted_mathlib_proof_retains_its_local_universe(self):
        identity = "(x + 1)^2 = x^2 + 2*x + 1"
        source = (f"{self.imports}\nset_option Elab.async false\nnamespace Packaged\n"
                  f"theorem polymorphic.{{v}} (x : ℤ) : {identity} := by\n"
                  f"  have step : {identity} := by\n    let T := Type v\n    ring\n  exact step\nend Packaged\n")
        lifted = self.run_tool("have2lemma", content=source, include_have_body=True,
                               include_whole_context=False, reconstruct_callsite=True, ignore_imports=False)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
        self.assertEqual(lifted["lemma_names"], ["Packaged.polymorphic.step"])
        reader = f"example (x : ℤ) : {identity} := Packaged.polymorphic.step.{{1}} x\n"
        verdict = self.run_tool("verify_proof", formal_statement=source,
                                content=lifted["content"] + "\n" + reader, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_lifted_mathlib_tactics_keep_locals_in_a_minimized_context(self):
        source = (f"{self.imports}\ntheorem answer (n : ℤ) (unused : Bool) : (5 : ℤ) = 5 := by\n"
                  "  have h : (5 : ℤ) = 5 := by\n    guard_hyp n : ℤ\n    clear n\n    norm_num\n"
                  "  exact h\n")
        lifted = self.run_tool("have2lemma", content=source, include_have_body=True, include_whole_context=False,
                               reconstruct_callsite=True, ignore_imports=False)
        self.assertEqual(lifted["lemma_names"], ["answer.h"])
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
        candidate = lifted["content"] + "\nexample : ℤ → (5 : ℤ) = 5 := @answer.h\n"
        verdict = self.run_tool("verify_proof", content=candidate, formal_statement=source, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)

    def test_lifted_mathlib_proof_passes_a_proof_only_implicit_argument(self):
        identity = "∀ x : ℤ, (x + 1)^2 = x^2 + 2*x + 1"
        source = (f"{self.imports}\ntheorem squareShift {{n : Nat}} : {identity} := by\n"
                  f"  have h : {identity} := by\n    let keep := n\n    intro x\n    ring\n  exact h\n")
        lifted = self.run_tool("have2lemma", content=source, include_have_body=True,
                               include_whole_context=False, reconstruct_callsite=True, ignore_imports=False)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
        self.assertEqual(lifted["lemma_names"], ["squareShift.h"])
        reader = "example : (3 : ℤ)^2 = 2^2 + 2*2 + 1 := @squareShift.h 7 2\n"
        verdict = self.run_tool("verify_proof", formal_statement=source,
                                content=lifted["content"] + "\n" + reader, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_lifted_mathlib_goal_preserves_integer_numerals(self):
        source = f"{self.imports}\ntheorem answer : ((2 : ℤ) + 1)^2 = 9 := by exact (sorry)\n"
        lifted = self.run_tool("sorry2lemma", content=source, ignore_imports=False, extract_errors=False,
                               reconstruct_callsite=True, include_whole_context=False)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
        self.assertEqual(lifted["lemma_names"], ["answer.sorried"])
        complete = lifted["content"].replace(":= sorry", ":= by ring")
        verdict = self.run_tool("verify_proof", formal_statement=source, content=complete, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_extracted_mathlib_proof_keeps_its_proof_local_namespace(self):
        source = (f"{self.imports}\ndef PackagedScope.seed := 7\n"
                  "theorem square_shift (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := by\n"
                  "  open PackagedScope in ring\n")
        extracted = self.run_tool("extract_theorems", content=source)
        self.assertEqual(extracted["lean_messages"]["errors"], [], extracted)
        document = extracted["documents"]["square_shift"]
        self.assertEqual(document["local_type_dependencies"], [])
        self.assertEqual(document["local_value_dependencies"], [])
        self.assertIn("def PackagedScope.seed := 7", document["content"])
        formal = f"{self.imports}\ntheorem square_shift (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := sorry\n"
        verdict = self.run_tool("verify_proof", formal_statement=formal, content=document["content"],
                                ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_mathlib_extraction_preserves_a_namespace_opened_by_a_macro(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {row["name"]: row for row in contract["additional_cases"]}
        for name, unrelated in [
            ("extract a declaration in a namespace opened by a macro", "def spare"),
            ("extract a theorem after a compound namespace switch", "\nemitBoth unusedOne unusedTwo\n"),
        ]:
            with self.subTest(case=name):
                case = cases[name]
                args = dict(case["args"], ignore_imports=False)
                args["content"] = args["content"].replace("import Init", self.imports, 1)
                extracted = self.run_tool(case["tool"], **args)
                self.assertEqual(extracted["lean_messages"]["errors"], [], extracted)
                content = extracted["documents"][case["document"]]["content"]
                self.assertNotIn(unrelated, content)
                checked = self.run_tool("check", content=content + "\n" + case["consumer"], ignore_imports=False)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], [])

    def test_packaged_extraction_replays_custom_command_effects(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {case["name"]: case for case in contract["additional_cases"]}
        for name in (
            "extract a theorem using a simp rule registered by a custom command",
            "extract a theorem using a simp rule installed directly by a command elaborator",
            "extract a theorem using a rule installed directly into an imported simp set",
            "extract a theorem with a local override of an existing simp rule",
            "extract an alias exported by a custom command",
            "extract an alias added directly by a custom command",
            "extract a theorem using scoped notation activated by a command elaborator",
        ):
            with self.subTest(case=name):
                case = cases[name]
                extracted = self.run_tool(case["tool"], **case["args"])
                self.assertEqual(extracted["lean_messages"]["errors"], [], extracted)
                document = case["document"]
                content = extracted["documents"][document]["content"]
                self.assertEqual(content, case["expected"]["documents"][document]["content"])
                checked = self.run_tool("check", content=content + "\n" + case["consumer"],
                                        ignore_imports=case["args"]["ignore_imports"])
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], [])
                self.assertEqual(checked["lean_messages"]["errors"], [])

    def test_mathlib_extraction_preserves_declarations_named_by_term_local_opens(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "extract a proof with declarations named by term-local opens")
        source = case["args"]["content"].replace("import Init", self.imports, 1)
        extracted = self.run_tool(case["tool"], content=source, ignore_imports=False)
        self.assertEqual(extracted["lean_messages"]["errors"], [], extracted)
        document = extracted["documents"][case["document"]]
        self.assertEqual(document["local_type_dependencies"], [])
        self.assertEqual(document["local_value_dependencies"], [])
        content = document["content"]
        self.assertNotIn("def unrelated", content)
        checked = self.run_tool("check", content=content + "\n" + case["consumer"], ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_mathlib_extraction_respects_local_shadowing(self):
        identity = "(coefficient + add_comm)^2 = coefficient^2 + 2*coefficient*add_comm + add_comm^2"
        statement = f"theorem expanded (coefficient add_comm : ℚ) : {identity}"
        source = (f"{self.imports}\ndef coefficient : ℚ := 7\n{statement} := by ring\n"
                  "theorem usesGlobal (coefficient : ℚ) :\n"
                  "    coefficient + _root_.coefficient = _root_.coefficient + coefficient := add_comm _ _\n")
        extracted = self.run_tool("extract_decls", content=source, ignore_imports=False)
        self.assertEqual(extracted["lean_messages"]["errors"], [], extracted)
        local = extracted["documents"]["expanded"]
        global_use = extracted["documents"]["usesGlobal"]
        self.assertEqual(local["local_syntactic_dependencies"], [])
        self.assertNotIn("add_comm", local["external_syntactic_dependencies"])
        self.assertEqual(global_use["local_syntactic_dependencies"], ["coefficient"])
        self.assertIn("add_comm", global_use["external_syntactic_dependencies"])
        self.assertNotIn("def coefficient", local["content"])
        checked = self.run_tool("verify_proof", formal_statement=f"{self.imports}\n{statement} := sorry\n",
                                content=local["content"], ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)

    def test_repairs_the_indexed_mathlib_example_after_an_earlier_edit(self):
        identity = "example (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := "
        source = f"{self.imports}\nset_option eurekaUnknownExampleOption true\n{identity}sorry\n"
        repaired = self.run_tool("repair_proofs", content=source, ignore_imports=False, theorems_only=False,
                                 indices=[0], repairs=["remove_unknown_options", "apply_terminal_tactics"],
                                 terminal_tactics=["ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        self.assertEqual(repaired["content"], f"{self.imports}\n{identity}by ring\n")
        checked = self.run_tool("check", content=repaired["content"], ignore_imports=False)
        self.assertEqual(checked["lean_messages"]["errors"], [], checked)
        self.assertEqual(checked["lean_messages"]["warnings"], [], checked)

    def test_terminal_repair_keeps_nested_mathlib_goals_at_their_depth(self):
        statement = "theorem nested (x : ℤ) : (True ∧ (x + 1)^2 = x^2 + 2*x + 1) ∧ x = x"
        source = (f"{self.imports}\n{statement} := by\n"
                  "  constructor\n  · constructor\n    · skip -- keep the inner proof note\n")
        repaired = self.run_tool("repair_proofs", content=source, ignore_imports=False,
                                 repairs=["insert_sorries", "apply_terminal_tactics"],
                                 terminal_tactics=["exact True.intro", "ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["insert_sorries"], 3)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 3)
        self.assertIn("skip -- keep the inner proof note\n      exact True.intro", repaired["content"])
        consumer = "\nexample (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := (nested x).1.2\n"
        verified = self.run_tool("verify_proof", content=repaired["content"] + consumer,
                                 formal_statement=f"{self.imports}\n{statement} := sorry\n", ignore_imports=False)
        self.assertIs(verified["okay"], True, verified)

    def test_terminal_repair_runs_mathlib_inside_a_named_case(self):
        equality = "(x + 1)^2 = x^2 + 2*x + 1"
        statement = f"{self.imports}\ntheorem answer (x : ℤ) : {equality} ∧ True := "
        source = (statement + "by\n  constructor\n  case left =>\n    skip -- expand the square\n"
                  "  case right => trivial\n")
        repaired = self.run_tool("repair_proofs", content=source, ignore_imports=False,
                                 repairs=["apply_terminal_tactics"], terminal_tactics=["ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        self.assertIn("skip -- expand the square\n    ring\n  case right => trivial", repaired["content"])
        reader = f"\nexample (x : ℤ) : {equality} := (answer x).1\n"
        verified = self.run_tool("verify_proof", formal_statement=statement + "sorry",
                                 content=repaired["content"] + reader, ignore_imports=False)
        self.assertIs(verified["okay"], True, verified)
        self.assertEqual(verified["failed_declarations"], [], verified)

    def test_terminal_repair_runs_mathlib_inside_an_induction_arm(self):
        equality = "(x + 1)^2 = x^2 + 2*x + 1"
        statement = f"{self.imports}\ntheorem answer (n : Nat) (x : ℤ) : {equality} := "
        before = statement + "by\n  induction n with\n  | zero =>\n    skip -- expand the square\n"
        sibling = "  | succ n ih => exact ih\n"
        repaired = self.run_tool("repair_proofs", content=before + sibling, ignore_imports=False,
                                 repairs=["apply_terminal_tactics"], terminal_tactics=["ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        self.assertEqual(repaired["content"], before + "    ring\n" + sibling)
        verified = self.run_tool("verify_proof", formal_statement=statement + "sorry",
                                 content=repaired["content"], ignore_imports=False)
        self.assertIs(verified["okay"], True, verified)
        self.assertEqual(verified["failed_declarations"], [], verified)

    def test_terminal_repair_combines_mathlib_and_core_tactics(self):
        equation = "(n + 1)^2 = n^2 + 2*n + 1"
        statement = f"{self.imports}\ntheorem pairing (n : ℤ) : True ∧ {equation} := "
        source = statement + "by\n  constructor\n  all_goals sorry\n"
        result = self.run_tool("repair_proofs", content=source, repairs=["apply_terminal_tactics"],
                               terminal_tactics=["skip", "exact True.intro", "ring"])
        self.assertIs(result["okay"], True, result)
        self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1, result)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        consumer = f"\nexample (n : ℤ) : {equation} := (pairing n).2\n"
        verdict = self.run_tool("verify_proof", content=result["content"] + consumer,
                                formal_statement=statement + "sorry\n")
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [], verdict)

    def test_terminal_repair_runs_a_mathlib_script_in_each_goal(self):
        pair = "((1 : ℚ) + 1 = 2 ∧ (1 : ℚ) - 2 = -1)"
        statement = f"{self.imports}\ntheorem answer : {pair} ∧ {pair} := "
        result = self.run_tool("repair_proofs", content=statement + "by\n  constructor\n", ignore_imports=False,
                               repairs=["apply_terminal_tactics"], terminal_tactics=["constructor\nall_goals norm_num"])
        self.assertIs(result["okay"], True, result)
        self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
        verdict = self.run_tool("verify_proof", formal_statement=statement + "sorry\n", content=result["content"],
                                ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_terminal_repair_recovers_a_definition_with_mathlib_holes(self):
        header = f"{self.imports}\ndef answer : ℚ := "
        source = header + "if (by sorry) then 2 / 3 else sorry\n"
        result = self.run_tool("repair_proofs", content=source, theorems_only=False, ignore_imports=False,
                               repairs=["apply_terminal_tactics"], terminal_tactics=["exact True", "exact 4 / 5"])
        self.assertIs(result["okay"], True, result)
        self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 2)
        reader = result["content"] + "\nexample : answer = (2 : ℚ) / 3 := by norm_num [answer]\n"
        checked = self.run_tool("verify_proof", content=reader, formal_statement=header + "sorry\n", ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_lifted_mathlib_proof_argument_can_be_repaired(self):
        identity = "(x + 1)^2 = x^2 + 2*x + 1"
        source = (f"{self.imports}\ntheorem answer (x : ℤ) : {identity} ∧ x = x :=\n"
                  "  And.intro sorry (Eq.refl x)\n")
        lifted = self.run_tool("sorry2lemma", content=source, ignore_imports=False, extract_errors=False,
                               reconstruct_callsite=True)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
        self.assertEqual(lifted["lemma_names"], ["answer.sorried"])
        repaired = self.run_tool("repair_proofs", content=lifted["content"], ignore_imports=False,
                                 names=lifted["lemma_names"], repairs=["apply_terminal_tactics"],
                                 terminal_tactics=["ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        consumer = "\nexample : (3 : ℤ)^2 = 2^2 + 2*2 + 1 := answer.sorried 2\n"
        verdict = self.run_tool("verify_proof", content=repaired["content"] + consumer,
                                formal_statement=source.replace("sorry", "(by ring)"), ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_lifted_mathlib_holes_share_a_repair_with_universe_arguments(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "reuse a lifted hole with a universe in a retained let")
        args = case["args"].copy()
        source = self.imports + "\n" + args.pop("content").split("\n", 1)[1]
        lifted = self.run_tool(case["tool"], content=source, ignore_imports=False, **args)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
        self.assertEqual(lifted["lemma_names"], case["expected"]["lemma_names"])
        repaired = self.run_tool("repair_proofs", content=lifted["content"], ignore_imports=False,
                                 names=lifted["lemma_names"], repairs=["apply_terminal_tactics"],
                                 terminal_tactics=["exact True.intro"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        content = repaired["content"] + "\n" + case["consumer"]
        verdict = self.run_tool("verify_proof", content=content, formal_statement=source, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [], verdict)

    def test_repeated_mathlib_term_hole_lifts_both_goals(self):
        source = (f"{self.imports}\ntheorem answer (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 ∧ (x + 4) - 4 = x := by\n"
                  "  constructor <;> exact (sorry)\n")
        lifted = self.run_tool("sorry2lemma", content=source, ignore_imports=False, extract_errors=False,
                               reconstruct_callsite=True, include_whole_context=False)
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
        self.assertEqual(lifted["lemma_names"], ["answer.sorried", "answer.sorried_1"])
        complete = lifted["content"].replace(":= sorry", ":= by ring")
        verdict = self.run_tool("verify_proof", formal_statement=source, content=complete, ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_mathlib_lifts_a_focused_branch_with_its_local_context(self):
        identity = "((x + 1)^2 = x^2 + 2*x + 1)"
        statement = f"{self.imports}\ntheorem answer : True ∧ (∀ x : ℤ, {identity} → {identity}) := "
        source = statement + "by\n  constructor\n  · exact (sorry : True)\n  · intro x h\n    skip\n"
        lifted = self.run_tool("sorry2lemma", content=source, ignore_imports=False, extract_sorries=False,
                               include_whole_context=True)
        self.assertEqual(lifted["lemma_names"], ["answer.unsolved"])
        self.assertIn("exact (sorry : True)", lifted["content"])
        complete = (lifted["content"].replace(":= sorry", ":= by assumption")
                    .replace("exact (sorry : True)", "exact True.intro")
                    .replace("    skip", "    exact answer.unsolved x h"))
        verdict = self.run_tool("verify_proof", formal_statement=statement + "sorry", content=complete,
                                ignore_imports=False)
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])

    def test_erased_mathlib_have_preserves_the_inferred_ascription(self):
        identity = "(x + 1)^2 = x^2 + 2*x + 1"
        source = (f"{self.imports}\ntheorem answer (x : ℤ) : {identity} := by\n"
                  f"  have h : _ /- keep -/ ∧ True := ⟨(show {identity} from by ring), True.intro⟩\n"
                  "  exact h.1\n")
        erased = self.run_tool("have2sorry", content=source, ignore_imports=False)
        self.assertEqual(erased["lean_messages"]["errors"], [], erased)
        self.assertEqual(erased["tool_messages"]["warnings"], [], erased)
        self.assertIn("/- keep -/ ∧ True := sorry", erased["content"])
        self.assertNotIn("have h : _", erased["content"])
        repaired = self.run_tool("repair_proofs", content=erased["content"], ignore_imports=False,
                                 repairs=["apply_terminal_tactics"],
                                 terminal_tactics=["exact ⟨(by ring), True.intro⟩"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        consumer = "\nexample : (3 : ℤ)^2 = 2^2 + 2*2 + 1 := answer 2\n"
        checked = self.run_tool("verify_proof", content=repaired["content"] + consumer,
                                formal_statement=source, ignore_imports=False)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])

    def test_repair_and_lift_a_transformed_mathlib_proof(self):
        identity = "(x + 1)^2 = x^2 + 2*x + 1"
        local_type = f"(have claim := {identity}; claim)"
        source = (f"{self.imports}\nnamespace Packaged\ntheorem shift (x : ℤ) : {identity} := by\n"
                  f"  have h : {local_type} := by ring\n  exact h\nend Packaged\n")

        erased = self.run_tool("have2sorry", content=source)
        self.assertEqual(erased["lean_messages"]["errors"], [])
        self.assertEqual(erased["content"], source.replace(":= by ring", ":= sorry"))
        unfinished = self.run_tool("verify_proof", formal_statement=source, content=erased["content"])
        self.assertIs(unfinished["okay"], False)
        self.assertEqual(unfinished["failed_declarations"], ["Packaged.shift"])

        repaired = self.run_tool("repair_proofs", content=erased["content"],
                                 repairs=["apply_terminal_tactics"], terminal_tactics=["ring"])
        self.assertIs(repaired["okay"], True, repaired)
        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
        lifted = self.run_tool("have2lemma", content=repaired["content"], include_have_body=True,
                               include_whole_context=False, reconstruct_callsite=True)
        self.assertEqual(lifted["lemma_names"], ["Packaged.shift.h"])
        self.assertIn("\nlemma shift.h", lifted["content"])
        self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
        self.assertTrue(any("data-valued goal" in warning for warning in lifted["tool_messages"]["warnings"]))
        reader = f"example (x : ℤ) : {identity} := Packaged.shift.h x\n"
        checked = self.run_tool("check", content=lifted["content"] + "\n" + reader)
        self.assertIs(checked["okay"], True, checked)
        self.assertEqual(checked["failed_declarations"], [])
        verdict = self.run_tool("verify_proof", formal_statement=source, content=lifted["content"])
        self.assertIs(verdict["okay"], True, verdict)
        self.assertEqual(verdict["failed_declarations"], [])
