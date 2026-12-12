"""Real provider verification of the Engine HTTP proof result contract."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.request import Request, urlopen
from uuid import UUID
import unittest

from tests.integration.core_gateway import core_gateway, ENVIRONMENT, MODULE_HEADER, MODULE_PROBE, ROOT


class ProviderContract(unittest.TestCase):
    def test_real_worker_responses(self):
        with core_gateway() as base:
            with urlopen(base + "/v1/environments", timeout=10) as response:
                self.assertEqual([row["name"] for row in json.load(response)], [ENVIRONMENT])
            seen = set()
            cases = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
            for case in cases:
                with self.subTest(case=case["name"]):
                    payload = dict(case["args"], environment=ENVIRONMENT)
                    req = Request(base + "/api/v1/" + case["tool"], data=json.dumps(payload).encode(),
                                  headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=90) as response:
                        self.assertEqual(response.status, 200)
                        result = json.load(response)
                    self.assertIs(result["okay"], case["okay"], result)
                    if "failed_declarations" in case:
                        self.assertEqual(result["failed_declarations"], case["failed_declarations"])
                    if case["tool"] == "check" and not case["okay"]:
                        self.assertTrue(result["lean_messages"]["errors"])
                    if case["tool"] == "verify_proof":
                        self.assertNotIn("_formal_declarations", result)
                    if "tool_errors" in case:
                        self.assertEqual(result["lean_messages"]["errors"], [])
                        self.assertEqual(result["tool_messages"]["errors"], case["tool_errors"])
                    if "tool_infos" in case:
                        self.assertEqual(result["tool_messages"]["infos"], case["tool_infos"])
                    if "negation" in case:
                        self.assertEqual(result["lean_messages"]["errors"], [])
                        self.assertEqual(result["negation"], case["negation"])
                    if "comparator_verdict" in case:
                        self.assertEqual(result["comparator"]["verdict"], case["comparator_verdict"])
                        self.assertIs(result["comparator"]["okay"], False)
                        self.assertTrue(any("Comparator did not run" in msg for msg in result["tool_messages"]["warnings"]))
                    else:
                        self.assertNotIn("comparator", result)
                    self.assertEqual(result["info"]["environment"], ENVIRONMENT)
                    request_id = UUID(result["info"]["request_id"])
                    self.assertNotIn(request_id, seen)
                    seen.add(request_id)

    def run_tool(self, base, tool, source, **options):
        payload = {"content": source, "environment": ENVIRONMENT, **options}
        req = Request(f"{base}/api/v1/{tool}", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=60) as response:
            self.assertEqual(response.status, 200)
            return json.load(response)

    def test_verified_structure_defaults_keep_client_code_compilable(self):
        cases = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        changed = next(row for row in cases if row["name"] == "verification rejects a changed structure default")
        original = changed["args"]["formal_statement"].replace("by sorry", "rfl")
        candidate = changed["args"]["content"]
        consumer = "example : ({} : Settings).count = 1 := rfl\n"
        with core_gateway() as base:
            for content, okay in [(original, True), (candidate, False)]:
                checked = self.run_tool(base, "check", content + consumer)
                self.assertIs(checked["okay"], okay, checked)
                result = self.run_tool(base, "verify_proof", content,
                                       formal_statement=changed["args"]["formal_statement"])
                self.assertIs(result["okay"], okay, result)
                self.assertEqual(result["failed_declarations"], [] if okay else changed["failed_declarations"])
                self.assertEqual(result["tool_messages"]["errors"], [] if okay else changed["tool_errors"])

    def test_verification_includes_generated_members_of_a_mixed_mutual_block(self):
        cases = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        case = next(row for row in cases if row["name"] ==
                    "unfinished generated theorem in a mixed mutual block fails verification")
        statement = case["args"]["content"]
        completed = statement.replace("(by sorry)", "trivial")
        omitted = statement.replace("emitClaim middle from (by sorry)\n", "")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    options = {"ignore_imports": ignore_imports}
                    extracted = self.run_tool(base, "extract_theorems", completed, **options)
                    middle = extracted["documents"]["Claims.middle"]
                    self.assertEqual(middle["signature"], "theorem middle : True")
                    self.assert_importable(middle["content"], "#check Claims.middle\n", "ExtractedMutualMember")
                    index = 1 if "Claims.first" in extracted["documents"] else 0
                    for selection in ({"names": ["Claims.middle"]}, {"indices": [index]}):
                        checked = self.run_tool(base, "check", statement, **options, **selection)
                        self.assertEqual(checked["failed_declarations"], ["Claims.middle"], checked)

                    for candidate, okay, errors in (
                        (case["args"]["content"], case["okay"], case["tool_errors"]),
                        (omitted, False, ["Missing required declaration 'Claims.middle'"]),
                        (completed, True, []),
                    ):
                        verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=statement, **options)
                        self.assertIs(verdict["okay"], okay, verdict)
                        self.assertEqual(verdict["lean_messages"]["errors"], [])
                        self.assertEqual(verdict["tool_messages"]["errors"], errors)
                        self.assertEqual(verdict["failed_declarations"], [] if okay else ["Claims.middle"])

    def test_selects_a_mutual_member_generated_by_an_imported_macro(self):
        header = "import MutualMacro"
        statement = (
            f"{header}\nmutual\n"
            "theorem first : True := trivial\n"
            "emitImportedClaim middle\n"
            "theorem last : True := trivial\n"
            "end\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env = {**os.environ, "LEAN_PATH": tmp}
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            (folder / "MutualMacro.lean").write_text(
                'import Lean\nmacro "emitImportedClaim " claim:ident : command =>\n'
                '  `(theorem $claim : True := by sorry)\n',
                encoding="utf-8",
            )
            built = subprocess.run(
                ["lean", "-o", "MutualMacro.olean", "MutualMacro.lean"],
                cwd=folder,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            with core_gateway(imports=header, lean_path=folder) as base:
                checked = self.run_tool(base, "check", statement, names=["middle"])
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], ["middle"], checked)

    def test_rejected_declarations_keep_source_without_inheriting_proof_metadata(self):
        imported = "import Init\ntheorem Nat.add_comm : False := by decide\n"
        repeated = ("import Init\nprivate theorem claim : True := trivial\n"
                    "private theorem claim : False := by decide\n")
        cases = [(imported, "Nat.add_comm", []), (repeated, "claim", [1])]
        with core_gateway() as base:
            for source, name, indices in cases:
                for ignore_imports in (True, False):
                    with self.subTest(name=name, ignore_imports=ignore_imports):
                        selection = {"indices": indices} if indices else {}
                        extracted = self.run_tool(base, "extract_theorems", source,
                                                  ignore_imports=ignore_imports, **selection)
                        doc = extracted["documents"][name]
                        self.assertEqual(doc["declaration"], source.splitlines()[-1])
                        self.assertTrue(doc["declaration_messages"]["errors"], doc)
                        self.assertEqual(doc["type"], "")
                        self.assertIsNone(doc["type_hash"])
                        self.assertIsNone(doc["unfolded_type_hash"])
                        for kind in ("type", "value"):
                            for origin in ("local", "external"):
                                self.assertEqual(doc[f"{origin}_{kind}_dependencies"], [], doc)

                        disproof = self.run_tool(base, "disprove", source, terminal_tactics=["decide"],
                                                 ignore_imports=ignore_imports, **selection)
                        self.assertTrue(disproof["lean_messages"]["errors"], disproof)
                        for field in ("negated", "disproof_outcomes", "results"):
                            self.assertEqual(disproof[field], {})
                        self.assertEqual(disproof["disproved_theorems"], [])

            first = self.run_tool(base, "extract_theorems", repeated, indices=[0])
            self.assertEqual(first["documents"]["claim"]["type"], "True")
            self.assertEqual(first["documents"]["claim"]["declaration_messages"]["errors"], [])
            checked = self.run_tool(base, "check", repeated, indices=[1])
            self.assertIs(checked["okay"], False, checked)
            self.assertEqual(checked["failed_declarations"], ["claim"])

    def test_worker_reports_the_import_order_it_used(self):
        modules = [
            ("Choice", "class FixtureChoice where\n  number : Nat\n"),
            ("One", "import Choice\ninstance fromOne : FixtureChoice where number := 1\n"),
            ("Two", "import Choice\ninstance fromTwo : FixtureChoice where number := 2\n"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env = {**os.environ, "LEAN_PATH": tmp}
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            for module, content in modules:
                (folder / f"{module}.lean").write_text(content, encoding="utf-8")
                run = subprocess.run(["lean", "-o", f"{module}.olean", f"{module}.lean"], cwd=folder, env=env,
                                     capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

            configured = "import One\nimport Two"
            reversed_header = "import Two\nimport One"
            proof = "theorem numberMatches : FixtureChoice.number = {} := rfl\n"
            with core_gateway(imports=configured, lean_path=folder) as base:
                warm = self.run_tool(base, "check", reversed_header + "\n" + proof.format(2))
                self.assertIs(warm["okay"], True, warm)
                self.assertEqual(warm["content"], configured + "\n" + proof.format(2))
                self.assertIn("default header was substituted", warm["tool_messages"]["infos"][0])
                self.assert_importable(warm["content"], "#check numberMatches\n", "WarmResult", dependency_path=folder)

                strict_source = reversed_header + "\n" + proof.format(1)
                strict = self.run_tool(base, "check", strict_source, ignore_imports=False)
                self.assertIs(strict["okay"], True, strict)
                self.assertEqual(strict["content"], strict_source)
                self.assertEqual(strict["tool_messages"]["infos"], [])
                self.assert_importable(strict["content"], "#check numberMatches\n", "StrictResult", dependency_path=folder)

                matching = "-- The imports are already in the worker's order.\n" + configured + "\n" + proof.format(2)
                checked = self.run_tool(base, "check", matching)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["content"], matching)
                self.assertEqual(checked["tool_messages"]["infos"], [])

    def test_header_substitution_maps_the_body_in_read_only_tool_results(self):
        source = "/- License -/\nimport Init.Data.Nat.Basic\n\ntheorem ready : True := by trivial\n"
        formal = "import Init\ntheorem ready : True := by sorry\n"
        expected = {"input": {"line": 4, "column": 0}, "content": {"line": 2, "column": 0}}
        tools = ("check", "verify_proof", "extract_decls", "extract_theorems", "disprove", "extract_proof_states")
        with core_gateway() as base:
            for tool in tools:
                with self.subTest(tool=tool):
                    options = {"formal_statement": formal} if tool == "verify_proof" else {}
                    result = self.run_tool(base, tool, source, **options)
                    self.assertEqual(result["source_map"], expected, result)
                    self.assertEqual(result["content"], "import Init\ntheorem ready : True := by trivial\n")

    def test_configured_module_mode_is_used_for_cached_proofs(self):
        module = MODULE_HEADER + "\n" + MODULE_PROBE
        with core_gateway(imports=MODULE_HEADER) as base:
            for source, ignore_imports, expected in (
                (MODULE_PROBE, True, module),
                (module, True, module),
                (MODULE_PROBE, False, MODULE_PROBE),
            ):
                with self.subTest(source=source, ignore_imports=ignore_imports):
                    result = self.run_tool(base, "check", source, ignore_imports=ignore_imports)
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["content"], expected)
                    substituted = any("default header was substituted" in msg
                                      for msg in result["tool_messages"]["infos"])
                    self.assertEqual(substituted, source != expected)

    def test_configured_private_imports_match_the_standalone_compiler(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env = dict(os.environ, LEAN_PATH=tmp)
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            declaration = folder / "WorkerVisibility.lean"
            declaration.write_text("module\npublic def fixtureValue : Nat := 19\n", encoding="utf-8")

            options = []

            def compile(*args):
                return subprocess.run(["lean", *options, *args], cwd=folder, env=env,
                                      text=True, capture_output=True, timeout=30)

            fixture = compile("-o", "WorkerVisibility.olean", "WorkerVisibility.lean")
            if "keyword is experimental" in fixture.stdout + fixture.stderr:
                options.append("-Dexperimental.module=true")
                fixture = compile("-o", "WorkerVisibility.olean", "WorkerVisibility.lean")
            legacy = "WorkerVisibility.lean:2:0: error: unexpected identifier; expected command" in (
                fixture.stdout + fixture.stderr)
            if legacy:
                declaration.write_text("module\ndef fixtureValue : Nat := 19\n", encoding="utf-8")
                fixture = compile("-o", "WorkerVisibility.olean", "WorkerVisibility.lean")
            self.assertEqual(fixture.returncode, 0, fixture.stdout + fixture.stderr)

            private_import = "private import" if legacy else "import"
            public_import = "import" if legacy else "public import"
            private_header = f"module\n{private_import} WorkerVisibility\n"
            public_header = f"module\n{public_import} WorkerVisibility\n"
            exported = "" if legacy else "public "
            claim = "theorem statement : fixtureValue = fixtureValue := rfl\n"
            private_proof = private_header + "private " + claim
            exposed_proof = private_header + exported + claim
            public_proof = public_header + exported + claim

            def standalone(source):
                (folder / "Submitted.lean").write_text(source, encoding="utf-8")
                return compile("Submitted.lean")

            for source in (private_proof, public_proof):
                compiled = standalone(source)
                self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            exposed = standalone(exposed_proof)
            if exposed.returncode != 0:
                self.assertIn("Unknown identifier `fixtureValue`", exposed.stdout + exposed.stderr)

            with core_gateway(imports=private_header, lean_path=folder) as base:
                for ignore_imports in (True, False):
                    with self.subTest(ignore_imports=ignore_imports):
                        result = self.run_tool(base, "check", exposed_proof, ignore_imports=ignore_imports)
                        self.assertIs(result["okay"], exposed.returncode == 0, result)
                        if exposed.returncode != 0:
                            self.assertTrue(any("Unknown identifier `fixtureValue`" in msg
                                                for msg in result["lean_messages"]["errors"]), result)
                        private = self.run_tool(base, "check", private_proof, ignore_imports=ignore_imports)
                        self.assertIs(private["okay"], True, private)
                public = self.run_tool(base, "check", public_proof, ignore_imports=False)
                self.assertIs(public["okay"], True, public)
            with core_gateway(imports=public_header, lean_path=folder) as base:
                public = self.run_tool(base, "check", public_proof)
                self.assertIs(public["okay"], True, public)
                begin = public_header + ("" if legacy else "public section\n") + "namespace Exported\n"
                end = "\nend Exported\n" + ("" if legacy else "end\n")
                first = begin + "protected theorem claim.{u} {α : Type u} (x : α) : x = x := sorry" + end
                second = begin + "theorem proved.{v} {α : Type v} (x : α) : x = x := rfl" + end
                merged = self.run_tool(base, "merge", "", documents=[first, second], ignore_imports=False)
                source = merged["content"]
                self.assertEqual(merged["lean_messages"]["errors"], [], source)
                self.assertEqual(merged["tool_messages"]["errors"], [], source)
                self.assertIn("protected theorem Exported.claim.{u}", source)
                self.assertNotIn("sorry", source)
                (folder / "ProtectedMerge.lean").write_text(source, encoding="utf-8")
                (folder / "Reader.lean").write_text(
                    "import ProtectedMerge\nexample (n : Nat) : n = n := Exported.claim.{0} n\n", encoding="utf-8")
                for args in (["-o", "ProtectedMerge.olean", "ProtectedMerge.lean"], ["Reader.lean"]):
                    compiled = compile(*args)
                    self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr + "\n" + source)

    def test_project_imports_are_scoped_to_the_submitted_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "CatalogFixture.lean").write_text("def fixtureAnswer : Nat := 37\n", encoding="utf-8")
            env = os.environ.copy()
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            env["LEAN_PATH"] = str(folder)
            declaration = "theorem answer : fixtureAnswer = 37 := rfl\n"
            source = "import CatalogFixture\n" + declaration
            (folder / "Reader.lean").write_text(source, encoding="utf-8")
            (folder / "CatalogExtra.lean").write_text(
                "import CatalogFixture\ntheorem fixtureProof : fixtureAnswer = 37 := rfl\n", encoding="utf-8")
            for args in (["-o", "CatalogFixture.olean", "CatalogFixture.lean"],
                         ["-o", "CatalogExtra.olean", "CatalogExtra.lean"], ["Reader.lean"]):
                compiled = subprocess.run(["lean", *args], cwd=folder, env=env, capture_output=True,
                                          text=True, timeout=30)
                self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            with core_gateway(lean_path=folder) as base:
                strict = self.run_tool(base, "check", source, ignore_imports=False)
                self.assertIs(strict["okay"], True, strict)
                self.assertEqual(strict["content"], source)
                self.assertEqual(strict["failed_declarations"], [])
                self.assertEqual(strict["lean_messages"]["errors"], [])

                default = self.run_tool(base, "check", source)
                self.assertIs(default["okay"], False, default)
                self.assertEqual(default["content"], "import Init\n" + declaration)
                self.assertTrue(any("fixtureAnswer" in msg for msg in default["lean_messages"]["errors"]))
                self.assertTrue(any("substituted" in msg for msg in default["tool_messages"]["infos"]))

                missing = self.run_tool(base, "check", "import EurekaTestMissingHeader\n", ignore_imports=False)
                self.assertIs(missing["okay"], False, missing)
                self.assertTrue(any("EurekaTestMissingHeader" in msg for msg in missing["lean_messages"]["errors"]))
                candidate = "import CatalogExtra\n" + declaration.replace(":= rfl", ":= fixtureProof")
                followup = self.run_tool(base, "verify_proof", candidate, formal_statement=source.replace("rfl", "sorry"),
                                         ignore_imports=False)
                self.assertIs(followup["okay"], True, followup)
                self.assertEqual(followup["failed_declarations"], [])

                narrow = candidate.replace("import CatalogExtra", "import CatalogFixture")
                leaked = self.run_tool(base, "verify_proof", narrow, formal_statement=candidate,
                                       ignore_imports=False)
                self.assertIs(leaked["okay"], False, leaked)
                self.assertEqual(leaked["failed_declarations"], ["answer"])

                documents = [candidate, "import CatalogFixture\ndef downstream := fixtureAnswer + 1\n"]
                merged = self.run_tool(base, "merge", "", documents=documents, ignore_imports=False)
                self.assertEqual(merged["lean_messages"]["errors"], [], merged)
                consumer = merged["content"] + "\nexample : downstream = 38 := rfl\nexample := answer\n"
                read = self.run_tool(base, "check", consumer, ignore_imports=False)
                self.assertIs(read["okay"], True, read)
                self.assertEqual(read["failed_declarations"], [])

    def test_strict_merge_keeps_imports_and_their_order_for_a_separate_consumer(self):
        modules = {
            "MergeShared": "class MergeScore where\n  number : Nat\n",
            "MergeLeft": "import MergeShared\ndef leftAnswer := 19\n"
                         "instance leftScore : MergeScore := ⟨1⟩\n",
            "MergeRight": "import MergeShared\ndef rightAnswer := 23\n"
                          "instance rightScore : MergeScore := ⟨2⟩\n",
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env = dict(os.environ, LEAN_PATH=tmp)
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            for name, source in modules.items():
                (folder / f"{name}.lean").write_text(source, encoding="utf-8")
                compiled = subprocess.run(["lean", "-o", f"{name}.olean", f"{name}.lean"], cwd=folder, env=env,
                                          capture_output=True, text=True, timeout=30)
                self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)

            left = ("import MergeLeft\nimport MergeRight\n"
                    "def mergedLeft := leftAnswer\n"
                    "theorem chosenScore : MergeScore.number = 2 := rfl\n")
            right = ("-- Project imports\nimport MergeRight /- keep right -/\nimport MergeShared\n"
                     "def mergedRight := rightAnswer\n")
            reader = ("example : mergedLeft + mergedRight = 42 := rfl\n"
                      "example : MergeScore.number = 2 := chosenScore\n")
            with core_gateway(imports="import Lean", lean_path=folder) as base:
                for source in (left, right):
                    checked = self.run_tool(base, "check", source, ignore_imports=False)
                    self.assertIs(checked["okay"], True, checked)
                for documents in ([right, left], [left, right]):
                    for reparse in (True, False):
                        with self.subTest(first=documents[0].splitlines()[0], reparse=reparse):
                            result = self.run_tool(base, "merge", "", documents=documents,
                                                   ignore_imports=False, reparse=reparse)
                            self.assertEqual(result["lean_messages"]["errors"], [], result)
                            self.assertEqual(result["tool_messages"]["errors"], [], result)
                            content = result["content"]
                            self.assertEqual([line.split()[:2] for line in content.splitlines()
                                              if line.startswith("import ")],
                                             [["import", name] for name in ("MergeLeft", "MergeRight", "MergeShared")])
                            if documents[0] == right:
                                self.assertIn("import MergeRight /- keep right -/", content)
                                self.assertTrue(content.startswith("-- Project imports\n"), content)
                            self.assert_importable(content, reader, "MergedStrict", dependency_path=folder)

                with self.subTest("conflicting order"):
                    conflicting_order = ("import MergeRight\nimport MergeLeft\ndef reversed := rightAnswer\n")
                    rejected = self.run_tool(base, "merge", "", documents=[left, conflicting_order],
                                             ignore_imports=False)
                    self.assertIn("conflicting import order", rejected.get("user_error", ""), rejected)

                with self.subTest("changed typeclass instance"):
                    single_import = ("import MergeLeft\ndef originalScore := MergeScore.number\n"
                                     "theorem originalType : MergeScore.number = MergeScore.number := rfl\n")
                    self.assert_importable(single_import, "example : originalScore = 1 := rfl\n",
                                           "OriginalScore", dependency_path=folder)
                    changed = self.run_tool(base, "merge", "", documents=[single_import, right],
                                            ignore_imports=False)
                    self.assertEqual(changed["lean_messages"]["errors"], [], changed)
                    self.assertEqual(changed["tool_messages"]["errors"],
                                     [f"Combined imports changed the elaboration of `{name}`."
                                      for name in ("originalScore", "originalType")], changed)
                    self.assert_importable(changed["content"], "example : originalScore = 2 := rfl\n",
                                           "ChangedScore", dependency_path=folder)

                with self.subTest("no submitted imports"):
                    headerless = self.run_tool(base, "merge", "", documents=["def first := 19", "def second := 23"],
                                               ignore_imports=False)
                    self.assertEqual(headerless["lean_messages"]["errors"], [], headerless)
                    self.assertTrue(headerless["content"].startswith("def first"), headerless)
                    self.assert_importable(headerless["content"], "example : first + second = 42 := rfl\n",
                                           "MergedHeaderless")

    def test_merge_keeps_completed_namespaced_proofs_in_their_invocations(self):
        macro = (
            'import Init\nmacro "buildPair " lhs:ident rhs:ident " from " p:term " and " q:term : command =>\n'
            '  `(section\n    theorem $lhs : True := $p\n    theorem $rhs : 0 = 0 := $q\n  end)\n'
        )
        child_proved = macro + "buildPair answer answer.detail from sorry and rfl\n"
        parent_proved = macro + "buildPair answer answer.detail from True.intro and sorry\n"
        both_proved = macro + "buildPair answer answer.detail from True.intro and rfl\n"
        with core_gateway(reuse_worker=True) as base:
            for ignore_imports in (True, False):
                for documents in ([child_proved, parent_proved], [parent_proved, child_proved]):
                    with self.subTest(ignore_imports=ignore_imports, first=documents[0].splitlines()[-1]):
                        failed = self.run_tool(base, "merge", "", documents=documents, ignore_imports=ignore_imports)
                        self.assertIn("Cannot merge part of the command macro invocation",
                                      failed.get("user_error", ""), failed)
                merged = self.run_tool(base, "merge", "", documents=[parent_proved, both_proved],
                                       ignore_imports=ignore_imports)
                self.assertEqual(merged["lean_messages"]["errors"], [], merged)
                checked = self.run_tool(base, "check", merged["content"], ignore_imports=ignore_imports)
                self.assertIs(checked["okay"], True, checked)
                self.assertEqual(checked["failed_declarations"], [], checked)

    def test_each_published_input_reports_its_own_validation_error(self):
        cases = json.loads((ROOT / "tests/contracts/invalid-tool-inputs.json").read_text())
        with core_gateway(anon_rate_limit=300) as base:
            with urlopen(base + "/v1/tools", timeout=10) as response:
                tools = json.load(response)
            for tool, spec in tools.items():
                inputs = spec["inputs"]
                valid = {f["name"]: cases["requiredValues"][f["name"]] for f in inputs
                         if f.get("required") and f["name"] != "environment"}
                for field in inputs:
                    name = field["name"]
                    with self.subTest(tool=tool, field=name):
                        case = cases["fields"].get(name) or cases["types"][field["type"]]
                        payload = {**valid, "environment": ENVIRONMENT, name: case["value"]}
                        req = Request(f"{base}/api/v1/{tool}", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                        with urlopen(req, timeout=30) as response:
                            self.assertEqual(response.status, 200)
                            result = json.load(response)
                        self.assertEqual(result.get("user_error"), "invalid args: " + name + ": " +
                                         case.get("http", case["error"]), result)
            accepted = self.run_tool(base, "check", "theorem stillReady : True := trivial")
            self.assertIs(accepted.get("okay"), True, accepted)

    def test_integer_arguments_through_the_compiled_worker(self):
        source = "theorem first : True := trivial\ntheorem last : True := first"
        with core_gateway() as base:
            for indices in ([-1], [-1.0]):
                with self.subTest(indices=indices):
                    result = self.run_tool(base, "extract_decls", source, indices=indices, verbosity=1.0, global_options={"maxRecDepth": 432.0})
                    self.assertEqual(set(result.get("documents", {})), {"last"}, result)
            for options, error in [
                ({"verbosity": 1.5}, "invalid args: verbosity: Nat expected"),
                ({"indices": [0.5]}, "invalid args: indices: List[Int] expected"),
                ({"global_options": {"maxRecDepth": 3.5}}, "invalid args: global_options: option 'maxRecDepth' expects a natural number"),
            ]:
                with self.subTest(options=options):
                    self.assertEqual(self.run_tool(base, "extract_decls", source, **options).get("user_error"), error)

    def test_fractional_deadline_and_followup_proof(self):
        with core_gateway() as base:
            warm = self.run_tool(base, "check", "theorem warm : True := trivial", timeout_seconds=5)
            self.assertIs(warm.get("okay"), True, warm)
            source = "\n".join(f"theorem entry{i} : True := trivial" for i in range(200))
            timed_out = self.run_tool(base, "check", source, timeout_seconds=0.0001)
            self.assertEqual(timed_out.get("error_type"), "LeanTimeout", timed_out)
            self.assertEqual(timed_out["error"], "lean worker timeout after 0.0s")
            after = self.run_tool(base, "check", "theorem after : True := trivial", timeout_seconds=5)
            self.assertIs(after.get("okay"), True, after)
            self.assertEqual(after["failed_declarations"], [])

    def test_extract_anonymous_instance_by_returned_name(self):
        definition = "instance : Inhabited (Option Nat) := ⟨some 11⟩\n"
        source = f"import Init\nnamespace Left\n{definition}end Left\nnamespace Right\n{definition}end Right\n"
        with core_gateway() as base:
            extracted = self.run_tool(base, "extract_decls", source)
            self.assertEqual(extracted["lean_messages"]["errors"], [])
            documents = extracted["documents"]
            left, right = sorted(documents, key=lambda name: documents[name]["line_pos"])
            self.assertTrue(left.startswith("Left."), left)
            self.assertTrue(right.startswith("Right."), right)
            short = left.rsplit(".", 1)[1]
            self.assertEqual(right.rsplit(".", 1)[1], short)

            cases = [
                ({"names": [left]}, {left}),
                ({"names": ["_instance_3_0"]}, {left}),
                ({"indices": [0]}, {left}),
                ({"names": [left], "indices": [-1]}, {left, right}),
            ]
            for options, expected in cases:
                with self.subTest(options=options):
                    result = self.run_tool(base, "extract_decls", source, **options)
                    self.assertEqual(set(result.get("documents", {})), expected, result)
                    doc = result["documents"][left]
                    self.assertEqual(doc["type"], extracted["documents"][left]["type"])
                    self.assertEqual(doc["local_type_dependencies"], [])
            ambiguous = self.run_tool(base, "extract_decls", source, names=[short])
            self.assertEqual(ambiguous.get("user_error"), f"Ambiguous name '{short}': matches {left}, {right}")

            parsed = self.run_tool(base, "extract_decls", source, elaborate=False)
            parsed_name = next(name for name, doc in parsed["documents"].items() if doc["line_pos"] == 3)
            selected = self.run_tool(base, "extract_decls", source, elaborate=False, names=[parsed_name])
            self.assertEqual(set(selected.get("documents", {})), {parsed_name}, selected)

            mixed = source + "theorem witness : True := trivial\ntheorem unrelated : True := by exact Nat.zero\n"
            selected = self.run_tool(base, "extract_decls", mixed, names=[left, "witness"])
            self.assertEqual(set(selected.get("documents", {})), {left, "witness"}, selected)
            self.assertEqual(selected["lean_messages"]["errors"], [])
            self.assertFalse(selected["documents"]["witness"]["is_sorry"])

            custom = ('macro "asOne" first:command _second:command : command => pure first\n'
                      "asOne #check Nat #check Int\n")
            for commands in ("", custom):
                with self.subTest(custom_command=bool(commands)):
                    collision = (f"import Init\n{commands}namespace Helpers\n"
                                 f"theorem {short} : True := by exact Nat.zero\n"
                                 f"end Helpers\n{definition}")
                    exact = self.run_tool(base, "extract_decls", collision, names=[short], ignore_imports=False)
                    self.assertEqual(set(exact.get("documents", {})), {short}, exact)
                    self.assertEqual(exact["lean_messages"]["errors"], [], exact)
                    qualified = self.run_tool(base, "extract_decls", collision, names=[f"Helpers.{short}"])
                    self.assertEqual(set(qualified.get("documents", {})), {f"Helpers.{short}"}, qualified)
                    self.assertTrue(qualified["lean_messages"]["errors"], qualified)

    def test_share_reported_instance_selectors_across_tools(self):
        header = "import Init\nclass Weight where\n  value : Nat\n"
        left_body = "instance : Weight := by\n  have spare : True := trivial\n  exact ⟨7⟩\n"
        right = "namespace Right\n" + left_body.replace("⟨7⟩", "⟨9⟩") + "end Right\n"

        def with_left(body):
            return header + "namespace Left\n" + body + "end Left\n" + right

        source = with_left(left_body)
        with core_gateway() as base:
            extracted = self.run_tool(base, "extract_decls", source)
            instances = [(name, row["line_pos"]) for name, row in extracted["documents"].items()
                         if row["kind"] == "instance"]
            left, other = [name for name, _ in sorted(instances, key=lambda item: item[1])]
            opts = {"names": [left], "theorems_only": False}
            selectors = (opts, {**opts, "names": ["_instance_5_0"]}, {**opts, "names": [], "indices": [1]})
            reader = f"example : Weight := {left}\nexample : @Weight.value {other} = 9 := rfl"
            for tool, body, extra in [
                ("theorem2sorry", "instance : Weight := sorry\n", {}),
                ("have2sorry", left_body.replace("True := trivial", "True := sorry"), {}),
                ("simplify_theorems", "instance : Weight := by\n  exact ⟨7⟩\n", {
                    "simplifications": ["remove_unused_haves"],
                }),
            ]:
                for selector in selectors:
                    with self.subTest(tool=tool, selector=selector):
                        result = self.run_tool(base, tool, source, **selector, **extra)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertEqual(result["content"], with_left(body))
                        self.assert_importable(result["content"], reader, "SelectedInstance")

            broken = with_left("instance : Weight := by sorry\n")
            unrelated = "\ntheorem ignored : True := by exact Nat.zero\n"
            checked = self.run_tool(base, "check", broken + unrelated, **opts)
            self.assertIs(checked["okay"], True, checked)
            self.assertEqual(checked["failed_declarations"], [left])
            repaired = self.run_tool(base, "repair_proofs", broken, **opts,
                                     repairs=["apply_terminal_tactics"], terminal_tactics=["exact ⟨7⟩"])
            self.assertIs(repaired["okay"], True, repaired)
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
            self.assertTrue(repaired["content"].endswith(right))
            self.assert_importable(repaired["content"], f"example : @Weight.value {left} = 7 := rfl", "RepairedInstance")

            short = left.rsplit(".", 1)[-1]
            for tool in ("check", "theorem2sorry", "have2sorry", "repair_proofs", "simplify_theorems"):
                with self.subTest(tool=tool):
                    ambiguous = self.run_tool(base, tool, source, names=[short], theorems_only=False)
                    self.assertEqual(ambiguous["user_error"], f"Ambiguous name '{short}': matches {left}, {other}")
                    excluded = self.run_tool(base, tool, source, names=[left])
                    self.assertEqual(excluded["user_error"], f"No declaration named '{left}' found")

    def test_replay_anonymous_examples_and_select_them_by_returned_position(self):
        source = ("import Init\r\nnamespace Demo\r\ndef αseed : Nat := 2\r\n"
                  "example : Nat := αseed\r\nset_option pp.universes true in\r\n"
                  "  example : αseed = 2 := by rfl\r\nend Demo")
        with core_gateway() as base:
            docs = self.run_tool(base, "extract_decls", source)["documents"]
            examples = {name: doc for name, doc in docs.items() if doc["kind"] == "example"}
            self.assertEqual(set(examples), {"_example_4_0", "_example_6_2"})
            for name, doc in examples.items():
                with self.subTest(example=name):
                    self.assertIn("def αseed", doc["content"])
                    self.assertIn(doc["declaration"], doc["content"])
                    replay = self.run_tool(base, "check", doc["content"])
                    self.assertIs(replay["okay"], True, replay)
                    self.assertEqual(replay["lean_messages"]["errors"], [])
                    selection = self.run_tool(base, "extract_decls", source, names=[name])["documents"]
                    self.assertEqual(list(selection), [name])
                    self.assertEqual(selection[name]["content"], "")
                    self.assertEqual(selection[name]["type"], doc["type"])
                    self.assertEqual(selection[name]["local_value_dependencies"], ["Demo.αseed"])

    def test_select_declarations_by_the_names_returned_by_lean(self):
        source = """namespace Outer.Inner
section localSection
theorem α₁ : True := trivial
theorem «dot.name» : True := trivial
end localSection
theorem _root_.rootAnswer : True := trivial
end Outer.Inner
namespace Other
theorem α₁ : True := trivial
end Other"""
        with core_gateway() as base:
            names = ("Outer.Inner.α₁", "Outer.Inner.«dot.name»", "rootAnswer", "Other.α₁")
            for elaborate in (True, False):
                with self.subTest(elaborate=elaborate):
                    result = self.run_tool(base, "extract_decls", source, elaborate=elaborate)
                    self.assertEqual(set(result.get("documents", {})), set(names), result)
                for name in names:
                    with self.subTest(elaborate=elaborate, name=name):
                        selected = self.run_tool(base, "extract_decls", source, names=[name], elaborate=elaborate)
                        self.assertEqual(set(selected.get("documents", {})), {name}, selected)
            ambiguous = self.run_tool(base, "extract_decls", source, names=["α₁"])
            self.assertEqual(ambiguous.get("user_error"), "Ambiguous name 'α₁': matches Outer.Inner.α₁, Other.α₁")
            parsed = self.run_tool(base, "extract_decls", source + "\n#check doesNotExist", elaborate=False)
            self.assertEqual(parsed["lean_messages"]["errors"], [])

    def test_large_named_selection_checks_only_requested_proofs_in_source_order(self):
        count = 128
        bodies = ("sorry", "by exact Nat.zero", "trivial", "by exact Nat.zero")
        source = (
            "import Init\nnamespace Batch.Inner\n"
            + "".join(f"theorem «claim.{i}» : True := {bodies[i % 4]}\n" for i in range(count))
            + "theorem tail : True := sorry\nend Batch.Inner\n"
        )
        names = [
            f"{'Batch.' if i % 4 == 2 else ''}Inner.«claim.{i}»"
            for i in reversed(range(0, count, 2))
        ]
        failed = [f"Batch.Inner.«claim.{i}»" for i in range(0, count, 4)] + ["Batch.Inner.tail"]
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    checked = self.run_tool(base, "check", source, names=names, indices=[-1],
                                            ignore_imports=ignore_imports)
                    self.assertIs(checked["okay"], True, checked)
                    self.assertEqual(checked["lean_messages"]["errors"], [])
                    self.assertEqual(checked["failed_declarations"], failed)

    def test_crlf_edits_keep_the_source_and_parser_positions_in_sync(self):
        with core_gateway() as base:
            lines = ["namespace Ω", "theorem α₁ : True := by", "  skip", "  trivial", "end Ω", ""]
            for eol in ("\n", "\r\n"):
                for header in ("import Init", "import Other"):
                    with self.subTest(eol=eol, header=header):
                        source = eol.join([header, "", *lines])
                        result = self.run_tool(base, "simplify_theorems", source,
                                               simplifications=["remove_unused_tactics"])
                        self.assertEqual(result["lean_messages"]["errors"], [])
                        self.assertEqual(result["simplification_stats"]["remove_unused_tactics"], 1)
                        expected = result["content"].split(eol)
                        self.assertEqual(expected[0], "import Init")
                        self.assertEqual(expected[expected.index("namespace Ω"):], [*lines[:2], *lines[3:]])
                        self.assertEqual(result["content"].count("\n"), len(expected) - 1)

                        proof = self.run_tool(base, "verify_proof", result["content"],
                                              formal_statement=source)
                        self.assertIs(proof.get("okay"), True, proof)
                        self.assertEqual(proof["failed_declarations"], [])

            source = "\r\n".join(["import Init", "", *lines])
            extract = self.run_tool(base, "extract_decls", source)
            doc = extract["documents"]["Ω.α₁"]
            self.assertEqual((doc["line_pos"], doc["end_line_pos"]), (4, 6))
            self.assertEqual(doc["declaration"], "\n".join(lines[1:4]))
            broken = self.run_tool(base, "check", source.replace("  trivial", "  exact false"))
            self.assertIs(broken["okay"], False)
            self.assertEqual(len(broken["lean_messages"]["errors"]), 1)
            self.assertTrue(broken["lean_messages"]["errors"][0].startswith("-:6:2-6:13: error:"))

            mixed = "import Init\r\nnamespace Ω\ntheorem α₁ : True := by\r\n  skip\n  trivial\r\nend Ω\n"
            result = self.run_tool(base, "simplify_theorems", mixed, simplifications=["remove_unused_tactics"])
            self.assertEqual(result["content"], mixed.replace("  skip\n", ""))
            self.assertEqual(result["simplification_stats"]["remove_unused_tactics"], 1)

    def test_verifier_compares_opaque_bodies_and_identifies_the_changed_declaration(self):
        formal = ("namespace Demo\nopaque amount : Nat := 2\n"
                  "theorem downstream : amount = amount := by sorry\nend Demo")
        with core_gateway() as base:
            for body, def_eq, expected_diagnostic in [
                ("3", True, "expected value 2, got 3"),
                ("1 + 1", True, None),
                ("1 + 1", False, "expected value 2, got 1 + 1"),
            ]:
                with self.subTest(body=body, def_eq=def_eq):
                    candidate = formal.replace(":= 2", ":= " + body).replace("by sorry", "rfl")
                    result = self.run_tool(base, "verify_proof", candidate, formal_statement=formal, use_def_eq=def_eq)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertIs(result["okay"], expected_diagnostic is None)
                    self.assertEqual(result["failed_declarations"], ["Demo.amount"] if expected_diagnostic else [])
                    expected = [] if expected_diagnostic is None else [
                        "Definition 'Demo.amount' does not match expected signature: " + expected_diagnostic]
                    self.assertEqual(result["tool_messages"]["errors"], expected)

    def test_proof_signatures_keep_aliased_and_polymorphic_answers_abstract(self):
        for definitions, filled, original, equivalent, specialized, proof in (
            ("def answer : Nat := sorry\nabbrev via : Nat := answer\ndef fixed : Nat := via\n",
             "def answer : Nat := 0\nabbrev via : Nat := answer\ndef fixed : Nat := via\n",
             "fixed = 0", "answer = 0", "0 = 0", "rfl"),
            ("def answer.{u} (α : Type u) (a : α) : α := sorry\n",
             "def answer.{v} (α : Type v) (a : α) : α := a\n",
             "answer Nat 0 = 0 ∧ answer Type Nat = Nat",
             "(fun n : Nat => n) (answer Nat 0) = 0 ∧ answer Type Nat = Nat",
             "answer Nat 0 = 0 ∧ Nat = Nat", "⟨rfl, rfl⟩"),
        ):
            formal = definitions + f"theorem claim : {original} := sorry\n"
            with core_gateway() as base:
                for signature, def_eq, accepted in (
                    (original, False, True), (equivalent, True, True),
                    (equivalent, False, False), (specialized, True, False),
                ):
                    with self.subTest(signature=signature, def_eq=def_eq):
                        candidate = filled + f"theorem claim : {signature} := {proof}\n"
                        result = self.run_tool(base, "verify_proof", candidate, formal_statement=formal,
                                               use_def_eq=def_eq)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertIs(result["okay"], accepted, result)
                        self.assertEqual(result["failed_declarations"], [] if accepted else ["claim"], result)
                        errors = result["tool_messages"]["errors"]
                        if accepted:
                            self.assertEqual(errors, [])
                            self.assert_importable(result["content"], f"example : {original} := claim\n",
                                                   "VerifiedAnswer")
                        else:
                            self.assertEqual(len(errors), 1, result)
                            self.assertTrue(errors[0].startswith("Theorem 'claim' does not match expected signature"),
                                            errors)

    def test_disproof_quantifies_dependent_answers_and_preserves_fixed_definitions(self):
        fixed = "def next (n : Nat) : Nat := n + 1\n"
        formal = (fixed + "def bound : Nat := sorry\ndef item : Fin (next bound) := sorry\n"
                  "theorem claim : item ≠ item := sorry")
        disproof = "theorem claim : ∀ (n : Nat) (x : Fin (next n)), ¬ (x ≠ x) := fun _ _ h => h rfl"
        with core_gateway() as base:
            for increment, failed in [(1, []), (2, ["next"])]:
                with self.subTest(increment=increment):
                    result = self.run_tool(base, "verify_proof", fixed.replace("+ 1", f"+ {increment}") + disproof,
                                           formal_statement=formal, verify_negation=True)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertIs(result["okay"], False)
                    self.assertEqual(result["failed_declarations"], failed + ["bound", "item", "claim"])
                    negation = result["negation"]
                    self.assertIs(negation["okay"], not failed)
                    self.assertEqual(negation["failed_declarations"], failed)
                    self.assertEqual(len(negation["tool_messages"]["errors"]), len(failed))

    def test_disproof_uses_formal_aliases_and_retains_answer_independent_definitions(self):
        fixed = "def step (n : Nat) := n + 1\n"
        formal = (fixed + "def bound : Nat := sorry\nprivate def offset := step bound\n"
                  "abbrev index := offset\ndef item : Fin index := sorry\nabbrev element := item\n"
                  "theorem claim : element.val ≠ element.val := sorry\n")
        proposition = "∀ (n : Nat) (x : Fin (step n)), ¬ (x.val ≠ x.val)"
        proof = f"theorem claim : {proposition} := fun _ _ h => h rfl\n"
        with core_gateway() as base:
            for candidate, failed in (
                (fixed + proof, []),
                (fixed + proof.replace("step n", "step (n + 1)"), ["claim"]),
                (fixed.replace("+ 1", "+ 2") + proof, ["step"]),
            ):
                with self.subTest(candidate=candidate):
                    result = self.run_tool(base, "verify_proof", candidate, formal_statement=formal, verify_negation=True)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertIs(result["okay"], False, result)
                    self.assertIn("bound", result["failed_declarations"])
                    negation = result["negation"]
                    self.assertIs(negation["okay"], not failed, result)
                    self.assertEqual(negation["failed_declarations"], failed, result)
                    self.assertEqual(len(negation["tool_messages"]["errors"]), len(failed), result)
                    if not failed:
                        self.assert_importable(result["content"], f"example : {proposition} := claim\n", "Disproof")

    def test_statement_axioms_used_indirectly_must_retain_their_exact_types(self):
        formal = ("abbrev AnswerSort := Type\naxiom Input : AnswerSort\naxiom point : Input\n"
                  "axiom impossible : Input → False\ntheorem claim : False := sorry")
        with core_gateway() as base:
            for carrier, accepted in [("AnswerSort", True), ("Type", False)]:
                with self.subTest(carrier=carrier):
                    candidate = formal.replace("Input : AnswerSort", "Input : " + carrier).replace(":= sorry", ":= impossible point")
                    result = self.run_tool(base, "verify_proof", candidate, formal_statement=formal, allow_statement_axioms=True)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertIs(result["okay"], accepted, result)
                    self.assertEqual(result["failed_declarations"], [] if accepted else ["claim"])
                    if not accepted:
                        self.assertTrue(any("Axiom 'Input'" in e for e in result["tool_messages"]["errors"]))
            unrelated = self.run_tool(base, "verify_proof", "axiom other : False\ntheorem claim : False := other",
                                      formal_statement="axiom declared : False\ntheorem claim : False := sorry",
                                      allow_statement_axioms=True)
            self.assertIs(unrelated["okay"], False)
            self.assertEqual(unrelated["failed_declarations"], ["claim"])

    def test_verifier_keeps_assumptions_and_generated_proofs_in_large_documents(self):
        count = 128
        header = (
            "import Init\n"
            'macro "emitClaim" name:ident "from" proof:term : command =>\n'
            "  `(theorem $name : True := $proof)\n"
            "namespace Premises\nabbrev Claim := True\n"
            + "".join(f"axiom premise{i} : Claim\n" for i in range(count))
        )
        formal = header + "theorem earlier : True := sorry\nemitClaim generated from (by sorry)\nend Premises\n"
        candidate = (
            header + f"theorem earlier : True := premise0\nemitClaim generated from premise{count - 1}\n"
            "end Premises\n"
        )
        changed = candidate.replace(f"axiom premise{count - 1} : Claim", f"axiom premise{count - 1} : True")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    options = {"formal_statement": formal, "ignore_imports": ignore_imports,
                               "allow_statement_axioms": True}
                    accepted = self.run_tool(base, "verify_proof", candidate, **options)
                    self.assertIs(accepted["okay"], True, accepted)
                    self.assertEqual(accepted["failed_declarations"], [])
                    rejected = self.run_tool(base, "verify_proof", changed, **options)
                    self.assertIs(rejected["okay"], False, rejected)
                    self.assertEqual(rejected["lean_messages"]["errors"], [])
                    self.assertEqual(rejected["failed_declarations"], ["Premises.generated"])
                    self.assertTrue(any(f"Axiom 'Premises.premise{count - 1}'" in error
                                        for error in rejected["tool_messages"]["errors"]))

    def test_extracted_type_hashes_deduplicate_polymorphic_matches_across_files(self):
        def theorem(name, u, v, alternative="b = b"):
            return (f"theorem {name}.{{{u},{v}}} (α : Type {u}) (β : Type {v}) (a : α) (b : β) (p : Bool) : "
                    f"(match p with | true => a = a | false => {alternative}) := by cases p <;> first | rfl | trivial")

        with core_gateway() as base:
            def extract(tool, name, u, v, alternative="b = b"):
                result = self.run_tool(base, tool, theorem(name, u, v, alternative),
                                       delab_options={"pp.universes": True})
                self.assertEqual(result["lean_messages"]["errors"], [])
                document = result["documents"][name]
                self.assertIn("Type " + u, document["type"])
                self.assertIn("Type " + v, document["type"])
                return document["type_hash"], document["unfolded_type_hash"]

            original = extract("extract_theorems", "firstProof", "u", "v")
            renamed = extract("extract_decls", "firstProof", "x", "y")
            self.assertEqual(renamed, original)
            _, other_file = extract("extract_theorems", "anotherProof", "x", "y")
            self.assertEqual(other_file, original[1])
            _, different = extract("extract_theorems", "anotherProof", "x", "y", "True")
            self.assertNotEqual(different, other_file)

    def test_verifier_checks_indexed_constructors_and_dependent_answer_types(self):
        inductive = ("inductive Packet.{u} (α : Type u) : Nat → Type u where\n"
                     "  | empty : Packet α 0\n  | wrap (value : α) : Packet α 1")
        open_answer = ("def Answer : Type := sorry\ndef witness : Answer := sorry\n"
                       "theorem claim : witness ≠ witness := sorry")
        with core_gateway() as base:
            for source, accepted in [
                (inductive.replace(".{u}", ".{v}").replace("Type u", "Type v"), True),
                (inductive.replace("Packet α 1", "Packet α 2"), False),
                (inductive.replace("value : α", "value : Option α"), False),
            ]:
                with self.subTest(constructor=source):
                    result = self.run_tool(base, "verify_proof", source, formal_statement=inductive)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertIs(result["okay"], accepted, result)
                    self.assertEqual(result["failed_declarations"], [] if accepted else ["Packet"])
                    if not accepted:
                        self.assertIn("Definition 'Packet.wrap' does not match expected signature", result["tool_messages"]["errors"][0])

            for bound, accepted in [("α", True), ("Option α", False)]:
                with self.subTest(answer_type=bound):
                    proof = f"theorem claim : ∀ (α : Type) (a : {bound}), ¬ (a ≠ a) := fun _ _ h => h rfl"
                    result = self.run_tool(base, "verify_proof", proof, formal_statement=open_answer, verify_negation=True)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertIs(result["okay"], False, result)
                    self.assertIs(result["negation"]["okay"], accepted, result)
                    self.assertEqual(result["negation"]["failed_declarations"], [] if accepted else ["claim"])

    def test_verifier_preserves_importable_theorems(self):
        formal = "import Init\nnamespace Proofs\ntheorem published : True := sorry\nend Proofs\n"
        public = formal.replace("sorry", "True.intro")
        private = public.replace("theorem published", "private theorem published")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    accepted = self.run_tool(base, "verify_proof", public, formal_statement=formal,
                                             ignore_imports=ignore_imports)
                    self.assertIs(accepted["okay"], True, accepted)
                    self.assert_importable(accepted["content"], "example : True := Proofs.published\n",
                                           "VerifiedPublicProof")
                    rejected = self.run_tool(base, "verify_proof", private, formal_statement=formal,
                                             ignore_imports=ignore_imports)
                    self.assertEqual(rejected["lean_messages"]["errors"], [])
                    self.assertIs(rejected["okay"], False, rejected)
                    self.assertEqual(rejected["failed_declarations"], ["Proofs.published"])
                    self.assertEqual(rejected["tool_messages"]["errors"], [
                        "Visibility mismatch for 'Proofs.published': candidate declaration is private but expected public",
                    ])

    def test_verifier_checks_axioms_of_imported_module_theorems(self):
        dependency = ("module\npublic import Init\n"
                      "private axiom fixtureAssumption : False\n"
                      "public theorem proved (x y : Nat) : x + y = y + x := Nat.add_comm x y\n"
                      "public theorem assumed : False := fixtureAssumption\n"
                      "public theorem incomplete : True := sorry\n")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "ImportedProofs.lean").write_text(dependency, encoding="utf-8")
            env = dict(os.environ, LEAN_PATH=tmp)
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            command = ["lean", "-o", "ImportedProofs.olean", "ImportedProofs.lean"]
            options = {}
            public = "public "
            build = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=30)
            output = build.stdout + build.stderr
            if "keyword is experimental" in output:
                command.insert(1, "-Dexperimental.module=true")
                options["experimental.module"] = True
                build = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=30)
                output = build.stdout + build.stderr
            if "ImportedProofs.lean:2:0: error: unexpected identifier; expected command" in output:
                public = ""
                (folder / "ImportedProofs.lean").write_text(dependency.replace("public ", ""), encoding="utf-8")
                build = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=30)
                output = build.stdout + build.stderr
            self.assertEqual(build.returncode, 0, output)
            with core_gateway(lean_path=folder) as base:
                header = f"module\n{public}import ImportedProofs\n"
                for source, error in [
                    ("theorem claim (x y : Nat) : x + y = y + x := proved x y", None),
                    ("theorem claim : False := assumed", "fixtureAssumption"),
                    ("theorem claim : True := incomplete", "incomplete (uses 'sorry' or has errors)"),
                ]:
                    with self.subTest(source=source):
                        formal = header + public + source.split(":=", 1)[0] + ":= sorry\n"
                        result = self.run_tool(base, "verify_proof", header + public + source, formal_statement=formal,
                                               ignore_imports=False, global_options=options)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertIs(result["okay"], error is None, result)
                        self.assertEqual(result["failed_declarations"], [] if error is None else ["claim"])
                        diagnostics = result["tool_messages"]["errors"]
                        if error is None:
                            self.assertEqual(diagnostics, [])
                        else:
                            self.assertTrue(any(error in diagnostic for diagnostic in diagnostics), result)
                statement = header + public + "theorem claim : False := "
                hidden = self.run_tool(base, "verify_proof", statement + "fixtureAssumption",
                                       formal_statement=statement + "sorry", ignore_imports=False,
                                       global_options=options)
                self.assertIs(hidden["okay"], False, hidden)
                self.assertTrue(any("fixtureAssumption" in error for error in hidden["lean_messages"]["errors"]),
                                hidden)
                for claim, tactic, outcome in [
                    ("(2 : Nat) + 3 ≠ 3 + 2", "exact fun h => h (proved 2 3)", "negation_proved"),
                    ("True", "exact fun _ => assumed", "inconclusive"),
                ]:
                    with self.subTest(disproof=claim):
                        source = header + public + f"theorem claim : {claim} := sorry\n"
                        disproof = self.run_tool(base, "disprove", source, terminal_tactics=[tactic],
                                                 ignore_imports=False, global_options=options)
                        self.assertEqual(disproof["lean_messages"]["errors"], [])
                        self.assertEqual(disproof["disproof_outcomes"], {"claim": outcome})

    def test_verifier_identifies_a_changed_universe_signature(self):
        with core_gateway() as base:
            for kind, name, formal, candidate in [
                ("Definition", "Item", "def Item := Nat", "def Item.{u} (α : Type u) := α"),
                ("Theorem", "item", "theorem item : True := trivial", "theorem item.{u} (_ : Type u) : True := trivial"),
            ]:
                with self.subTest(kind=kind):
                    result = self.run_tool(base, "verify_proof", candidate, formal_statement=formal)
                    self.assertIs(result["okay"], False)
                    self.assertEqual(result["failed_declarations"], [name])
                    self.assertEqual(result["tool_messages"]["errors"],
                                     [f"{kind} '{name}' does not match expected signature: universe parameters differ"])

    def test_repeated_term_holes_respect_duplicate_merging(self):
        source = "import Init\ntheorem answer : True ∧ True := by\n  constructor <;> exact (sorry)\n"
        with core_gateway() as base:
            for merge in (False, True):
                with self.subTest(merge_duplicates=merge):
                    lifted = self.run_tool(base, "sorry2lemma", source, reconstruct_callsite=True,
                                           include_whole_context=False, extract_errors=False, merge_duplicates=merge)
                    self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
                    names = ["answer.sorried"] if merge else ["answer.sorried", "answer.sorried_1"]
                    self.assertEqual(lifted["lemma_names"], names)
                    complete = lifted["content"].replace(":= sorry", ":= True.intro")
                    verdict = self.run_tool(base, "verify_proof", complete, formal_statement=source)
                    self.assertIs(verdict["okay"], True, verdict)
                    self.assertEqual(verdict["failed_declarations"], [])

    def test_verify_each_stage_of_a_selected_repair(self):
        with core_gateway() as base:
            formal = "namespace Demo\ntheorem one : True := by sorry\ntheorem two : True := by sorry\nend Demo\n"
            candidate = formal
            for name, remaining in [("Demo.one", ["Demo.two"]), ("Demo.two", [])]:
                with self.subTest(name=name):
                    repaired = self.run_tool(base, "repair_proofs", candidate, names=[name],
                                             repairs=["apply_terminal_tactics"], terminal_tactics=["rfl", "trivial"])
                    self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
                    self.assertEqual(repaired["lean_messages"]["errors"], [])
                    candidate = repaired["content"]
                    verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=formal)
                    self.assertEqual(verdict["failed_declarations"], remaining)
                    self.assertIs(verdict["okay"], not remaining)
            changed = candidate.replace("theorem two : True := by trivial", "theorem two : 0 = 0 := rfl")
            verdict = self.run_tool(base, "verify_proof", changed, formal_statement=formal)
            self.assertIs(verdict["okay"], False)
            self.assertEqual(verdict["failed_declarations"], ["Demo.two"])

    def test_repair_enables_implicit_binders_only_for_the_selected_declaration(self):
        header = "import Init\nset_option autoImplicit false\nnamespace Demo\n"
        theorem = "theorem identityEq (a : α) : a = a := rfl\n"
        tail = "theorem ordinary : True := trivial\nend Demo\n"
        with core_gateway() as base:
            repaired = self.run_tool(base, "repair_proofs", header + theorem + tail,
                                     names=["Demo.identityEq"], repairs=["enable_autoImplicit"])
            self.assertIs(repaired["okay"], True, repaired)
            self.assertEqual(repaired["repair_stats"]["enable_autoImplicit"], 1)
            self.assertEqual(repaired["content"], header + "set_option autoImplicit true in\n" + theorem + tail)
            consumer = "example : 7 = 7 := Demo.identityEq 7\nexample : True := Demo.ordinary\n"
            checked = self.run_tool(base, "check", repaired["content"] + consumer)
            self.assertIs(checked["okay"], True, checked)
            self.assertEqual(checked["lean_messages"]["errors"], [])

    def test_repair_replaces_only_the_active_command_local_option(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "repair an implicit binder under a command-local option")
        args = case["args"]
        with core_gateway() as base:
            repaired = self.run_tool(base, case["tool"], args["content"], names=args["names"],
                                     repairs=args["repairs"])
            self.assertIs(repaired["okay"], True, repaired)
            self.assertEqual(repaired["repair_stats"]["enable_autoImplicit"], 1)
            expected = args["content"].replace("/- keep α -/ false", "/- keep α -/ true")
            self.assertEqual(repaired["content"], expected)
            verdict = self.run_tool(base, "verify_proof", repaired["content"] + case["consumer"],
                                    formal_statement=case["formal_statement"])
            self.assertIs(verdict["okay"], True, verdict)
            repeated = self.run_tool(base, case["tool"], repaired["content"], names=args["names"],
                                     repairs=args["repairs"])
            self.assertEqual(repeated["content"], expected)
            self.assertEqual(repeated["repair_stats"]["enable_autoImplicit"], 0)

    def test_indexed_proof_edits_respect_duplicate_declaration_positions(self):
        header = "import Init\n"
        cases = [
            ("repair_proofs", "sorry", "by trivial",
             {"repairs": ["apply_terminal_tactics"], "terminal_tactics": ["trivial"]}),
            ("simplify_theorems", "by\n  skip\n  trivial", "by\n  trivial",
             {"simplifications": ["remove_unused_tactics"]}),
        ]
        with core_gateway() as base:
            for tool, body, changed, args in cases:
                declaration = "theorem duplicate : True := "
                original = declaration + body + "\n"
                source = header + original + original
                for index in (0, 1):
                    with self.subTest(tool=tool, index=index):
                        result = self.run_tool(base, tool, source, indices=[index], **args)
                        self.assertTrue(result["lean_messages"]["errors"], result)
                        if index == 0:
                            self.assertEqual(result["content"], header + declaration + changed + "\n" + original)
                        else:
                            self.assertTrue(result["content"].startswith(header + original), result)

    def test_repair_preserves_the_selected_example_after_removing_an_option(self):
        header = "import Init\n"
        example = "example : True := sorry\n"
        source = header + "set_option eurekaUnknownExampleOption true\n" + example + example
        with core_gateway() as base:
            result = self.run_tool(base, "repair_proofs", source, indices=[1], theorems_only=False,
                                   repairs=["remove_unknown_options", "apply_terminal_tactics"],
                                   terminal_tactics=["trivial"])
            self.assertIs(result["okay"], True, result)
            self.assertEqual(result["content"], header + example + "example : True := by trivial\n")
            self.assertEqual(result["repair_stats"]["remove_unknown_options"], 1)
            self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)

    def test_terminal_repairs_at_separate_holes_and_unfinished_blocks(self):
        with core_gateway() as base:
            for label, body, expected, count in [
                ("tactic holes", "by\n  constructor\n  · sorry\n  · sorry",
                 "by\n  constructor\n  · trivial\n  · trivial", 2),
                ("term holes", "⟨sorry, sorry⟩", "⟨by trivial, by trivial⟩", 2),
                ("open goals", "by constructor", "by constructor; all_goals trivial", 1),
                ("nested blocks", "by\n  constructor\n  · skip\n  · skip",
                 "by\n  constructor\n  · skip; trivial\n  · skip; trivial", 2),
            ]:
                with self.subTest(label=label):
                    header = "import Init\nnamespace Demo\ntheorem pair : True ∧ True := "
                    tail = "\nend Demo\n"
                    src = header + body + tail
                    repaired = self.run_tool(base, "repair_proofs", src, names=["Demo.pair"],
                                             repairs=["apply_terminal_tactics"], terminal_tactics=["skip", "trivial"])
                    self.assertIs(repaired["okay"], True, repaired["tool_messages"])
                    self.assertEqual(repaired["content"], header + expected + tail)
                    self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], count)
                    verdict = self.run_tool(base, "verify_proof", repaired["content"], formal_statement=src.replace(body, "sorry"))
                    self.assertIs(verdict["okay"], True, verdict)
                    self.assertEqual(verdict["failed_declarations"], [])

    def test_nested_open_blocks_can_be_repaired_in_two_stages(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in catalog["additional_cases"]
                 if case["name"] == "repair nested open tactic blocks at a shared boundary")
        args = case["args"]
        with core_gateway() as base:
            staged = self.run_tool(base, case["tool"], args["content"], repairs=["insert_sorries"])
            self.assertIs(staged["okay"], True, staged)
            self.assertEqual(staged["repair_stats"]["insert_sorries"], 3)
            incomplete = self.run_tool(base, "verify_proof", staged["content"],
                                       formal_statement=case["formal_statement"])
            self.assertEqual(incomplete["failed_declarations"], ["nesting"])
            repaired = self.run_tool(base, case["tool"], staged["content"],
                                     repairs=["apply_terminal_tactics"],
                                     terminal_tactics=args["terminal_tactics"])
            self.assertIs(repaired["okay"], True, repaired)
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 3)
            self.assertIn(case["contains"], repaired["content"])
            verified = self.run_tool(base, "verify_proof", repaired["content"],
                                     formal_statement=case["formal_statement"])
            self.assertIs(verified["okay"], True, verified)
        self.assert_importable(repaired["content"], case["consumer"], "NestedTacticRepair")

    def test_repair_removes_nested_unknown_options_in_one_call(self):
        source = ("import Init\n"
                  "theorem term : True := set_option fakeOuter true in "
                  "set_option maxRecDepth 256 in set_option fakeInner true in trivial\n"
                  "theorem tactic : True := by\n"
                  "  set_option fakeOuter true in\n"
                  "    set_option fakeInner true in\n"
                  "      trivial\n")
        expected = ("import Init\n"
                    "theorem term : True := set_option maxRecDepth 256 in trivial\n"
                    "theorem tactic : True := by\n"
                    "  trivial\n")
        with core_gateway() as base:
            result = self.run_tool(base, "repair_proofs", source, repairs=["remove_unknown_options"])
            self.assertEqual(result["repair_stats"]["remove_unknown_options"], 4, result)
            self.assertEqual(result["content"], expected)
            self.assertIs(result["okay"], True)
            verdict = self.run_tool(base, "verify_proof", result["content"],
                                    formal_statement="theorem term : True := sorry\ntheorem tactic : True := sorry")
            self.assertIs(verdict["okay"], True, verdict)

            failing = ("import Init\n"
                       "theorem untouched : True := by\n"
                       "  set_option maxRecDepth 256 in\n"
                       "    fail \"Unknown option `pretend`\"\n")
            untouched = self.run_tool(base, "repair_proofs", failing, repairs=["remove_unknown_options"])
            self.assertEqual(untouched["content"], failing)
            self.assertEqual(untouched["repair_stats"]["remove_unknown_options"], 0)
            self.assertIs(untouched["okay"], False)
            self.assertIn("Unknown option `pretend`", untouched["lean_messages"]["errors"][0])

    def test_option_repairs_leave_unselected_declarations_for_a_second_request(self):
        header = "import Init\nnamespace ScopedOptions\n"
        first = "def chosen : Nat := 7\n"
        second = "def neighbor : Nat := 9\n"
        other = "def neighbor : Nat := set_option eurekaUnknownNeighbor true in 9\n"
        end = "end ScopedOptions\n"
        source = (header + "set_option eurekaUnknownFile true\n"
                  "set_option eurekaUnknownCommand true in\n" + first + other + end)
        with core_gateway() as base:
            staged = self.run_tool(base, "repair_proofs", source, names=["ScopedOptions.chosen"],
                                    theorems_only=False, repairs=["remove_unknown_options"])
            self.assertIs(staged["okay"], False, staged)
            self.assertEqual(staged["content"], header + first + other + end)
            self.assertEqual(staged["repair_stats"]["remove_unknown_options"], 2)
            self.assertEqual(len(staged["lean_messages"]["errors"]), 1)
            self.assertIn("eurekaUnknownNeighbor", staged["lean_messages"]["errors"][0])
            completed = self.run_tool(base, "repair_proofs", staged["content"], indices=[1],
                                       theorems_only=False, repairs=["remove_unknown_options"])
            self.assertIs(completed["okay"], True, completed)
            self.assertEqual(completed["repair_stats"]["remove_unknown_options"], 1)
            self.assertEqual(completed["content"], header + first + second + end)
        self.assert_importable(completed["content"], "example : ScopedOptions.chosen + ScopedOptions.neighbor = 16 := rfl",
                               "OptionSelection")

    def test_terminal_repair_of_an_applied_hole(self):
        source = "import Init\ntheorem applied : True := (sorry : True → True) (sorry : True)\n"
        with core_gateway() as base:
            repaired = self.run_tool(base, "repair_proofs", source, repairs=["apply_terminal_tactics"], terminal_tactics=["simp"])
            self.assertIs(repaired["okay"], True, repaired["tool_messages"])
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 2)
            self.assertEqual(repaired["content"], source.replace("sorry", "by simp"))
            verdict = self.run_tool(base, "verify_proof", repaired["content"], formal_statement=source)
            self.assertIs(verdict["okay"], True, verdict)

    def test_only_the_selected_member_of_a_mutual_block_changes(self):
        source = ("import Init\nmutual\n  theorem lone : True := sorry\n"
                  "  theorem pair : True ∧ True := ⟨sorry, sorry⟩\nend\n")
        expected = source.replace("⟨sorry, sorry⟩", "⟨by trivial, by trivial⟩")
        with core_gateway() as base:
            for selection in [{"names": ["pair"]}, {"indices": [-1]}]:
                with self.subTest(selection=selection):
                    repaired = self.run_tool(base, "repair_proofs", source, **selection,
                                             repairs=["apply_terminal_tactics"], terminal_tactics=["trivial"])
                    self.assertIs(repaired["okay"], True, repaired["tool_messages"])
                    self.assertEqual(repaired["content"], expected)
                    self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 2)

    def test_terminal_repair_preserves_goal_and_term_boundaries(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        nested, = (case["args"] for case in contract["additional_cases"]
                   if case["name"] == "repair nested tactic and function argument holes")
        options = nested.copy()
        nested_source = options.pop("content")
        statement = "theorem answer : (True ∧ True) ∧ (True ∧ True)"
        source = f"import Init\n{statement} := by\n  constructor\n"
        with core_gateway() as base:
            result = self.run_tool(base, "repair_proofs", nested_source, **options)
            self.assertIs(result["okay"], True, result)
            self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 2)
            self.assert_importable(result["content"], "example : True := answer.2\n", "RepairedNestedProof")

            for tactic in ("constructor\nall_goals trivial", "constructor; all_goals trivial"):
                with self.subTest(tactic=tactic):
                    result = self.run_tool(base, "repair_proofs", source, repairs=["apply_terminal_tactics"],
                                           terminal_tactics=[tactic])
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
                    self.assertIn(f"all_goals (\n{tactic}\n)", result["content"])
                    verdict = self.run_tool(base, "verify_proof", result["content"],
                                            formal_statement=f"{statement} := sorry\n")
                    self.assertIs(verdict["okay"], True, verdict)

            source = "import Init\ndef argument : Nat := Nat.add sorry 2\ndef preceding : Nat := sorry + 1\n"
            result = self.run_tool(base, "repair_proofs", source, repairs=["apply_terminal_tactics"],
                                   theorems_only=False, terminal_tactics=["first | exact 7 | exact 8"])
            self.assertIs(result["okay"], True, result)
            self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 2)
            self.assert_importable(result["content"], "example : argument = 9 ∧ preceding = 8 := ⟨rfl, rfl⟩\n",
                                   "RepairedArguments")

    def test_terminal_repair_tries_different_tactics_per_goal(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "close different open goals with different terminal tactics")
        options = dict(case["args"])
        source = options.pop("content")
        with core_gateway() as base:
            for body, repairs in (
                ("skip -- keep this comment", options["repairs"]),
                ("all_goals sorry", options["repairs"]),
                ("skip -- keep this comment", None),
            ):
                with self.subTest(body=body, repairs=repairs):
                    broken = source.replace("skip -- keep this comment", body)
                    args = {"terminal_tactics": options["terminal_tactics"]}
                    if repairs is not None:
                        args["repairs"] = repairs
                    result = self.run_tool(base, "repair_proofs", broken, **args)
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["errors"], [], result)
                    result_source = result["content"]
                    verdict = self.run_tool(base, "verify_proof", result_source,
                                            formal_statement=case["formal_statement"])
                    self.assertIs(verdict["okay"], True, verdict)
                    self.assert_importable(result_source, case["consumer"] + "\n", "RepairedPairing")

            neighbor = "theorem unrelated : True := missingRepairFixture\n"
            result = self.run_tool(base, "repair_proofs", source + neighbor, **options)
            self.assertIs(result["okay"], False, result)
            self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
            self.assertEqual(result["tool_messages"]["errors"], [], result)
            error, = result["lean_messages"]["errors"]
            self.assertIn("missingRepairFixture", error)
            self.assertTrue(result["content"].endswith(neighbor), result)

    def test_terminal_repair_filters_unavailable_tactics_in_the_original_scope(self):
        header = (
            "import Init\nnamespace RepairTactics\n"
            'scoped macro "solveHere" : tactic => `(tactic| exact True.intro)\n'
            "end RepairTactics\n"
        )
        declaration = "theorem pairing (n : Nat) : True ∧ n = n := by\n"
        cases = (
            "open scoped RepairTactics in\n" + declaration + "  constructor\n  skip\n",
            declaration + "  open scoped RepairTactics in\n    constructor\n    all_goals sorry\n",
        )
        with core_gateway() as base:
            for code in cases:
                with self.subTest(code=code):
                    result = self.run_tool(base, "repair_proofs", header + code,
                                           repairs=["apply_terminal_tactics"],
                                           terminal_tactics=["unavailableTerminalTactic", "solveHere", "rfl"])
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
                    self.assertNotIn("unavailableTerminalTactic", result["content"])
                    self.assert_importable(result["content"], "example : (7 : Nat) = 7 := (pairing 7).2\n",
                                           "ScopedTerminalTactics")

    def test_terminal_repair_can_recover_holes_from_a_failed_definition(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in contract["additional_cases"]
                 if case["name"] == "repair a definition with an unresolved decidability instance")
        options = case["args"].copy()
        source = options.pop("content")
        first, second = options.pop("terminal_tactics")
        with core_gateway() as base:
            before = self.run_tool(base, "check", source, theorems_only=False)
            self.assertIs(before["okay"], False, before)
            self.assertTrue(any("Decidable" in error for error in before["lean_messages"]["errors"]))
            declined = self.run_tool(base, "repair_proofs", source, terminal_tactics=["skip"], **options)
            self.assertEqual(declined["content"], source)
            self.assertEqual(declined["lean_messages"]["errors"], before["lean_messages"]["errors"])
            self.assertEqual(declined["repair_stats"]["apply_terminal_tactics"], 0)

            partial = self.run_tool(base, "repair_proofs", source, terminal_tactics=[first], **options)
            self.assertIs(partial["okay"], False, partial)
            self.assertEqual(partial["lean_messages"]["errors"], [])
            self.assertEqual(partial["repair_stats"]["apply_terminal_tactics"], 1)
            self.assertIn("if (by exact True) then 2 else sorry", partial["content"])

            complete = self.run_tool(base, "repair_proofs", partial["content"], terminal_tactics=[second], **options)
            self.assertIs(complete["okay"], True, complete)
            self.assertEqual(complete["repair_stats"]["apply_terminal_tactics"], 1)
            verdict = self.run_tool(base, "verify_proof", complete["content"],
                                    formal_statement=case["formal_statement"])
            self.assertIs(verdict["okay"], True, verdict)
            self.assert_importable(complete["content"], case["consumer"], "RecoveredDefinition")

    def test_large_terminal_repair_completes_and_verifies(self):
        count = 51
        header = "import Init\ntheorem many : " + " ∧ ".join(["True"] * count) + " := "
        source = header + "⟨" + ", ".join(["sorry"] * count) + "⟩\n"
        with core_gateway() as base:
            repaired = self.run_tool(base, "repair_proofs", source, repairs=["apply_terminal_tactics"],
                                     terminal_tactics=["trivial"], timeout_seconds=60)
            self.assertIs(repaired["okay"], True, repaired["tool_messages"])
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], count)
            self.assertEqual(repaired["content"], source.replace("sorry", "by trivial"))
            verdict = self.run_tool(base, "verify_proof", repaired["content"], formal_statement=header + "sorry\n")
            self.assertIs(verdict["okay"], True, verdict)
            self.assertEqual(verdict["failed_declarations"], [])

    def test_response_deadline_keeps_late_diagnostics_out_of_the_cache(self):
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean", reuse_worker=True) as base:
            started = Path(folder) / "diagnostic-started"
            source = (
                "import Lean\nopen Lean Elab Command\n"
                'elab "#delayed_msg" : command => do\n'
                "  logInfo <| .ofLazy (fun _ => do\n"
                f'    discard <| (IO.FS.writeFile {json.dumps(str(started))} "started").toBaseIO\n'
                "    IO.sleep 1500\n"
                '    return Dynamic.mk (m!"delayed diagnostic" : MessageData)) (fun _ => false)\n'
                "#delayed_msg\ntheorem answer : True := trivial\n"
            )
            result = self.run_tool(base, "check", source, timeout_seconds=1)
            self.assertTrue(started.is_file(), "deadline fired before response formatting")
            self.assertEqual(result.get("error_type"), "LeanTimeout", result)
            self.assertEqual(result["error"], "lean worker timeout after 1.0s")

            retried = self.run_tool(base, "check", source, timeout_seconds=5)
            self.assertIs(retried["okay"], True, retried)
            self.assertIs(retried["info"]["cached_response"], False, retried)
            self.assertTrue(any("delayed diagnostic" in msg for msg in retried["lean_messages"]["infos"]), retried)
            timings = retried["timings"]
            self.assertGreaterEqual(timings["total_ms"] - timings["parse_ms"], 1400, timings)

            started.unlink()
            cached = self.run_tool(base, "check", source, timeout_seconds=1)
            self.assertIs(cached["okay"], True, cached)
            self.assertIs(cached["info"]["cached_response"], True, cached)
            self.assertEqual(cached["info"]["execution_time_ms"], 0, cached)
            self.assertEqual(cached["timings"], timings, cached)
            self.assertFalse(started.exists(), "cache hit rendered the diagnostic again")

    def test_response_deadline_skips_pending_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean", reuse_worker=True) as base:
            markers = Path(folder)
            ready = "import Lean\ntheorem ready : True := trivial\n"
            self.assertIs(self.run_tool(base, "check", ready)["okay"], True)
            source = (
                "import Lean\nopen Lean Elab Command\n"
                'elab "#diagnostic_batch" : command => do\n'
                "  for i in [0:16] do\n"
                "    logInfo <| .ofLazy (fun _ => do\n"
                f'      discard <| (IO.FS.writeFile ({json.dumps(folder + "/")} ++ toString i) "started").toBaseIO\n'
                "      IO.sleep 125\n"
                '      return Dynamic.mk (m!"diagnostic item {i}" : MessageData)) (fun _ => false)\n'
                "#diagnostic_batch\ntheorem answer : True := trivial\n"
            )
            expired = self.run_tool(base, "check", source, timeout_seconds=1)
            self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
            self.assertEqual(expired.get("error"), "lean worker timeout after 1.0s", expired)
            self.assertNotIn("internal_error", expired)
            self.assertTrue((markers / "0").is_file(), "request timed out before rendering diagnostics")
            self.assertFalse((markers / "15").exists(), "the final diagnostic rendered after cancellation")

            following = self.run_tool(base, "check", ready.replace("ready", "recovered"))
            self.assertIs(following["okay"], True, following)
            retried = self.run_tool(base, "check", source, timeout_seconds=10)
            self.assertIs(retried["okay"], True, retried)
            self.assertIs(retried["info"]["cached_response"], False, retried)
            messages = [message for message in retried["lean_messages"]["infos"] if "diagnostic item " in message]
            self.assertEqual(len(messages), 16, messages)
            for index, message in enumerate(messages):
                self.assertTrue(message.endswith(f"diagnostic item {index}\n"), message)
            self.assertTrue((markers / "15").is_file())

    def test_deadline_stops_lifting_pending_proof_sites(self):
        count = 16
        cases = (
            ("have2lemma", "True.intro", {"include_have_body": True}, [f"claim.h{i}" for i in range(count)]),
            ("sorry2lemma", "sorry", {"extract_errors": False},
             ["claim.sorried"] + [f"claim.sorried_{i}" for i in range(1, count)]),
        )
        with core_gateway(imports="import Lean", reuse_worker=True) as base:
            ready = "import Lean\ntheorem ready : True := trivial\n"
            for tool, proof, options, names in cases:
                with self.subTest(tool=tool), tempfile.TemporaryDirectory() as folder:
                    pid_file = Path(folder) / "worker-pid"
                    pid_probe = (
                        "#eval (do\n"
                        "  let pid ← IO.Process.getPID\n"
                        f"  IO.FS.writeFile {json.dumps(str(pid_file))} (toString pid) : IO Unit)\n"
                    )
                    warmed = self.run_tool(base, "check", ready + pid_probe)
                    self.assertIs(warmed["okay"], True, warmed)
                    worker_pid = pid_file.read_text()
                    markers = Path(folder) / "sites"
                    markers.mkdir()
                    # The printer runs only when the worker lifts a site, after elaboration.
                    source = (
                        "import Lean\nopen Lean PrettyPrinter.Delaborator\n"
                        "def LiftTarget (_ : Nat) : Prop := True\n"
                        "@[delab app.LiftTarget] def traceLift : Delab := do\n"
                        "  let some n := ← Meta.getNatValue? (← SubExpr.getExpr).appArg! | failure\n"
                        f'  IO.FS.writeFile ({json.dumps(str(markers) + "/")} ++ toString n) "started"\n'
                        "  IO.sleep 125\n"
                        "  let name := mkIdent `LiftTarget\n"
                        "  let literal := Syntax.mkNumLit (toString n)\n"
                        "  `($name:ident $literal:num)\n"
                        "theorem claim : True := by\n"
                        + "".join(f"  have h{i} : LiftTarget {i} := {proof}\n  clear h{i}\n" for i in range(count))
                        + "  trivial\n"
                    )
                    options = dict(options, reparse=False, include_whole_context=False, reconstruct_callsite=True)
                    expired = self.run_tool(base, tool, source, timeout_seconds=1, **options)
                    self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
                    self.assertEqual(expired.get("error"), "lean worker timeout after 1.0s", expired)
                    self.assertNotIn("lemma_names", expired)
                    self.assertNotIn("internal_error", expired)
                    self.assertTrue((markers / "0").is_file(), "deadline fired before lifting began")
                    self.assertFalse((markers / str(count - 1)).exists(), "the last site was lifted after cancellation")

                    pid_file.unlink()
                    following = self.run_tool(base, "check", ready.replace("ready", "recovered") + pid_probe)
                    self.assertIs(following["okay"], True, following)
                    self.assertEqual(pid_file.read_text(), worker_pid)
                    for marker in markers.iterdir():
                        marker.unlink()
                    retried = self.run_tool(base, tool, source, timeout_seconds=20, **options)
                    self.assertEqual(retried["lemma_names"], names, retried)
                    self.assertIs(retried["info"]["cached_response"], False)
                    self.assertEqual({marker.name for marker in markers.iterdir()}, {str(i) for i in range(count)})
                    complete = retried["content"].replace(":= sorry\n", ":= True.intro\n")
                    verified = self.run_tool(base, "verify_proof", complete, formal_statement=ready.replace("ready", "claim"))
                    self.assertIs(verified["okay"], True, verified)

    def test_have_erasure_deadline_stops_printing_pending_types(self):
        count = 16
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean", reuse_worker=True) as base:
            markers = Path(folder)
            pid_file = markers / "worker-pid"
            pid_probe = (
                "#eval (do\n"
                "  let pid ← IO.Process.getPID\n"
                f"  IO.FS.writeFile {json.dumps(str(pid_file))} (toString pid) : IO Unit)\n"
            )
            ready = "import Lean\ntheorem ready : True := trivial\n"
            self.assertIs(self.run_tool(base, "check", ready + pid_probe)["okay"], True)
            worker_pid = pid_file.read_text()
            header = (
                "import Lean\nopen Lean PrettyPrinter.Delaborator\n"
                "def EraseTarget (_ : Nat) : Prop := True\n"
                "def evidence (n : Nat) : EraseTarget n := True.intro\n"
                "@[delab app.EraseTarget] def traceErasure : Delab := do\n"
                "  let some n := ← Meta.getNatValue? (← SubExpr.getExpr).appArg! | failure\n"
                f'  IO.FS.writeFile ({json.dumps(folder + "/")} ++ toString n) "started"\n'
                "  IO.sleep 125\n"
                "  let name := mkIdent `EraseTarget\n"
                "  let literal := Syntax.mkNumLit (toString n)\n"
                "  `($name:ident $literal:num)\n"
                "theorem claim : True := by\n"
            )
            source = header + "".join(f"  have h := evidence {i}\n  clear h\n" for i in range(count)) + "  trivial\n"
            expired = self.run_tool(base, "have2sorry", source, reparse=False, timeout_seconds=1)
            self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
            self.assertEqual(expired.get("error"), "lean worker timeout after 1.0s", expired)
            self.assertNotIn("content", expired)
            self.assertNotIn("internal_error", expired)
            self.assertTrue((markers / "0").is_file(), "deadline fired before type rendering began")
            self.assertFalse((markers / str(count - 1)).exists(), "the last type was printed after cancellation")

            pid_file.unlink()
            recovery = self.run_tool(base, "check", ready.replace("ready", "recovered") + pid_probe)
            self.assertIs(recovery["okay"], True, recovery)
            self.assertEqual(pid_file.read_text(), worker_pid)
            for marker in markers.glob("[0-9]*"):
                marker.unlink()
            retried = self.run_tool(base, "have2sorry", source, reparse=False, timeout_seconds=15)
            expected = header + "".join(
                f"  have h : EraseTarget {i} := sorry\n  clear h\n" for i in range(count)
            ) + "  trivial\n"
            self.assertEqual(retried["content"], expected, retried)
            self.assertIs(retried["info"]["cached_response"], False, retried)
            self.assertEqual({marker.name for marker in markers.glob("[0-9]*")}, {str(i) for i in range(count)})
            result = self.run_tool(base, "check", retried["content"])
            self.assertIs(result["okay"], True, result)
            self.assertEqual(result["failed_declarations"], ["claim"])
            verified = self.run_tool(base, "verify_proof", source, formal_statement=retried["content"])
            self.assertIs(verified["okay"], True, verified)
            self.assertEqual(verified["failed_declarations"], [])

    def test_reordered_generated_values_match_their_original_invocations(self):
        count = 48
        header = (
            "import Init\nnamespace Groups\n"
            'macro "answer " label:ident " withValue " value:term : command =>\n'
            "  `(opaque hidden : Nat := $value)\n"
        )
        footer = "end Groups\n"
        formal = header + "".join(
            f"answer key{i} withValue (by exact {i})\n" for i in range(count)
        ) + footer
        reordered = header + "".join(
            f"answer key{i} withValue {i}\n" for i in reversed(range(count))
        ) + footer
        altered = reordered.replace("answer key10 withValue 10\n", "answer key10 withValue 900\n")
        with core_gateway(reuse_worker=True) as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    options = {"formal_statement": formal, "ignore_imports": ignore_imports}
                    accepted = self.run_tool(base, "verify_proof", reordered, **options)
                    self.assertIs(accepted["okay"], True, accepted)
                    self.assertEqual(accepted["failed_declarations"], [])
                    self.assertEqual(accepted["lean_messages"]["errors"], [])

                    rejected = self.run_tool(base, "verify_proof", altered, **options)
                    self.assertIs(rejected["okay"], False, rejected)
                    self.assertEqual(rejected["lean_messages"]["errors"], [])
                    name = f"Groups.hidden._generated_{count - 11}"
                    self.assertEqual(rejected["failed_declarations"], [name])
                    self.assertEqual(rejected["tool_messages"]["errors"], [
                        f"Definition '{name}' does not match expected signature: expected value 10, got 900"
                    ])

    def test_reordered_generated_structures_keep_field_signatures(self):
        rows = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        cases = {row["name"]: row for row in rows}
        names = (
            "verification accepts reordered macro-generated structures and their proofs",
            "verification rejects a changed field in reordered macro-generated structures",
        )
        with core_gateway(reuse_worker=True) as base:
            for name in names:
                case = cases[name]
                for ignore_imports in (True, False):
                    with self.subTest(case=name, ignore_imports=ignore_imports):
                        args = dict(case["args"], ignore_imports=ignore_imports)
                        result = self.run_tool(base, "verify_proof", args.pop("content"), **args)
                        self.assertEqual(result["lean_messages"]["errors"], [])
                        self.assertIs(result["okay"], case["okay"], result)
                        self.assertEqual(result["failed_declarations"], case["failed_declarations"])
                        errors = result["tool_messages"]["errors"]
                        if case["okay"]:
                            self.assertEqual(errors, [])
                        else:
                            self.assertEqual(len(errors), 2, errors)
                            self.assertIn(
                                "Definition 'Boxes.Box._generated_2.mk' does not match expected signature: "
                                "expected type Fin 2", errors[0],
                            )
                            self.assertIn(", got Fin 9", errors[0])
                            self.assertTrue(errors[1].startswith("Theorem 'Boxes.claim1'"), errors)

    def test_wide_generated_verification_preserves_invocation_order(self):
        count = 320
        header = (
            "import Init\nnamespace Groups\n"
            'macro "answer " label:ident " withValue " value:term : command =>\n'
            "  `(opaque hidden : Nat := $value)\n"
        )
        footer = "end Groups\n"
        formal = header + "".join(
            f"answer alpha withValue (by exact {i})\nanswer beta withValue (by exact {i + count})\n"
            for i in range(count)
        ) + footer
        groups = header + "".join(f"answer beta withValue {i + count}\n" for i in range(count))
        groups += "".join(f"answer alpha withValue {i}\n" for i in range(count - 1))
        with core_gateway(reuse_worker=True) as base:
            correct = groups + f"answer alpha withValue {count - 1}\n" + footer
            accepted = self.run_tool(base, "verify_proof", correct, formal_statement=formal, timeout_seconds=30)
            self.assertIs(accepted["okay"], True, accepted)
            self.assertEqual(accepted["failed_declarations"], [])
            self.assertEqual(accepted["lean_messages"]["errors"], [])

            altered = groups + f"answer alpha withValue {count}\n" + footer
            rejected = self.run_tool(base, "verify_proof", altered, formal_statement=formal, timeout_seconds=30)
            self.assertIs(rejected["okay"], False, rejected)
            self.assertEqual(rejected["lean_messages"]["errors"], [])
            name = f"Groups.hidden._generated_{2 * count - 1}"
            self.assertEqual(rejected["failed_declarations"], [name])
            self.assertEqual(rejected["tool_messages"]["errors"], [
                f"Definition '{name}' does not match expected signature: expected value {count - 1}, got {count}"
            ])

    def test_verification_deadline_stops_comparing_declarations(self):
        count = 16
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean", reuse_worker=True) as base:
            markers = Path(folder) / "comparisons"
            markers.mkdir()
            pid_file = Path(folder) / "worker-pid"
            ready = "import Lean\ntheorem ready : True := trivial\n"
            pid_probe = (
                "#eval (do\n"
                "  let pid ← IO.Process.getPID\n"
                f"  IO.FS.writeFile {json.dumps(str(pid_file))} (toString pid) : IO Unit)\n"
            )
            warmed = self.run_tool(base, "check", ready + pid_probe)
            self.assertIs(warmed["okay"], True, warmed)
            worker_pid = pid_file.read_text()
            formal = "import Lean\n" + "".join(f"theorem claim{i} : True := trivial\n" for i in range(count))
            candidate = (
                "import Lean\nopen Lean PrettyPrinter.Delaborator\n"
                "def VerifyTarget (_ : Nat) : Prop := ∀ _ : Bool, True\n"
                "@[delab app.VerifyTarget] def traceComparison : Delab := do\n"
                "  let some n := ← Meta.getNatValue? (← SubExpr.getExpr).appArg! | failure\n"
                f'  IO.FS.writeFile ({json.dumps(str(markers) + "/")} ++ toString n) "started"\n'
                "  IO.sleep 125\n"
                "  let name := mkIdent `VerifyTarget\n"
                "  let literal := Syntax.mkNumLit (toString n)\n"
                "  `($name:ident $literal:num)\n"
                + "".join(f"theorem claim{i} : VerifyTarget {i} := fun _ => trivial\n" for i in range(count))
            )
            expired = self.run_tool(base, "verify_proof", candidate, formal_statement=formal, timeout_seconds=1)
            self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
            self.assertEqual(expired.get("error"), "lean worker timeout after 1.0s", expired)
            self.assertNotIn("failed_declarations", expired)
            self.assertNotIn("internal_error", expired)
            self.assertTrue((markers / "0").is_file(), "deadline fired before signature comparison")
            self.assertFalse((markers / str(count - 1)).exists(), "the final mismatch rendered after cancellation")

            pid_file.unlink()
            recovered = self.run_tool(base, "verify_proof", ready + pid_probe, formal_statement=ready)
            self.assertIs(recovered["okay"], True, recovered)
            self.assertEqual(pid_file.read_text(), worker_pid)

            for marker in markers.iterdir():
                marker.unlink()
            retried = self.run_tool(base, "verify_proof", candidate, formal_statement=formal, timeout_seconds=10)
            self.assertIs(retried["okay"], False, retried)
            self.assertIs(retried["info"]["cached_response"], False)
            self.assertEqual(retried["lean_messages"]["errors"], [], retried)
            self.assertEqual(retried["failed_declarations"], [f"claim{i}" for i in range(count)])
            self.assertEqual(retried["tool_messages"]["errors"], [
                f"Theorem 'claim{i}' does not match expected signature: expected type True, got VerifyTarget {i}"
                for i in range(count)
            ])
            self.assertEqual({marker.name for marker in markers.iterdir()}, {str(i) for i in range(count)})

    def test_linked_declarations_finish_auditing_before_the_deadline(self):
        names = [f"claim{i}" for i in range(3200)]
        declarations = ["axiom premise : True\ntheorem claim0 : True := premise\n"]
        declarations.extend(
            f"theorem {name} : True := {previous}\n" for previous, name in zip(names, names[1:])
        )
        source = "import Init\n" + "".join(declarations)
        formal = f"import Init\ntheorem {names[-1]} : True := sorry\n"
        expected = [f"In '{name}': Axiom 'premise' is not in the allowed set of standard axioms" for name in names]
        with core_gateway(reuse_worker=True) as base:
            for ignore_imports in (True, False):
                for tool, options, messages in (
                    ("check", {}, "warnings"),
                    ("verify_proof", {"formal_statement": formal}, "errors"),
                ):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, source, ignore_imports=ignore_imports,
                                               timeout_seconds=3, **options)
                        self.assertNotIn("error_type", result)
                        self.assertIs(result["okay"], tool == "check")
                        self.assertEqual(result["lean_messages"]["errors"], [])
                        self.assertEqual(result["failed_declarations"], names)
                        self.assertEqual(result["tool_messages"][messages], expected)

    def test_deadline_during_declaration_audit_preserves_worker(self):
        count = 3200
        premises = [f"premise{i}" for i in range(96)]
        # Many distinct assumptions still require substantial audit work, even with reuse.
        source = "import Lean\n" + "".join(f"axiom {name} : True\n" for name in premises)
        binders = " ".join("(_ : True)" for _ in premises)
        source += f"theorem claim0 : True := (fun {binders} => True.intro) {' '.join(premises)}\n"
        source += "".join(f"theorem claim{i} : True := claim{i - 1}\n" for i in range(1, count))
        formal = f"import Lean\ntheorem claim{count - 1} : True := sorry\n"
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean", reuse_worker=True) as base:
            pid_path = Path(folder) / "worker-pid"
            pid_probe = (
                "#eval (do\n"
                "  let pid ← IO.Process.getPID\n"
                f"  IO.FS.writeFile {json.dumps(str(pid_path))} (toString pid) : IO Unit)\n"
            )
            self.assertIs(self.run_tool(base, "check", "import Lean\n" + pid_probe)["okay"], True)
            worker_pid = pid_path.read_text()
            for tool, options in (("verify_proof", {"formal_statement": formal}), ("check", {})):
                with self.subTest(tool=tool):
                    pid_path.unlink()
                    expired = self.run_tool(base, tool, source + pid_probe, timeout_seconds=2, **options)
                    self.assertTrue(pid_path.is_file(), f"deadline fired before the final command: {expired}")
                    self.assertEqual(pid_path.read_text(), worker_pid, expired)
                    self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
                    self.assertEqual(expired.get("error"), "lean worker timeout after 2.0s", expired)
                    self.assertFalse(expired["info"]["cached_response"])
                    self.assertNotIn("okay", expired)
                    self.assertNotIn("failed_declarations", expired)

                    pid_path.unlink()
                    ready = f"import Lean\ntheorem after_{tool} : True := trivial\n"
                    recovered = self.run_tool(base, "verify_proof", ready + pid_probe, formal_statement=ready)
                    self.assertIs(recovered["okay"], True, recovered)
                    self.assertEqual(pid_path.read_text(), worker_pid, f"the gateway replaced the timed-out worker: {expired}")

    def test_deadline_during_environment_linting(self):
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean") as base:
            started = Path(folder) / "lint-started"
            source = (
                "import Lean\nopen Lean Elab Command\n"
                "elab \"#lint\" : command => do\n"
                f"  IO.FS.writeFile {json.dumps(str(started))} \"started\"\n"
                "  for _ in [0:30] do\n"
                "    IO.sleep 50\n"
                "    liftTermElabM Core.checkInterrupted\n"
                "theorem original : True := trivial\n"
            )
            result = self.run_tool(base, "check", source, run_env_linters=True, timeout_seconds=1)
            self.assertTrue(started.is_file(), "deadline fired before linting began")
            self.assertEqual(result.get("error_type"), "LeanTimeout", result)
            self.assertEqual(result["error"], "lean worker timeout after 1.0s")
            self.assertNotIn("internal_error", result)

            following = self.run_tool(base, "check", "import Lean\ntheorem ready : True := trivial\n")
            self.assertIs(following["okay"], True, following)

    def test_deadline_during_reelaboration_is_reported_by_each_proof_tool(self):
        cases = (
            ("rename", "trivial", {"declarations": {"original": "renamed"}}),
            ("merge", "trivial", {}),
            ("repair_proofs", "by sorry", {
                "repairs": ["apply_terminal_tactics"], "terminal_tactics": ["trivial"],
            }),
            ("simplify_theorems", "by\n  skip\n  trivial", {
                "simplifications": ["remove_unused_tactics"],
            }),
        )
        with core_gateway(imports="import Lean") as base:
            for tool, proof, options in cases:
                with self.subTest(tool=tool), tempfile.TemporaryDirectory() as folder:
                    initial = Path(folder) / "initial"
                    reparse = Path(folder) / "reparse"
                    # The original elaboration returns immediately. An edited
                    # source starts the delay only when the tool elaborates again.
                    source = (
                        "import Lean\n#eval (do\n"
                        f"  let initial : System.FilePath := {json.dumps(str(initial))}\n"
                        "  if ← initial.pathExists then\n"
                        f"    IO.FS.writeFile {json.dumps(str(reparse))} \"started\"\n"
                        "    IO.sleep 1350\n"
                        "  else\n"
                        "    IO.FS.writeFile initial \"started\" : IO Unit)\n"
                        f"theorem original : True := {proof}\n"
                    )
                    if tool == "merge":
                        result = self.run_tool(base, tool, "", documents=[source], timeout_seconds=1)
                    else:
                        result = self.run_tool(base, tool, source, timeout_seconds=1, **options)
                    self.assertTrue(initial.is_file(), "the original source did not elaborate")
                    self.assertTrue(reparse.is_file(), "the deadline did not reach re-elaboration")
                    self.assertEqual(result.get("error_type"), "LeanTimeout", result)
                    self.assertEqual(result["error"], "lean worker timeout after 1.0s")
                    self.assertNotIn("internal_error", result)
            following = self.run_tool(base, "check", "import Lean\ntheorem ready : True := trivial\n")
            self.assertIs(following["okay"], True, following)

    def test_mutual_proof_skipping_keeps_checking_the_other_declarations(self):
        formal = ("import Init\nnamespace Tasks\nmutual\n"
                  "  theorem pending : (1 : Nat) = 1 := sorry\n"
                  "  theorem finished : True := sorry\nend\nend Tasks\n")
        candidate = (formal.replace("1 := sorry", "1 := by exact Nat.zero")
                     .replace("True := sorry", "True := trivial"))
        with core_gateway() as base:
            extracted = self.run_tool(base, "extract_decls", candidate, elaborate_proofs=False)
            self.assertEqual(extracted["lean_messages"]["errors"], [])
            self.assertEqual(set(extracted["documents"]), {"Tasks.pending", "Tasks.finished"})
            self.assertEqual(extracted["documents"]["Tasks.finished"]["type"], "True")
            self.assertEqual(extracted["content"], candidate)

            for name in ("pending", "Tasks.pending"):
                with self.subTest(name=name):
                    verified = self.run_tool(base, "verify_proof", candidate, formal_statement=formal,
                                             permitted_sorries=[name])
                    self.assertIs(verified["okay"], True, verified)
                    self.assertEqual(verified["failed_declarations"], [])
                    self.assertEqual(verified["content"], candidate)

            bad_neighbor = candidate.replace("True := trivial", "True := by exact Nat.zero")
            rejected = self.run_tool(base, "verify_proof", bad_neighbor, formal_statement=formal,
                                     permitted_sorries=["Tasks.pending"])
            self.assertIs(rejected["okay"], False, rejected)
            self.assertEqual(len(rejected["lean_messages"]["errors"]), 1)
            self.assertIn("Nat.zero", rejected["lean_messages"]["errors"][0])

            changed = candidate.replace("(1 : Nat) = 1", "(2 : Nat) = 2")
            rejected = self.run_tool(base, "verify_proof", changed, formal_statement=formal,
                                     permitted_sorries=["Tasks.pending"])
            self.assertIs(rejected["okay"], False, rejected)
            self.assertEqual(rejected["lean_messages"]["errors"], [])
            self.assertEqual(rejected["failed_declarations"], ["Tasks.pending"])

    def test_disproof_requires_an_independent_complete_proof(self):
        source = ("import Init\ntheorem unfinished : False := sorry\n"
                  "theorem inherited : False := unfinished\ntheorem certain : True := trivial\n")
        with core_gateway() as base:
            result = self.run_tool(base, "disprove", source, names=["certain", "unfinished"],
                                   terminal_tactics=["exact fun _ => inherited", "skip", "decide"])
            self.assertEqual(result["disproved_theorems"], ["unfinished"])
            self.assertEqual(result["disproof_outcomes"], {"certain": "inconclusive", "unfinished": "negation_proved"})
            self.assertEqual(result["results"]["certain"], "Disprove: failed to prove negation.")
            self.assertEqual(result["results"]["unfinished"], "Disprove: goal is false! Proof of negation by decide.")
            self.assertEqual(result["negated"], {"certain": "¬True", "unfinished": "¬False"})

    def test_mutual_check_and_extraction_select_only_the_requested_member(self):
        source = ("import Init\nnamespace Tasks\n/- Ω -/\nmutual\n"
                  "  theorem pending : True := by exact Nat.zero\n"
                  "  theorem finished : (1 : Nat) = 1 := rfl\nend\nend Tasks\n")
        with core_gateway() as base:
            for selection in ({"names": ["Tasks.finished"]}, {"indices": [-1]}):
                with self.subTest(selection=selection):
                    checked = self.run_tool(base, "check", source, **selection)
                    self.assertIs(checked["okay"], True, checked)
                    self.assertEqual(checked["failed_declarations"], [])
                    self.assertEqual(checked["lean_messages"]["errors"], [])
                    self.assertEqual(checked["lean_messages"]["warnings"], [])
                    self.assertEqual(checked["tool_messages"]["infos"], [])

                    for tool in ("extract_decls", "extract_theorems"):
                        extracted = self.run_tool(base, tool, source, **selection)
                        self.assertEqual(list(extracted["documents"]), ["Tasks.finished"])
                        self.assertEqual(extracted["lean_messages"]["errors"], [])
                        self.assertEqual(extracted["lean_messages"]["warnings"], [])

            broken = self.run_tool(base, "check", source, names=["pending"])
            self.assertIs(broken["okay"], False, broken)
            self.assertEqual(broken["failed_declarations"], ["Tasks.pending"])
            self.assertEqual(len(broken["lean_messages"]["errors"]), 1)
            self.assertIn("Nat.zero", broken["lean_messages"]["errors"][0])

            bad_statement = source.replace("pending : True", "pending : Nat.zero")
            checked = self.run_tool(base, "check", bad_statement, names=["finished"])
            self.assertIs(checked["okay"], False, checked)
            self.assertTrue(checked["lean_messages"]["errors"])

    def test_repairs_many_independent_open_goal_blocks(self):
        pairs = 64
        source = (
            "import Init\n"
            "theorem wide : True := by\n"
            "  -- Keep each pair of local proofs in its own tactic block.\n"
            + ("  have h : True := by skip\n  clear h\n"
               "  have h : True ∧ True := by\n    constructor -- keep both goals\n  clear h\n") * pairs
            + "  trivial\ntheorem spare : True := trivial\n"
        )
        expected = source.replace("by skip", "by skip; sorry")
        expected = expected.replace("constructor -- keep both goals\n",
                                    "constructor -- keep both goals\n    all_goals sorry\n")
        formal = "import Init\ntheorem wide : True := sorry\ntheorem spare : True := trivial\n"
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, "repair_proofs", source, names=["wide"],
                                           repairs=["insert_sorries"], ignore_imports=ignore_imports)
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["repair_stats"]["insert_sorries"], 2 * pairs)
                    self.assertEqual(result["content"], expected)
                    pending = self.run_tool(base, "check", result["content"], ignore_imports=ignore_imports)
                    self.assertEqual(pending["lean_messages"]["errors"], [])
                    self.assertEqual(pending["failed_declarations"], ["wide"])
                    completed = result["content"].replace("by skip; sorry", "by trivial")
                    completed = completed.replace("constructor -- keep both goals\n    all_goals sorry",
                                                  "constructor <;> trivial -- keep both goals")
                    verified = self.run_tool(base, "verify_proof", completed, formal_statement=formal,
                                             ignore_imports=ignore_imports)
                    self.assertIs(verified["okay"], True, verified)
                    self.assertEqual(verified["failed_declarations"], [])

    def test_check_reports_all_goals_at_one_tactic_location(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        shared, = (case for case in cases if case["name"] == "check reports every goal at a shared sorry")
        failing_goals = (
            ("(1 = 2) ∧ (3 = 4)", "rfl", 2, [("4:12", "case left\n⊢ 1 = 2\n\ncase right\n⊢ 3 = 4")]),
            ("(1 = 1) ∧ (3 = 4)", "rfl", 1, [("4:12", "case right\n⊢ 3 = 4")]),
            ("True ∧ False", "exact True.intro", 1, [("4:12", "case right\n⊢ False")]),
            ("True ∧ False", "fail_if_success exact True.intro", 2, [
                ("4:12", "case left\n⊢ True"),
                ("2:35", "case right\n⊢ False"),
            ]),
        )
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    args = dict(shared["args"], ignore_imports=ignore_imports)
                    result = self.run_tool(base, "check", args.pop("content"), **args)
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["failed_declarations"], shared["expected"]["failed_declarations"])
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertEqual(result["tool_messages"]["infos"], shared["expected"]["tool_messages"]["infos"])
                for statement, tactic, error_count, expected in failing_goals:
                    with self.subTest(ignore_imports=ignore_imports, statement=statement, tactic=tactic):
                        content = (f"import Init\ntheorem repeated : {statement} := by\n"
                                   f"  constructor\n  all_goals {tactic}\n")
                        result = self.run_tool(base, "check", content, ignore_imports=ignore_imports)
                        self.assertIs(result["okay"], False, result)
                        self.assertEqual(result["failed_declarations"], ["repeated"])
                        self.assertEqual(len(result["lean_messages"]["errors"]), error_count, result)
                        self.assertEqual(result["tool_messages"]["infos"], [
                            f"-:{location}: info: unsolved goals at error:\n{goals}"
                            for location, goals in expected
                        ])

    def test_check_resolves_where_declarations_from_unselected_theorems(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = [case for case in catalog["additional_cases"]
                 if case["name"].startswith("check resolves a selected proof's nested where")]
        self.assertEqual(len(cases), 2)
        with core_gateway(reuse_worker=True) as base:
            for ignore_imports in (True, False):
                for case in cases:
                    with self.subTest(case=case["name"], ignore_imports=ignore_imports):
                        args = dict(case["args"], ignore_imports=ignore_imports)
                        expected = case["expected"]
                        result = self.run_tool(base, "check", args.pop("content"), **args)
                        self.assertIs(result["okay"], expected["okay"], result)
                        self.assertEqual(result["failed_declarations"], expected["failed_declarations"], result)
                        self.assertEqual(result["tool_messages"]["warnings"], expected["tool_messages"]["warnings"])
                        self.assertEqual(result["lean_messages"]["errors"], [], result)

    def test_check_prints_the_actual_axioms_of_a_selected_proof(self):
        source = (
            "import Init\naxiom extra : True\ntheorem helper : True := WITNESS\n"
            "theorem target : True := helper\n#print axioms target\n"
        )
        cases = (
            ("trivial", "does not depend on any axioms", []),
            ("sorry", "depends on axioms: [sorryAx]", ["target"]),
            ("extra", "depends on axioms: [extra]", ["target"]),
        )
        with core_gateway(reuse_worker=True) as base:
            for ignore_imports in (True, False):
                for witness, message, failed in cases:
                    with self.subTest(witness=witness, ignore_imports=ignore_imports):
                        content = source.replace("WITNESS", witness)
                        full = self.run_tool(base, "check", content, ignore_imports=ignore_imports)
                        selected = self.run_tool(
                            base, "check", content, names=["target"], ignore_imports=ignore_imports,
                        )
                        self.assertIs(selected["okay"], True, selected)
                        self.assertEqual(selected["failed_declarations"], failed, selected)
                        self.assertEqual(selected["lean_messages"]["infos"], full["lean_messages"]["infos"])
                        self.assertEqual(len(selected["lean_messages"]["infos"]), 1, selected)
                        self.assertIn(message, selected["lean_messages"]["infos"][0])

    def test_check_reports_each_goal_in_a_wide_proof(self):
        count = 1024
        source = (
            "import Init\nset_option maxHeartbeats 0\ntheorem wide : True := by\n"
            + "  have h : True := sorry\n  clear h\n" * count
            + "  sorry\n"
        )
        with core_gateway() as base:
            result = self.run_tool(base, "check", source)
        self.assertIs(result["okay"], True, result)
        self.assertEqual(result["failed_declarations"], ["wide"])
        goals = result["tool_messages"]["infos"]
        self.assertEqual(len(goals), count + 1)
        self.assertEqual(goals[0], f"-:{2 * count + 4}:2: info: unsolved goals at sorry:\n⊢ True")
        self.assertEqual(goals[1:], [
            f"-:{2 * index + 4}:19: info: unsolved goals at sorry:\n⊢ True" for index in range(count)
        ])

    def test_async_proofs_report_diagnostics_and_states(self):
        header = "import Init\n"
        body = (
            "theorem finished : True := by\n  trivial\n"
            "theorem pending : False := by\n  skip\n"
            "#check finished\n"
            "theorem after : True := by\n  exact finished"
        )
        with core_gateway(reuse_worker=True) as base:
            for setting in ("source", "request"):
                prefix = "set_option Elab.async true\n" if setting == "source" else ""
                source = header + prefix + body
                options = {"global_options": {"Elab.async": True}} if setting == "request" else {}
                for ignore_imports in (True, False):
                    with self.subTest(setting=setting, ignore_imports=ignore_imports):
                        checked = self.run_tool(base, "check", source, ignore_imports=ignore_imports, **options)
                        self.assertIs(checked["okay"], False, checked)
                        self.assertEqual(checked["failed_declarations"], ["pending"])
                        messages = checked["lean_messages"]
                        self.assertEqual(len(messages["errors"]), 1, messages)
                        self.assertIn("unsolved goals\n⊢ False", messages["errors"][0])
                        self.assertEqual(len(messages["infos"]), 1, messages)
                        self.assertIn("finished : True", messages["infos"][0])
                        self.assertEqual(messages["warnings"], [])
                        goals = checked["tool_messages"]["infos"]
                        self.assertEqual(len(goals), 1, goals)
                        self.assertIn("unsolved goals at error:\n⊢ False", goals[0])

                        for name in ("finished", "pending"):
                            selected = self.run_tool(base, "check", source, ignore_imports=ignore_imports,
                                                     names=[name], **options)
                            self.assertIs(selected["okay"], name == "finished", selected)
                            self.assertEqual(selected["failed_declarations"], [name] if name == "pending" else [])
                            self.assertEqual(selected["lean_messages"]["errors"],
                                             messages["errors"] if name == "pending" else [])

                        states = self.run_tool(base, "extract_proof_states", source,
                                               ignore_imports=ignore_imports, **options)
                        self.assertEqual(states["lean_messages"], messages)
                        self.assertEqual(states["content"], source)
                        self.assertIs(states["truncated"], False)
                        first = 3 if prefix else 2
                        self.assertEqual(states["proof_states"], [
                            {"line": first + offset, "proof_state": goal}
                            for offset, goal in ((0, "⊢ True"), (1, "no goals"), (2, "⊢ False"),
                                                 (3, "⊢ False"), (5, "⊢ True"), (6, "no goals"))
                        ])

    def test_proof_states_use_the_returned_source_at_eof(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        for_name = {case["name"]: case for case in contract["additional_cases"]}
        cases = (for_name["keep proof-state source without a final newline"],
                 for_name["show the outer goal on the final empty line"])
        base_header = "import Init\n"
        modes = (("cached", base_header, True), ("strict", base_header, False),
                 ("substituted", "-- module header\nimport Lean\n", True))
        with core_gateway(reuse_worker=True) as base:
            for case in cases:
                expected = case["expected"]
                body = case["args"]["content"].removeprefix(base_header)
                for mode, header, ignore_imports in modes:
                    with self.subTest(case=case["name"], mode=mode):
                        result = self.run_tool(base, "extract_proof_states", header + body,
                                               ignore_imports=ignore_imports)
                        self.assertEqual(result["content"], expected["content"])
                        self.assertEqual(result["proof_states"], expected["proof_states"])
                        self.assertIs(result["truncated"], False, result)
                        self.assertTrue(any("unsolved goals" in message
                                            for message in result["lean_messages"]["errors"]), result)
                        if mode == "substituted":
                            self.assertEqual(result["source_map"], {
                                "input": {"line": 3, "column": 0},
                                "content": {"line": 2, "column": 0},
                            })
                        roundtrip = self.run_tool(base, "extract_proof_states", result["content"],
                                                  ignore_imports=False)
                        self.assertEqual(roundtrip["proof_states"], result["proof_states"])

    def test_proof_states_cover_a_long_tactic_sequence(self):
        count = 1536
        source = ("import Init\nset_option maxHeartbeats 0\ntheorem long : True := by\n"
                  + "  skip\n" * count + "  trivial\n")
        expected = [{"line": line, "proof_state": "⊢ True"} for line in range(3, count + 4)]
        expected.append({"line": count + 4, "proof_state": "no goals"})
        expected.append({"line": count + 5, "proof_state": "no goals"})
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, "extract_proof_states", source, ignore_imports=ignore_imports)
                    self.assertEqual(result["lean_messages"]["errors"], [])
                    self.assertIs(result["truncated"], False)
                    self.assertEqual(result["proof_states"], expected)

    def test_proof_states_keep_long_unfinished_proofs_within_deadline(self):
        # Keep individual tactic sequences short while exercising one large info tree.
        group = "  all_goals\n" + "    skip\n" * 500
        source = (
            "import Init\nset_option maxHeartbeats 0\ntheorem unfinished : True := by\n"
            + group * 12 + "  have pending : True := by"
        )
        expected = [
            {"line": line, "proof_state": "⊢ True"} for line in range(3, source.count("\n") + 2)
        ]
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, "extract_proof_states", source,
                                           ignore_imports=ignore_imports, timeout_seconds=4)
                    self.assertNotIn("error_type", result)
                    self.assertTrue(any("unsolved goals" in message
                                        for message in result["lean_messages"]["errors"]))
                    self.assertIs(result["truncated"], False)
                    self.assertEqual(result["proof_states"], expected)

    def editor_goals(self, fixture, source):
        fixture.write_bytes(source.encode("utf-8"))
        workdir = ROOT / "lean"
        prefix = subprocess.check_output(["lean", "--print-prefix"], cwd=workdir, text=True).strip()
        lean = Path(prefix) / "bin/lean"
        oracle = ROOT / "tests/integration/editor_goals.lean"
        editor = subprocess.run([lean, "--run", oracle, lean, fixture], cwd=workdir,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(editor.returncode, 0, editor.stdout + editor.stderr)
        return json.loads(editor.stdout)

    def test_proof_states_match_the_language_server_at_line_ends(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in contract["additional_cases"]
                 if row["name"] == "read nested goals with asynchronous elaboration")
        header = "import Init\n"
        body = case["args"]["content"].removeprefix(header)
        with tempfile.TemporaryDirectory() as tmp, core_gateway(reuse_worker=True) as base:
            fixture = Path(tmp) / "EditorGoals.lean"
            for line_break in ("\n", "\r\n"):
                for ending in ("", "\n"):
                    expected_source = (header + body + ending).replace("\n", line_break)
                    expected = self.editor_goals(fixture, expected_source)
                    if not ending:
                        self.assertEqual(expected, case["expected"]["proof_states"])
                    for mode, imports, ignore_imports in (
                        ("cached", header, True), ("strict", header, False),
                        ("substituted", "-- supplied header\nimport Lean\n", True),
                    ):
                        with self.subTest(final_newline=bool(ending), line_break=repr(line_break), mode=mode):
                            source = (imports + body + ending).replace("\n", line_break)
                            result = self.run_tool(base, "extract_proof_states", source, ignore_imports=ignore_imports)
                            self.assertEqual(result["content"], expected_source)
                            self.assertIs(result["truncated"], False, result)
                            self.assertTrue(any(case["leanError"] in message
                                                for message in result["lean_messages"]["errors"]), result)
                            self.assertEqual(result["proof_states"], expected)

    def test_proof_states_match_the_editor_after_completed_nested_proofs(self):
        source = (
            "import Init\n"
            "theorem demo : True ∧ True := by\n"
            "  constructor\n"
            "  · have h : True := by\n"
            "      trivial\n"
            "      -- The outer goal is still pending. α\n"
            "      \n"
            "    /- A comment before the enclosing tactic\n"
            "       that closes the proof. -/\n"
            "    exact h\n"
            "  · trivial\n"
        )
        with tempfile.TemporaryDirectory() as tmp, core_gateway(reuse_worker=True) as base:
            fixture = Path(tmp) / "EditorNestedGoals.lean"
            for line_break in ("\n", "\r\n"):
                content = source.replace("\n", line_break)
                expected = self.editor_goals(fixture, content)
                self.assertTrue(any(row["line"] == 6 for row in expected), expected)
                for cached in (True, False):
                    with self.subTest(line_break=repr(line_break), cached=cached):
                        result = self.run_tool(base, "extract_proof_states", content, ignore_imports=cached)
                        self.assertEqual(result["content"], content)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertIs(result["truncated"], False)
                        self.assertEqual(result["proof_states"], expected)

    def test_bulk_selection_reports_only_the_selected_goals_and_errors(self):
        count = 80
        selected = list(range(0, count, 2))
        bodies = ("by sorry", "sorry", "by exact Nat.zero", "sorry")

        def document(complete_unselected):
            return (
                "import Init\nnamespace Claims\n"
                + "".join(
                    f"theorem proof{i} : True := "
                    f"{'trivial' if complete_unselected and i % 2 else bodies[i % 4]}\n"
                    for i in range(count)
                )
                + "end Claims\n"
            )

        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    reference = self.run_tool(base, "check", document(True), ignore_imports=ignore_imports)
                    self.assertIs(reference["okay"], False, reference)
                    self.assertEqual(reference["failed_declarations"], [f"Claims.proof{i}" for i in selected])
                    self.assertEqual(len(reference["lean_messages"]["errors"]), count // 4)
                    self.assertEqual(len(reference["tool_messages"]["infos"]), len(selected))
                    checked = self.run_tool(base, "check", document(False), indices=selected,
                                            ignore_imports=ignore_imports)
                    for field in ("okay", "failed_declarations", "lean_messages", "tool_messages"):
                        self.assertEqual(checked[field], reference[field], field)

    def test_selected_diagnostics_survive_custom_command_boundaries(self):
        cases = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        case = next(row for row in cases if row["name"] == "selected mutual proof keeps its error after a custom command")
        source = case["args"]["content"]
        with core_gateway() as base:
            for selection in ({"names": case["args"]["names"]}, {"indices": [-1]}):
                with self.subTest(selection=selection):
                    checked = self.run_tool(base, "check", source, **selection)
                    self.assertIs(checked["okay"], False, checked)
                    self.assertEqual(checked["failed_declarations"], case["failed_declarations"])
                    errors = checked["lean_messages"]["errors"]
                    self.assertEqual(len(errors), 1, checked)
                    self.assertIn("True.intro", errors[0])
                    self.assertEqual(checked["tool_messages"]["infos"], [
                        "-:6:28: info: unsolved goals at error:\n⊢ False",
                    ])
                    for tool in ("extract_decls", "extract_theorems"):
                        extracted = self.run_tool(base, tool, source, **selection)
                        self.assertEqual(list(extracted["documents"]), ["bad"])
                        self.assertEqual(extracted["lean_messages"]["errors"], errors, extracted)
                        self.assertEqual(extracted["documents"]["bad"]["declaration_messages"]["errors"], errors)

    def test_reported_expression_types_preserve_overloaded_numerals(self):
        formal = "import Init\ntheorem answer : (1 : Int) - 2 = 0 := sorry\n"
        proved = "import Init\ntheorem answer : (1 : Int) - 2 ≠ 0 := by decide\n"
        with core_gateway() as base:
            result = self.run_tool(base, "disprove", formal, terminal_tactics=["decide"])
            self.assertEqual(result["disproof_outcomes"], {"answer": "negation_proved"})
            candidate = f"import Init\ntheorem answer : {result['negated']['answer']} := by decide\n"
            verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=formal, verify_negation=True)
            self.assertEqual(verdict["lean_messages"]["errors"], [], verdict)
            self.assertIs(verdict["negation"]["okay"], True, verdict)

            for tool in ("extract_decls", "extract_theorems"):
                with self.subTest(tool=tool):
                    result = self.run_tool(base, tool, proved)
                    candidate = f"import Init\ntheorem answer : {result['documents']['answer']['type']} := by decide\n"
                    verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=proved)
                    self.assertIs(verdict["okay"], True, verdict)

            changed = "import Init\ntheorem answer : (1 : Nat) - 2 = 0 := rfl\n"
            verdict = self.run_tool(base, "verify_proof", changed, formal_statement=formal)
            self.assertIs(verdict["okay"], False, verdict)
            self.assertEqual(verdict["failed_declarations"], ["answer"])
            error, = verdict["tool_messages"]["errors"]
            expected, actual = error.split(", got ")
            self.assertIn("Int", expected)
            self.assertNotIn("Int", actual)

    def test_disproof_compiles_a_negation_from_a_terminal_tactic_sequence(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in contract["additional_cases"]
                 if case["name"] == "prove a negation with a terminal tactic sequence")
        formal = case["args"]["content"]
        attempts = case["args"]["terminal_tactics"]
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    failed = self.run_tool(base, "disprove", formal, terminal_tactics=attempts[:-1],
                                           ignore_imports=ignore_imports)
                    self.assertEqual(failed["disproved_theorems"], [], failed)
                    self.assertEqual(failed["disproof_outcomes"], {"conjecture": "inconclusive"}, failed)
                    result = self.run_tool(base, "disprove", formal, terminal_tactics=attempts,
                                           ignore_imports=ignore_imports)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    for field, expected in case["expected"].items():
                        self.assertEqual(result[field], expected, field)
                    body = "\n".join("  " + line for line in attempts[-1].splitlines())
                    candidate = f"import Init\ntheorem conjecture : {result['negated']['conjecture']} := by\n{body}\n"
                    verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=formal,
                                            verify_negation=True, ignore_imports=ignore_imports)
                    self.assertEqual(verdict["lean_messages"]["errors"], [], verdict)
                    self.assertIs(verdict["negation"]["okay"], True, verdict)
                    self.assert_importable(candidate, "example : ¬ (∀ n : Nat, n ≠ n) := conjecture\n",
                                           "ScriptDisproof")

    def test_printed_disproof_goal_preserves_the_scoped_instance_for_an_importer(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "print a disproof goal with its scoped instance")
        options = case["args"].copy()
        source = options.pop("content")
        prefix, _, _ = source.partition("theorem ordinary ")
        formal = prefix + "open scoped Scores\ntheorem wrong : Rating.amount = 0 := sorry\n"
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, case["tool"], source, **options, ignore_imports=ignore_imports)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    for field, expected in case["expected"].items():
                        self.assertEqual(result[field], expected, field)
                    goal = result["negated"]["wrong"]
                    notation_goal = result["negated"]["wrongNotation"]
                    importer = f"example : {goal} := by decide\nexample : {notation_goal} := by decide\n"
                    self.assert_importable(source, importer, "ScopedInstanceSource")
                    candidate = prefix + f"theorem wrong : {goal} := by decide\n"
                    reader = "example : ¬ (@Rating.amount Scores.boosted = 0) := wrong\n"
                    self.assert_importable(candidate, reader, "ScopedInstanceDisproof")
                    verified = self.run_tool(base, "verify_proof", candidate, formal_statement=formal,
                                             verify_negation=True, ignore_imports=ignore_imports)
                    self.assertEqual(verified["lean_messages"]["errors"], [], verified)
                    self.assertIs(verified["negation"]["okay"], True, verified)
                    ambient = prefix + f"theorem wrong : {result['negated']['ordinary']} := sorry\n"
                    rejected = self.run_tool(base, "verify_proof", ambient, formal_statement=formal,
                                             verify_negation=True, ignore_imports=ignore_imports)["negation"]
                    self.assertIs(rejected["okay"], False, rejected)
                    self.assertTrue(any("expected type" in message and "Scores.boosted" in message
                                        for message in rejected["tool_messages"]["errors"]), rejected)

    def test_disproof_preserves_universe_parameters(self):
        source = ("import Init\nnamespace Universes\n"
                  "theorem independent.{u, v} : ∀ (α : Type u) (β : Type v), α → β → False := sorry\n"
                  "theorem certain.{u} : ∀ (α : Type u) (a : α), a = a := by intros; rfl\n"
                  "end Universes\n")
        tactic = "exact fun h => h PUnit.{u + 1} PUnit.{v + 1} PUnit.unit PUnit.unit"
        with core_gateway() as base:
            result = self.run_tool(base, "disprove", source, terminal_tactics=[tactic])
            name = "Universes.independent"
            self.assertEqual(result["lean_messages"]["errors"], [])
            self.assertEqual(result["disproof_outcomes"], {name: "negation_proved",
                                                         "Universes.certain": "inconclusive"})
            self.assertEqual(result["disproved_theorems"], [name])
            self.assertIn(tactic, result["results"][name])
            negated = result["negated"][name]
            self.assertIn("Type u", negated)
            self.assertIn("Type v", negated)
            self.assert_importable(source, f"universe u v\nexample : {negated} := by {tactic}\n",
                                   "DisproofUniverses")

    def test_disproof_preserves_universes_used_only_in_a_tactic(self):
        source = ("import Init\nsection\nuniverse v\n"
                  "theorem answer.{u} : False := by\n  let T := Type u\n  sorry\n"
                  "theorem onlySection : False := sorry\nend\n"
                  "theorem outside : False := sorry\n")
        tactic = "exact (by let T := Type (max u v); exact id)"
        with core_gateway() as base:
            result = self.run_tool(base, "disprove", source, terminal_tactics=[tactic])
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertEqual(result["disproof_outcomes"], {
                "answer": "negation_proved", "onlySection": "inconclusive", "outside": "inconclusive",
            })
            self.assertEqual(result["disproved_theorems"], ["answer"])
            self.assertEqual(result["negated"]["answer"], "¬False")

    def test_disproof_preserves_command_local_open_without_leaking_to_the_next_theorem(self):
        source = ("import Init\nnamespace Refutations\n"
                  "theorem impossible : ¬ (0 < 0) := Nat.lt_irrefl 0\nend Refutations\n"
                  "namespace Claims\nopen Refutations in\n"
                  "theorem opened : 0 < 0 := sorry\n"
                  "open Refutations in\nmutual\n"
                  "  theorem mutualFirst : 0 < 0 := sorry\n"
                  "  theorem mutualSecond : 0 < 0 := sorry\nend\n"
                  "theorem closed : 0 < 0 := sorry\nend Claims\n")
        with core_gateway() as base:
            chosen = ["Claims.opened", "Claims.mutualSecond", "Claims.closed"]
            result = self.run_tool(base, "disprove", source, names=chosen,
                                   terminal_tactics=["exact impossible"])
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertEqual(result["disproof_outcomes"], {
                "Claims.opened": "negation_proved", "Claims.mutualSecond": "negation_proved",
                "Claims.closed": "inconclusive",
            }, result)
            self.assertEqual(result["disproved_theorems"], chosen[:2])
            self.assertIn("Proof of negation by exact impossible", result["results"]["Claims.opened"])
            negation = result["negated"]["Claims.opened"]
            self.assert_importable(result["content"], f"open Refutations in\nexample : {negation} := by exact impossible\n",
                                   "ScopedDisproof")

    def test_disproof_rejects_ill_typed_terminal_proofs_and_tries_the_next_tactic(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in contract["additional_cases"] if case["name"] == "kernel-checked disproof fallback")
        options = case["args"].copy()
        source = options.pop("content")
        with core_gateway(imports="import Lean") as base:
            for strict in (False, True):
                with self.subTest(strict=strict):
                    options["ignore_imports"] = not strict
                    first_tactic = {**options, "terminal_tactics": options["terminal_tactics"][:1]}
                    invalid = self.run_tool(base, "disprove", source, **first_tactic)
                    self.assertEqual(invalid["lean_messages"]["errors"], [], invalid)
                    self.assertEqual(invalid["disproved_theorems"], [], invalid)
                    self.assertEqual(invalid["disproof_outcomes"], {
                        "certain": "inconclusive", "impossible": "inconclusive",
                    }, invalid)

                    result = self.run_tool(base, "disprove", source, **options)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    for field, expected in case["expected"].items():
                        self.assertEqual(result[field], expected, field)
                    self.assert_importable(source, f"example : {result['negated']['impossible']} := by decide\n",
                                           "CheckedDisproof")

    def test_disproof_audits_the_checked_statement(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "disproof audits the declared negation and the tactic proof")
        args = dict(case["args"])
        source = args.pop("content")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, "disprove", source, ignore_imports=ignore_imports, **args)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    for field, expected in case["expected"].items():
                        self.assertEqual(result[field], expected, field)

                    statement = ("import Init\ndef honest : Nat := 0\nabbrev impossible (_ : Nat) : Prop := False\n"
                                 f"theorem witness : {result['negated']['independent']} := ")
                    verified = self.run_tool(base, "verify_proof", statement + "@id False\n",
                                             formal_statement=statement + "sorry\n", ignore_imports=ignore_imports)
                    self.assertIs(verified["okay"], True, verified)
                    self.assertEqual(verified["failed_declarations"], [])

    def test_disproof_skips_a_tactic_that_depends_on_an_assumption(self):
        source = ("import Init\naxiom assumedNegation : ¬((2 : Nat) = 3)\n"
                  "theorem conditional : ¬((2 : Nat) = 3) := assumedNegation\n"
                  "theorem unequal : (2 : Nat) = 3 := by sorry\n")
        with core_gateway() as base:
            result = self.run_tool(base, "disprove", source, names=["unequal"],
                                   terminal_tactics=["exact conditional"])
            self.assertEqual(result["disproved_theorems"], [])
            self.assertEqual(result["results"]["unequal"], "Disprove: failed to prove negation.")

            result = self.run_tool(base, "disprove", source, names=["unequal"],
                                   terminal_tactics=["exact conditional", "decide"])
            self.assertEqual(result["disproved_theorems"], ["unequal"])
            self.assertEqual(result["results"]["unequal"], "Disprove: goal is false! Proof of negation by decide.")

    def assert_importable(self, source, consumer, module, *, dependency_path=None):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / f"{module}.lean").write_text(source, encoding="utf-8")
            (folder / "Reader.lean").write_text(f"import {module}\n" + consumer, encoding="utf-8")
            search_path = tmp if dependency_path is None else os.pathsep.join((tmp, str(dependency_path)))
            env = dict(os.environ, LEAN_PATH=search_path)
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            for args in (["-o", f"{module}.olean", f"{module}.lean"], ["Reader.lean"]):
                run = subprocess.run(["lean", *args], cwd=tmp, env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr + "\n" + source)

    def test_normalization_preserves_imported_names_options_and_literal_values(self):
        source = (
            "import Init\nset_option autoImplicit false\n"
            "namespace Corpus\nopen Nat\nopen Nat\ndef one := succ 0\nend Corpus\n"
            "namespace Corpus\nset_option autoImplicit true in\nopen Nat in\n"
            "def keep (x : α) := x\nend Corpus\n"
            'def paragraph := "first\n\n\nlast"\n'
        )
        reader = (
            "example : Corpus.one = 1 := rfl\n"
            "example : Corpus.keep true = true := rfl\n"
            r'example : paragraph = "first\n\n\nlast" := rfl' + "\n"
        )
        with core_gateway() as base:
            self.assert_importable(source, reader, "Original")
            for eol in ("\n", "\r\n"):
                with self.subTest(eol=repr(eol)):
                    result = self.run_tool(base, "normalize", source.replace("\n", eol),
                                           normalizations=["remove_duplicates", "remove_opens", "expand_decl_names"])
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["normalize_stats"].get("remove_opens"), 2, result)
                    self.assertIn("set_option autoImplicit true in" + eol + "open Nat in", result["content"])
                    self.assertEqual(result["content"].count(eol), result["content"].count("\n"))
                    self.assert_importable(result["content"], reader, "Normalized")

    def test_normalization_deadline_stops_pending_notation_rendering(self):
        count = 16
        passes = ["expand_scoped_notations"]
        with tempfile.TemporaryDirectory() as folder, core_gateway(imports="import Lean", reuse_worker=True) as base:
            markers = Path(folder)
            ready = "import Lean\ntheorem ready : True := trivial\n"
            self.assertIs(self.run_tool(base, "check", ready)["okay"], True)
            source = (
                "import Lean\nopen Lean PrettyPrinter.Delaborator\n"
                "def ExpansionTarget (n : Nat) : Nat := n\n"
                "@[delab app.ExpansionTarget] def traceExpansion : Delab := do\n"
                "  let some n := ← Meta.getNatValue? (← SubExpr.getExpr).appArg! | failure\n"
                f"  let dir : System.FilePath := {json.dumps(folder)}\n"
                "  IO.FS.writeFile (dir / toString n) (toString (← IO.Process.getPID))\n"
                "  IO.sleep 125\n"
                "  let name := mkIdent `ExpansionTarget\n"
                "  let literal := Syntax.mkNumLit (toString n)\n"
                "  `($name:ident $literal:num)\n"
                'namespace TracedNotation\nscoped prefix:max "◇ " => ExpansionTarget\n'
                "end TracedNotation\nopen scoped TracedNotation\n"
                "def values : List Nat := [" + ", ".join(f"◇ {i}" for i in range(count)) + "]\n"
            )
            expired = self.run_tool(base, "normalize", source, normalizations=passes, timeout_seconds=1)
            self.assertEqual(expired.get("error_type"), "LeanTimeout", expired)
            self.assertEqual(expired.get("error"), "lean worker timeout after 1.0s", expired)
            self.assertNotIn("content", expired)
            first = markers / "0"
            self.assertTrue(first.is_file(), "deadline fired before scoped notation rendering began")
            self.assertFalse((markers / str(count - 1)).is_file(), "a pending notation rendered after the deadline")

            pid_file = markers / "worker-pid"
            probe = (
                "import Lean\ntheorem recovered : True := trivial\n"
                "#eval (do\n"
                f"  IO.FS.writeFile {json.dumps(str(pid_file))} (toString (← IO.Process.getPID)) : IO Unit)\n"
            )
            self.assertIs(self.run_tool(base, "check", probe)["okay"], True)
            self.assertEqual(pid_file.read_text(), first.read_text())
            for marker in markers.glob("[0-9]*"):
                marker.unlink()
            retried = self.run_tool(base, "normalize", source, normalizations=passes, timeout_seconds=15)
            self.assertEqual(retried["normalize_stats"], {"expand_scoped_notations": count}, retried)
            self.assertIs(retried["info"]["cached_response"], False)
            self.assertEqual({marker.name for marker in markers.glob("[0-9]*")}, {str(i) for i in range(count)})
            values = ", ".join(map(str, range(count)))
            self.assert_importable(retried["content"], f"example : values = [{values}] := rfl\n", "ExpandedDeadline")

    def test_normalization_failsafe_rejects_a_replacement_diagnostic(self):
        scope = "namespace Ω\ndef present := 7\n"
        invalid_open = "open MissingNormalizeNamespace\n"
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "remove an obsolete diagnostic while preserving the normalized declaration")
        passes = case["args"]["normalizations"]
        with core_gateway() as base:
            for ending in ("\n", "\r\n"):
                with self.subTest(ending=repr(ending)):
                    source = ("import Init\n" + scope + "#check present\nend Ω\n" + invalid_open).replace("\n", ending)
                    original = self.run_tool(base, "check", source)
                    errors = original["lean_messages"]["errors"]
                    self.assertEqual(len(errors), 1, original)
                    self.assertIn("MissingNormalizeNamespace", errors[0])
                    guarded = self.run_tool(base, "normalize", source, normalizations=passes)
                    self.assertEqual(guarded["content"], source)
                    self.assertEqual(guarded["lean_messages"]["errors"], errors)
                    self.assertEqual(guarded["normalize_stats"], {})
                    unchecked = self.run_tool(base, "normalize", source, normalizations=passes, failsafe=False)
                    self.assertEqual(len(unchecked["lean_messages"]["errors"]), 1, unchecked)
                    self.assertRegex(unchecked["lean_messages"]["errors"][0].lower(),
                                     r"unknown identifier (['`])present\1")

                    correctable = case["args"]["content"].replace("\n", ending)
                    fixed = self.run_tool(base, "normalize", correctable, normalizations=passes)
                    self.assertEqual(fixed["lean_messages"]["errors"], [])
                    self.assertEqual(fixed["normalize_stats"], case["expected"]["normalize_stats"])
                    self.assert_importable(fixed["content"], case["consumer"] + "\n", "NormalizedDiagnostics")

    def test_expanded_names_preserve_notation_scopes_and_open_aliases(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "expand names without capturing local Lean syntax")
        source = case["args"]["content"]
        reader = case["consumer"]
        self.assert_importable(source, reader, "OriginalNames")
        with core_gateway() as base:
            for passes in (["expand_decl_names"], case["args"]["normalizations"]):
                for ending in ("\n", "\r\n"):
                    with self.subTest(passes=passes, ending=repr(ending)):
                        result = self.run_tool(base, "normalize", source.replace("\n", ending),
                                               normalizations=passes)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertEqual(result["tool_messages"]["warnings"], [], result)
                        removes_opens = "remove_opens" in passes
                        expected = {"expand_decl_names": 2}
                        if removes_opens:
                            expected["remove_opens"] = 2
                        self.assertEqual(result["normalize_stats"], expected)
                        rendered = result["content"]
                        self.assertIn(case["contains"], rendered)
                        self.assertIn("_root_.Values.gift.snd", rendered)
                        self.assertEqual("open Values (gift)" in rendered, not removes_opens)
                        self.assertEqual(rendered.count(ending), rendered.count("\n"))
                        self.assert_importable(rendered, reader, "ExpandedNames")

    def test_normalization_keeps_scoped_instances_local_across_repeated_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fixture = ("import Init\nclass Rating where\n  score : Nat\n"
                       "instance (priority := low) : Rating := ⟨2⟩\nnamespace Bonus\n"
                       "scoped instance (priority := high) : Rating := ⟨7⟩\nend Bonus\n")
            (folder / "Ratings.lean").write_text(fixture, encoding="utf-8")
            env = dict(os.environ)
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            subprocess.run(["lean", "-o", "Ratings.olean", "Ratings.lean"], cwd=tmp, env=env, check=True, timeout=30)
            source = ("import Ratings\nopen Nat /- keep α -/ in open scoped Bonus in\n"
                      "def selected := succ Rating.score -- local score\n"
                      "/-- Uses the ambient instance. -/\ndef ambient := Rating.score\n")
            reader = "example : selected = 8 ∧ ambient = 2 := ⟨rfl, rfl⟩\n"
            cases = [
                ("command", source, reader, {"split_open_in_commands": 2},
                 ("/- keep α -/", "-- local score", "/-- Uses the ambient instance. -/")),
                ("namespace",
                 "import Ratings\nnamespace Trial.Inner\n/- scope α -/ open scoped Bonus\n"
                 "def selected := Rating.score\nend Inner\ndef afterInner := Rating.score\nend Trial\n"
                 "namespace Flat\ndef ambient := Rating.score\nend Flat\n",
                 "example : Trial.Inner.selected = 7 ∧ Trial.afterInner = 2 ∧ Flat.ambient = 2 := ⟨rfl,rfl,rfl⟩\n",
                 {"remove_sections": 2}, ("/- scope α -/",)),
            ]
            with core_gateway(imports="import Ratings", lean_path=folder) as base:
                for name, source, reader, stats, comments in cases:
                    self.assert_importable(source, reader, "Before", dependency_path=folder)
                    for eol in ("\n", "\r\n"):
                        with self.subTest(name=name, eol=repr(eol)):
                            result = self.run_tool(base, "normalize", source.replace("\n", eol))
                            self.assertEqual(result["lean_messages"]["errors"], [], result)
                            self.assertEqual(result["normalize_stats"], stats)
                            returned = result["content"]
                            self.assertEqual(returned.count(eol), returned.count("\n"))
                            for comment in comments:
                                self.assertEqual(returned.count(comment), 1)
                            self.assert_importable(returned, reader, "After", dependency_path=folder)
                            again = self.run_tool(base, "normalize", returned)
                            self.assertEqual(again["lean_messages"]["errors"], [], again)
                            self.assertEqual(again["normalize_stats"], {})
                            self.assertEqual(again["content"], returned)

    def test_normalization_preserves_scoped_values_for_an_importing_module(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (case for case in cases if case["name"] == "flatten an independent namespace beside local Lean settings")
        source = case["args"]["content"]
        reader = case["consumer"] + "\n"
        unsafe = (
            "import Init\nclass Gauge where\n  level : Nat\n"
            "instance (priority := low) outer : Gauge := ⟨2⟩\n"
            "namespace Bonus\nscoped instance inner : Gauge := ⟨7⟩\nend Bonus\n"
            "open scoped Bonus\ndef chosen := Gauge.level\n"
        )
        passes = ["expand_decl_names", "expand_scoped_notations", "remove_sections", "remove_opens"]
        with core_gateway() as base:
            self.assert_importable(source, reader, "Before")
            for eol in ("\n", "\r\n"):
                with self.subTest(eol=repr(eol)):
                    result = self.run_tool(base, "normalize", source.replace("\n", eol))
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["normalize_stats"], {"remove_sections": 2})
                    text = result["content"]
                    self.assertEqual(text.count(eol), text.count("\n"))
                    self.assertIn("section Local", text)
                    self.assertIn("def Independent.witness := 11", text)
                    self.assert_importable(text, reader, "After")
                    repeated = self.run_tool(base, "normalize", text)
                    self.assertEqual(repeated["content"], text)
                    self.assertEqual(repeated["normalize_stats"], {})

            self.assert_importable(unsafe, "example : chosen = 7 := rfl", "ScopedBefore")
            result = self.run_tool(base, "normalize", unsafe, normalizations=passes)
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertEqual(result["content"], unsafe)
            self.assertEqual(result["normalize_stats"], {})
            self.assertRegex("\n".join(result["tool_messages"]["warnings"]), r"normalization changed.*'chosen'")
            unchecked = self.run_tool(base, "normalize", unsafe, normalizations=passes, failsafe=False)
            self.assertEqual(unchecked["lean_messages"]["errors"], [], unchecked)
            self.assertEqual(unchecked["normalize_stats"], {"remove_opens": 1})
            self.assert_importable(unchecked["content"], "example : chosen = 2 := rfl", "ScopedUnchecked")

    def test_normalization_preserves_declarations_emitted_by_macros(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "keep a namespace with declarations produced by a macro")
        source = case["args"]["content"]
        reader = case["consumer"] + "\n"
        scoped = (
            "import Init\nclass Rating where\n  score : Nat\n"
            "instance (priority := low) : Rating := ⟨2⟩\n"
            "namespace Bonus\nscoped instance (priority := high) : Rating := ⟨7⟩\nend Bonus\n"
            'macro "defineScore " name:ident : command => `(def $name : Nat := Rating.score)\n'
            "open scoped Bonus\ndefineScore chosen\n"
        )
        with core_gateway() as base:
            self.assert_importable(source, reader, "GeneratedBefore")
            self.assert_importable(scoped, "example : chosen = 7 := rfl\n", "ScopedMacroBefore")
            for ending in ("\n", "\r\n"):
                with self.subTest(ending=repr(ending)):
                    result = self.run_tool(base, "normalize", source.replace("\n", ending),
                                           normalizations=case["args"]["normalizations"])
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["warnings"], [], result)
                    self.assertEqual(result["normalize_stats"], case["expected"]["normalize_stats"])
                    content = result["content"]
                    self.assertIn("namespace Generated", content)
                    self.assertIn(case["contains"], content)
                    self.assertEqual(content.count(ending), content.count("\n"))
                    self.assert_importable(content, reader, "GeneratedAfter")

                    original = scoped.replace("\n", ending)
                    guarded = self.run_tool(base, "normalize", original, normalizations=["remove_opens"])
                    self.assertEqual(guarded["content"], original, guarded)
                    self.assertEqual(guarded["normalize_stats"], {})
                    self.assertTrue(any("normalization changed" in msg and "Definition 'chosen'" in msg
                                        for msg in guarded["tool_messages"]["warnings"]), guarded)
                    unchecked = self.run_tool(base, "normalize", original, normalizations=["remove_opens"],
                                              failsafe=False)
                    self.assertEqual(unchecked["normalize_stats"], {"remove_opens": 1})
                    self.assert_importable(unchecked["content"], "example : chosen = 2 := rfl\n",
                                           "ScopedMacroUnchecked")

    def test_normalization_preserves_macro_opens_while_removing_independent_scopes(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (case for case in cases
                 if case["name"] == "normalize independent scopes while keeping opens used by quotations")
        options = case["args"].copy()
        source = options.pop("content")
        self.assert_importable(source, case["consumer"], "OriginalMacroOpens")
        with core_gateway() as base:
            for failsafe in (True, False):
                with self.subTest(failsafe=failsafe):
                    result = self.run_tool(base, case["tool"], source, failsafe=failsafe, **options)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["warnings"], [], result)
                    self.assertEqual(result["normalize_stats"], case["expected"]["normalize_stats"])
                    text = result["content"]
                    self.assertIn("open Nat in\nopen Values in\nmacro", text)
                    self.assertIn("section Captured\nopen Values\nmacro", text)
                    self.assertNotIn("open List", text)
                    self.assertIn(case["contains"], text)
                    self.assert_importable(text, case["consumer"], "NormalizedMacroOpens")
            result = self.run_tool(base, case["tool"], source, normalizations=["remove_opens"])
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertEqual(result["normalize_stats"], {"remove_opens": 2})
            self.assert_importable(result["content"], case["consumer"], "MacroOpensOnly")

    def test_erasing_local_proofs_preserves_types_for_an_importing_module(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = contract["tools"]["have2sorry"]
        untouched = "theorem untouched : True := by\n  have h := trivial\n  exact h"
        source = "import Init\n" + case["args"]["content"] + "\n" + untouched + "\n"
        reader = case["consumer"] + "\nexample : True := untouched"
        self.assert_importable(source, reader, "Original")
        with core_gateway() as base:
            for eol in ("\n", "\r\n"):
                with self.subTest(eol=repr(eol)):
                    result = self.run_tool(base, "have2sorry", source.replace("\n", eol), names=["Demo.answer"])
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["warnings"], [])
                    expected = source.replace("p) := trivial", "p) := sorry").replace("True := h\n", "True := sorry\n")
                    self.assertEqual(result["content"], expected.replace("\n", eol))
                    self.assert_importable(result["content"], reader, "Erased")

    def test_erasing_inferred_bodies_keeps_the_exported_types(self):
        source = ("import Init\nnamespace Forms\ndef data (n : Nat) := (n, true)\n"
                  "def keep {α : Type} (x : α) := x\ndef pat (x : Nat) | (b : Bool) => (x, b)\n"
                  "def inc := fun (x : Nat) => x + 1\ndef viaTactic (n : Nat) := by exact (n, true)\n"
                  "def literal := \"remaining\"\nend Forms")
        erased = ["Forms.data", "Forms.keep", "Forms.pat", "Forms.inc", "Forms.viaTactic"]
        reader = ("example : Nat → Nat × Bool := Forms.data\nexample : {α : Type} → α → α := @Forms.keep\n"
                  "example : Nat → Bool → Nat × Bool := Forms.pat\nexample : Nat → Nat := Forms.inc\n"
                  "example : Nat → Nat × Bool := Forms.viaTactic\nexample : Forms.literal = \"remaining\" := rfl")
        with core_gateway() as base:
            self.assertEqual(self.run_tool(base, "check", source)["lean_messages"]["errors"], [])
            result = self.run_tool(base, "theorem2sorry", source, names=erased, theorems_only=False)
            self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
            self.assertEqual(result["tool_messages"]["warnings"], [])
            self.assertEqual(result["content"].count(":= sorry"), len(erased))
            self.assert_importable(result["content"], reader, "Erased")

    def test_erasing_a_body_keeps_inferred_where_signatures_importable(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "erase a body while preserving inferred where helpers")
        args = case["args"].copy()
        source = args.pop("content")
        reader = case["consumer"]
        self.assert_importable(source, reader, "OriginalHelpers")
        with core_gateway() as base:
            for ending in ("\n", "\r\n"):
                with self.subTest(ending=repr(ending)):
                    result = self.run_tool(base, case["tool"], source.replace("\n", ending), **args)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["warnings"], [], result)
                    self.assertIn("def task (n : (Nat)) : Nat := sorry", result["content"])
                    self.assertIn(case["contains"], result["content"])
                    self.assertEqual(result["content"].count(ending), result["content"].count("\n"))
                    self.assert_importable(result["content"], reader, "ErasedHelpers")

    def test_erased_section_parameters_compile_for_an_independent_consumer(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "erase a definition while retaining dependent section parameters")
        options = case["args"].copy()
        source = options.pop("content")
        self.assert_importable(source, case["consumer"], "OriginalSection")
        with core_gateway() as base:
            for reparse in (True, False):
                with self.subTest(reparse=reparse):
                    result = self.run_tool(base, case["tool"], source, reparse=reparse, **options)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["warnings"], [], result)
                    self.assert_importable(result["content"], case["consumer"], "ErasedSection")
                    self.assertIn(case["contains"], result["content"])
                    self.assertNotIn(":= index.val", result["content"])

    def test_erased_universe_parameters_compile_for_an_independent_consumer(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {case["name"]: case for case in catalog["additional_cases"]}
        names = ("erase a definition while preserving universe parameter order",
                 "erase a theorem while retaining a command-local universe")
        with core_gateway() as base:
            for name in names:
                case = cases[name]
                args = case["args"].copy()
                source = args.pop("content")
                self.assert_importable(source, case["consumer"], "OriginalUniverses")
                for reparse in (True, False):
                    with self.subTest(name=name, reparse=reparse):
                        result = self.run_tool(base, case["tool"], source, reparse=reparse, **args)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertEqual(result["tool_messages"]["warnings"], [], result)
                        self.assert_importable(result["content"], case["consumer"], "ErasedUniverses")
                        self.assertIn(case["contains"], result["content"])

    def test_rewritten_numeral_types_compile_for_an_independent_consumer(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {case["name"]: case for case in contract["additional_cases"]}
        names = ("erase an inferred result with integer numerals", "erase an inferred local proof with integer numerals",
                 "expand scoped notation with integer numerals")
        with core_gateway() as base:
            for name in names:
                with self.subTest(case=name):
                    case = cases[name]
                    options = case["args"].copy()
                    source = options.pop("content")
                    self.assert_importable(source, case["consumer"], "Original")
                    rewritten = self.run_tool(base, case["tool"], source, **options)
                    self.assertEqual(rewritten["lean_messages"]["errors"], [], rewritten["content"])
                    self.assertNotEqual(rewritten["content"], source)
                    self.assert_importable(rewritten["content"], case["consumer"], "Rewritten")

    def test_rename_preserves_values_for_an_independent_consumer(self):
        cases = [
            ("local parameter", "def old := 7\ndef read (renamed : Nat) := old",
             {"Demo.old": "Demo.renamed"}, "example : Demo.read 3 = 7 := rfl"),
            ("quoted projection", "def «old.pair» : Nat × Nat := (7, 8)\n"
             "def read («new.pair» : Nat × Nat) := «old.pair».fst",
             {"Demo.«old.pair»": "Demo.«new.pair»"}, "example : Demo.read (3, 4) = 7 := rfl"),
            ("nearer namespace", "def old := 7\nnamespace Inner\ndef renamed := 3\ndef read := old\nend Inner",
             {"Demo.old": "Demo.renamed"}, "example : Demo.Inner.read = 7 := rfl"),
            ("existing rooted reference", "def old : Nat × Nat := (7, 8)\n"
             "def read (Demo : Nat) := _root_.Demo.old.snd", {"Demo.old": "Demo.renamed"},
             "example : Demo.read 3 = 8 := rfl"),
            ("move to another namespace", "def old := 7\ndef read := old",
             {"Demo.old": "Other.newName"}, "example : Other.newName = 7 := rfl\nexample : Demo.read = 7 := rfl"),
            ("same suffix in imports", "def succ := 7\ndef read := (succ, Nat.succ 2)",
             {"succ": "other"}, "example : Demo.read = (7, 3) := rfl"),
            ("existing reference captured by new declaration",
             "namespace Other\ndef val := 3\nend Other\nopen Other\ndef old := 7\ndef read := (val, old)",
             {"Demo.old": "Demo.val"}, "example : Demo.read = (3, 7) := rfl"),
            ("keyword and private name", "private def old := 7\ndef read («if» : Nat) := old",
             {"Demo.old": "Demo.«if»"}, "example : Demo.read 3 = 7 := rfl"),
            ("namespace member lists", "namespace A\ndef old := 7\nend A\nnamespace B\nexport A (old)\nend B\n"
             "open A (old) in def read (renamed : Nat) := old", {"Demo.A.old": "Demo.A.renamed"},
             "example : Demo.B.renamed = 7 := rfl\nexample : Demo.read 3 = 7 := rfl"),
            ("mutual recursion across namespaces",
             "mutual\n def even : Nat → Bool\n  | 0 => true\n  | n + 1 => odd n\n"
             " def odd : Nat → Bool\n  | 0 => false\n  | n + 1 => even n\nend",
             {"Demo.even": "Other.even", "Demo.odd": "Other.odd"}, "example : Other.even 4 = true := rfl"),
            ("shadowed recursive call", "def old (count : Nat) : Nat → Nat\n"
             "  | 0 => count\n  | n + 1 => old count n + 1", {"Demo.old": "Demo.count"},
             "example : Demo.count 2 3 = 5 := rfl"),
            ("recursive use", "def old : Nat → Nat\n  | 0 => 0\n  | n + 1 => old n + 1",
             {"Demo.old": "Demo.count"}, "example : Demo.count 3 = 3 := rfl"),
        ]
        with core_gateway() as base:
            for label, body, mapping, reader in cases:
                with self.subTest(case=label):
                    source = "import Init\nnamespace Demo\n" + body + "\nend Demo"
                    self.assertEqual(self.run_tool(base, "check", source)["lean_messages"]["errors"], [])
                    result = self.run_tool(base, "rename", source, declarations=mapping)
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    self.assert_importable(result["content"], reader, "Renamed")

    def test_rename_keeps_exports_when_declarations_move_to_other_namespaces(self):
        body = ("namespace Values\ndef moved : Nat := 7\ndef retained : Nat := 8\n"
                "def toRoot : Nat := 5\nend Values\nnamespace Publication\n")
        original = ("example : Publication.moved = 7 := rfl\n"
                    "example : Publication.toRoot = 5 := rfl")
        renamed = ("example : Publication.renamed = 7 := rfl\n"
                   "example : Publication.rootName = 5 := rfl")
        mapping = {"Values.moved": "Destination.renamed", "Values.toRoot": "rootName"}
        cases = (
            ("mixed", "export Values (\n  moved -- moved member\n  retained -- retained member\n)\n"
             "export Values (toRoot) -- original export comment\n", True),
            ("all moved", "export Values (moved toRoot) -- original export comment\n", False),
            ("wrapped", "open Nat in export Values (moved retained) -- original export comment\n"
             "export Values (toRoot)\n", True),
        )
        with core_gateway() as base:
            for label, selectors, keeps_member in cases:
                with self.subTest(export=label):
                    contents = "import Init\n" + body + selectors + "end Publication\n"
                    if label == "wrapped":
                        contents = contents.replace("\n", "\r\n")
                    keep = "\nexample : Publication.retained = 8 := rfl" if keeps_member else ""
                    self.assert_importable(contents, original + keep, "OriginalMove")
                    result = self.run_tool(base, "rename", contents, declarations=mapping)
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["errors"], [], result)
                    if label == "wrapped":
                        self.assertEqual(result["content"].count("\r\n"), result["content"].count("\n"))
                    for comment in ("-- original export comment", "-- moved member", "-- retained member"):
                        if comment in selectors:
                            self.assertEqual(result["content"].count(comment), 1)
                    self.assert_importable(result["content"], renamed + keep, "RenamedMove")

        source = ("import Init\nnamespace Values\ndef old : Nat := 5\nend Values\n"
                  "open Nat in export Values (old /- preserve inside -/) -- preserve after\n")
        consumer = "example : rootName = 5 := rfl"
        self.assert_importable(source, consumer.replace("rootName", "old"), "OriginalAtRoot")
        with core_gateway() as base:
            result = self.run_tool(base, "rename", source, declarations={"Values.old": "rootName"})
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assertNotIn("export", result["content"])
        self.assertIn("/- preserve inside -/", result["content"])
        self.assertIn("-- preserve after", result["content"])
        self.assert_importable(result["content"], consumer, "RenamedAtRoot")

    def test_rename_keeps_command_term_and_tactic_open_selectors_importable(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "move an opened declaration into another namespace")
        source = case["args"]["content"] + (
            "section\n"
            "open Fixture.Values renaming moved -> marker, retained -> keep\n"
            "def commandRead := marker * 10 + keep\n"
            "end\n"
            "open Fixture.Values (\n"
            "  moved -- retain member comment\n"
            "  retained) in\n"
            "def commandOnly := moved + retained\n"
            "def tacticRead : Nat := by\n"
            "  open Fixture.Values renaming moved -> marker in exact marker\n"
            "def hiddenRead : Nat :=\n"
            "  open Fixture.Values hiding moved /- retain hiding comment -/ extra in by exact retained\n"
            "def tacticHiding : Nat := by\n"
            "  open Fixture.Values hiding moved in exact retained\n"
            "def sameSpelling : Nat :=\n"
            "  open Fixture.Values renaming moved -> moved in by exact moved\n"
        )
        consumer = case["consumer"] + (
            "\nexample : commandRead = 81 := rfl\n"
            "example : commandOnly = 18 := rfl\n"
            "example : tacticRead = 7 := rfl\n"
            "example : hiddenRead = 11 := rfl\n"
            "example : tacticHiding = 11 := rfl\n"
            "example : sameSpelling = 7 := rfl\n"
        )
        self.assert_importable(source, consumer.replace("Destination.fresh", "Fixture.Values.moved"),
                               "BeforeRenameOpen")
        with core_gateway() as base:
            for destination in ("Fixture.Values.fresh", "Destination.fresh"):
                for ignore_imports in (True, False):
                    with self.subTest(destination=destination, ignore_imports=ignore_imports):
                        contents = source if ignore_imports else source.replace("\n", "\r\n")
                        renamed = self.run_tool(base, "rename", contents, ignore_imports=ignore_imports,
                                                declarations={"Fixture.Values.moved": destination})
                        rewritten = renamed["content"]
                        self.assertEqual(renamed["tool_messages"]["errors"], [], renamed)
                        self.assertEqual(renamed["lean_messages"]["errors"], [], rewritten)
                        self.assertEqual(rewritten.count("\n"), contents.count("\n"))
                        for comment in (case["contains"], "-- retain member comment", "/- retain hiding comment -/"):
                            self.assertEqual(rewritten.count(comment), 1, rewritten)
                        self.assertIn("fresh -> moved", rewritten)
                        self.assert_importable(rewritten, consumer.replace("Destination.fresh", destination),
                                               "AfterRenameOpen")

    def test_rename_preserves_locally_scoped_notation_in_an_imported_module(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in catalog["additional_cases"]
                 if case["name"] == "rename a declaration under local Lean notation")
        options = case["args"].copy()
        source = options.pop("content")
        self.assert_importable(source, case["consumer"], "OriginalNames")
        with core_gateway() as base:
            renamed = self.run_tool(base, case["tool"], source, **options)
        self.assertEqual(renamed["tool_messages"]["errors"], [], renamed)
        self.assertEqual(renamed["lean_messages"]["errors"], [], renamed)
        self.assertIn(case["contains"], renamed["content"])
        self.assert_importable(renamed["content"], case["consumer"], "ScopedNames")

    def test_rename_keeps_exported_aliases_callable_from_another_module(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "rename a declaration referenced by exported aliases")
        options = case["args"].copy()
        source = options.pop("content")
        original_consumer = case["consumer"].replace(".renamed", ".original")
        self.assert_importable(source, original_consumer, "OriginalExports")
        with core_gateway() as base:
            for reparse in (True, False):
                with self.subTest(reparse=reparse):
                    result = self.run_tool(base, case["tool"], source, reparse=reparse, **options)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["tool_messages"]["errors"], [], result)
                    self.assertIn(case["contains"], result["content"])
                    self.assertIn("chosen.fst", result["content"])
                    self.assertIn("-- preserve this comment", result["content"])
                    self.assert_importable(result["content"], case["consumer"], "RenamedExports")

    def test_rename_updates_macro_quotations_without_rebinding_locals(self):
        source = ("import Init\nnamespace Values\ndef old : Nat := 5\nend Values\n"
                  "structure Box where\n  old : Nat\n"
                  "macro \"five\" : term => `(Values.old)\n"
                  "open Values in\nmacro \"openedFive\" : term => `(old)\n"
                  "macro \"localValue\" : term => `(let Values : Box := ⟨9⟩; Values.old)\n"
                  "def immediate : Nat := five\n")
        consumer = ("example : five = 5 := rfl\nexample : openedFive = 5 := rfl\n"
                    "example : localValue = 9 := rfl\nexample : immediate = 5 := rfl")
        self.assert_importable(source, consumer, "OriginalQuotes")
        with core_gateway() as base:
            result = self.run_tool(base, "rename", source, declarations={"Values.old": "Values.renamed"})
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assert_importable(result["content"], consumer, "RenamedQuotes")
        self.assertIn("def immediate : Nat := five", result["content"])

    def test_rename_preserves_prechecked_tactic_and_private_quotations(self):
        source = ("import Init\nnamespace Values\ndef old : Nat := 5\n"
                  "private def secret : Nat := 6\n"
                  "macro \"six\" : term => `(secret)\nend Values\n"
                  "macro \"five\" : term => ``(Values.old)\n"
                  "macro \"proveFive\" : tactic => `(tactic| exact (rfl : Values.old = 5))\n")
        consumer = ("example : five = 5 := rfl\nexample : five = 5 := by proveFive\n"
                    "example : six = 6 := rfl")
        self.assert_importable(source, consumer, "OriginalQuotationKinds")
        with core_gateway() as base:
            result = self.run_tool(base, "rename", source,
                                   declarations={"Values.old": "Values.renamed", "Values.secret": "Values.hidden"})
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assert_importable(result["content"], consumer, "RenamedQuotationKinds")

    def test_rename_preserves_macro_captures_in_a_simultaneous_swap(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (case for case in catalog["additional_cases"]
                 if case["name"] == "swap declarations captured by a Lean macro")
        options = case["args"].copy()
        source = options.pop("content")
        self.assert_importable(source, case["consumer"], "OriginalCaptures")
        with core_gateway() as base:
            result = self.run_tool(base, case["tool"], source, **options)
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assertIn(case["contains"], result["content"])
        self.assert_importable(result["content"], case["consumer"], "SwappedCaptures")

    def test_rename_updates_nested_quotations_and_protects_existing_captures(self):
        source = ("import Init\ndef shared : Nat := 7\n"
                  "namespace Values\ndef old : Nat := 5\n"
                  "macro \"readShared\" : term => `(shared)\nend Values\n"
                  "macro \"defineFive\" : command => "
                  "`(command| macro \"nestedFive\" : term => `(Values.old))\n")
        consumer = ("defineFive\nexample : nestedFive = 5 := rfl\n"
                    "example : readShared = 7 := rfl")
        self.assert_importable(source, consumer, "OriginalNestedQuotes")
        with core_gateway() as base:
            result = self.run_tool(base, "rename", source, declarations={"Values.old": "Values.shared"})
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assert_importable(result["content"], consumer, "RenamedNestedQuotes")

    def test_root_recursive_renames_remain_callable_from_another_module(self):
        cases = [
            ("generated name already in scope",
             "def old (count count_1 : Nat) : Nat → Nat\n"
             "  | 0 => count_1\n  | n+1 => old count (count_1 + count) n",
             {"old": "count"}, "example : count (count := 2) (count_1 := 3) 4 = 11 := rfl"),
            ("dependent result and projection",
             "def old (pick : Nat) : (n : Nat) → Fin (n + 1)\n"
             "  | 0 => 0\n  | n+1 => (old pick n).castSucc",
             {"old": "pick"}, "example : (pick 4 3).val = 0 := rfl"),
            ("section type hidden at recursive call",
             "section\nvariable {α : Type u}\ndef old (pick : α) : Nat → α\n"
             "  | 0 => pick\n  | n+1 => let α := true; if α then old pick n else pick\nend",
             {"old": "pick"}, "example : pick 7 3 = 7 := rfl"),
            ("nested explicit calls and comments",
             "def old {α : Type u} (pick recursiveCall : α) : Nat → α\n"
             "  | 0 => pick\n  | n+1 => @ /- outer -/ old α (@ /- inner -/ old α pick recursiveCall n) recursiveCall n",
             {"old": "pick"}, "example : @pick Bool true false 3 = true := rfl"),
            ("named implicit and instance arguments",
             "def old {α : Type u} [Inhabited α] («if» : Nat) : Nat → α\n"
             "  | 0 => default\n  | n+1 => old (α := α) «if» n",
             {"old": "«if»"}, "example : «if» (α := Bool) 7 2 = false := rfl"),
            ("simultaneous mutual renames",
             "mutual\n def old (ping ping_1 : Nat) : Nat → Nat\n"
             "  | 0 => ping\n  | n+1 => other ping ping_1 n\n"
             " def other (ping ping_1 : Nat) : Nat → Nat\n"
             "  | 0 => ping_1\n  | n+1 => old ping ping_1 n\nend",
             {"old": "ping", "other": "ping_1"},
             "example : ping 2 3 3 = 3 := rfl\nexample : ping_1 2 3 1 = 2 := rfl"),
            ("renamed indexed type with an implicit parameter",
             "structure Box {α : Type u} (value : α) where\n  item : α\n"
             "def old {α : Type u} {v : α} (pick : Box v) : Nat → Box v\n"
             "  | 0 => pick\n  | n+1 => old pick n",
             {"old": "pick", "Box": "Crate"}, "example : (pick (v := true) ⟨false⟩ 3).item = false := rfl"),
            ("renamed type shadowed by a parameter",
             "abbrev OldTy := Nat\ndef old (pick Crate : OldTy) : Nat → OldTy\n"
             "  | 0 => Crate\n  | n+1 => old pick Crate n",
             {"old": "pick", "OldTy": "Crate"}, "example : pick 2 4 3 = 4 := rfl"),
        ]
        with core_gateway() as base:
            for label, source, mapping, consumer in cases:
                with self.subTest(case=label):
                    result = self.run_tool(base, "rename", "import Init\n" + source, declarations=mapping)
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    if "/- outer -/" in source:
                        self.assertIn("/- outer -/", result["content"])
                        self.assertIn("/- inner -/", result["content"])
                    self.assert_importable(result["content"], consumer, "Renamed")

    def test_core_lemma_lifting_returns_importable_declarations(self):
        have = ("import Init\nnamespace CoreProof\ntheorem answer (n : Nat) : n = n := by\n"
                "  have h : n = n := rfl\n  exact h\nend CoreProof\n")
        hole = ("import Init\nnamespace CoreProof\ntheorem answer (n : Nat) : n = n ∧ True := by\n"
                "  constructor\n  · sorry\n  · trivial\nend CoreProof\n")
        with core_gateway() as base:
            lifted = self.run_tool(base, "have2lemma", have, reconstruct_callsite=True, include_have_body=True)
            self.assertEqual(lifted["lemma_names"], ["CoreProof.answer.h"])
            self.assertEqual(lifted["lean_messages"]["errors"], [])
            checked = self.run_tool(base, "verify_proof", lifted["content"], formal_statement=have)
            self.assertIs(checked["okay"], True, checked)
            self.assert_importable(lifted["content"],
                                   "example (n : Nat) : n = n := CoreProof.answer.h n", "CoreLift")

            lifted = self.run_tool(base, "sorry2lemma", hole, reconstruct_callsite=True)
            self.assertEqual(lifted["lemma_names"], ["CoreProof.answer.sorried"])
            self.assertEqual(lifted["lean_messages"]["errors"], [])
            repaired = self.run_tool(base, "repair_proofs", lifted["content"], names=lifted["lemma_names"],
                                     repairs=["apply_terminal_tactics"], terminal_tactics=["rfl"])
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
            checked = self.run_tool(base, "verify_proof", repaired["content"], formal_statement=hole)
            self.assertIs(checked["okay"], True, checked)
            self.assert_importable(repaired["content"],
                                   "example (n : Nat) : n = n ∧ True := CoreProof.answer n", "CoreRepair")

    def test_macro_lemma_lifting_keeps_proofs_that_depend_on_their_sibling(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"] if row["name"] ==
                    "keep a macro proof that depends on an earlier declaration from the same invocation")
        options = case["args"].copy()
        source = options.pop("content")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    lifted = self.run_tool(base, case["tool"], source, ignore_imports=ignore_imports, **options)
                    self.assertEqual(lifted["lemma_names"], case["expected"]["lemma_names"], lifted)
                    self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
                    self.assertEqual(lifted["tool_messages"]["errors"], [], lifted)
                    self.assertTrue(any(warning.endswith("lifting introduced Lean errors")
                                        for warning in lifted["tool_messages"]["warnings"]), lifted)
                    self.assertIn(case["contains"], lifted["content"])
                    checked = self.run_tool(base, "verify_proof", lifted["content"], formal_statement=source,
                                            ignore_imports=ignore_imports)
                    self.assertIs(checked["okay"], True, checked)
                    self.assert_importable(lifted["content"], case["consumer"], "ScopedMacroLift")

    def test_lifted_section_bindings_replay_in_a_separate_module(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {case["name"]: case for case in catalog["additional_cases"]}
        with core_gateway() as base:
            for name, higher_priority in (
                ("lift a proof with an included section variable", False),
                ("lift a signature after local notation becomes ambiguous", False),
                ("lift a signature after local notation becomes ambiguous", True),
            ):
                with self.subTest(case=name, higher_priority=higher_priority):
                    case = cases[name]
                    options = case["args"].copy()
                    source = options.pop("content")
                    if higher_priority:
                        source = source.replace('local notation "counter" => Unit',
                                                'local notation (priority := high) "counter" => Unit')
                    lifted = self.run_tool(base, case["tool"], source, **options)
                    self.assertEqual(lifted["lemma_names"], case["expected"]["lemma_names"])
                    self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
                    self.assertEqual(lifted["tool_messages"]["errors"], [], lifted)
                    self.assertIn(case["contains"], lifted["content"])
                    self.assertIs(self.run_tool(base, "verify_proof", lifted["content"],
                                               formal_statement=source)["okay"], True)
                    self.assert_importable(lifted["content"], case["consumer"], "IncludedLift")

            hole = ("import Init\nclass Counter where\n  count : Nat\nsection\n"
                    "variable [Counter] in\ntheorem answer : Counter.count = Counter.count := by\n"
                    "  have h : Counter.count = Counter.count := sorry\n  exact h\nend\n")
            lifted = self.run_tool(base, "sorry2lemma", hole, include_whole_context=False,
                                   reconstruct_callsite=True, extract_errors=False)
            self.assertEqual(lifted["lemma_names"], ["answer.sorried"])
            self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
            self.assertEqual(lifted["tool_messages"]["errors"], [], lifted)
            repaired = self.run_tool(base, "repair_proofs", lifted["content"], names=lifted["lemma_names"],
                                     repairs=["apply_terminal_tactics"], terminal_tactics=["rfl"])
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
            self.assertIs(self.run_tool(base, "verify_proof", repaired["content"],
                                       formal_statement=hole)["okay"], True)
            equality = "@Counter.count ⟨4⟩ = @Counter.count ⟨4⟩"
            self.assert_importable(repaired["content"],
                                   f"example : {equality} := @answer.sorried ⟨4⟩\n"
                                   f"example : {equality} := @answer ⟨4⟩", "InstanceLift")

    def test_lifted_proof_survives_normalization_and_merge(self):
        source = ("import Init\nsection\nvariable (n : Nat)\ninclude n\n"
                  "theorem answer : n = n ∧ True := by\n"
                  "  have h : n = n := rfl\n  exact ⟨h, trivial⟩\nend\n"
                  "section Cleanup\ndef normalizedValue : Nat := 7\nend Cleanup\n")
        with core_gateway() as base:
            lifted = self.run_tool(base, "have2lemma", source, include_have_body=True,
                                   include_whole_context=False, reconstruct_callsite=True)
            self.assertEqual(lifted["lemma_names"], ["answer.h"], lifted)
            self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
            self.assertEqual(lifted["tool_messages"]["errors"], [], lifted)
            normalized = self.run_tool(base, "normalize", lifted["content"],
                                       normalizations=["remove_sections", "expand_decl_names"])
            self.assertNotIn("section Cleanup", normalized["content"])
            self.assertIn("include n", normalized["content"])
            self.assertEqual(normalized["lean_messages"]["errors"], [], normalized)
            self.assertEqual(normalized["tool_messages"]["errors"], [], normalized)
            merged = self.run_tool(base, "merge", "", ignore_imports=False, documents=[
                normalized["content"], "import Init\ndef independentFlag : Bool := true\n",
            ])
            self.assertEqual(merged["lean_messages"]["errors"], [], merged)
            self.assertEqual(merged["tool_messages"]["errors"], [], merged)
            verified = self.run_tool(base, "verify_proof", merged["content"], formal_statement=source)
            self.assertIs(verified["okay"], True, verified)
            self.assert_importable(merged["content"],
                                   "example : 4 = 4 := answer.h 4\n"
                                   "example : 4 = 4 ∧ True := answer 4\n"
                                   "example : normalizedValue = 7 := rfl\n"
                                   "example : independentFlag = true := rfl\n", "ComposedLift")

    def test_lifted_quoted_names_compile_in_a_separate_module(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        by_name = {case["name"]: case for case in catalog["additional_cases"]}
        names = ("lift a proof whose quoted binder shadows notation", "reconstruct a hole under quoted Lean names")
        with core_gateway() as base:
            for name in names:
                with self.subTest(case=name):
                    case = by_name[name]
                    options = case["args"].copy()
                    result = self.run_tool(base, case["tool"], options.pop("content"), **options)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["lemma_names"], case["expected"]["lemma_names"])
                    source = result["content"]
                    self.assertIn(case["contains"], source)
                    if case.get("unfinished"):
                        source = source.replace(":= sorry", ":= rfl")
                    checked = self.run_tool(base, "check", source)
                    self.assertIs(checked["okay"], True, checked)
                    self.assertEqual(checked["failed_declarations"], [])
                    self.assert_importable(source, case["consumer"], "QuotedProof")

    def test_lifted_tactic_keeps_its_inferred_local_instance(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "lift a tactic that needs an inferred local instance")
        options = case["args"].copy()
        with core_gateway() as base:
            result = self.run_tool(base, case["tool"], options.pop("content"), **options)
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertEqual(result["lemma_names"], case["expected"]["lemma_names"])
            self.assert_importable(result["content"], case["consumer"], "InferredHave")

    def test_lifted_tactic_keeps_declared_universes_in_both_context_modes(self):
        setup = "import Init\ntheorem answer.{u} : Nonempty (Type u) := by\n  let T := Type u\n"
        cases = [("guard_expr Type u = Type u", False, False), ("guard_expr Type u = Type u", True, True),
                 ("clear T", False, True)]
        with core_gateway() as base:
            for tactic, whole, keeps_let in cases:
                with self.subTest(tactic=tactic, whole=whole):
                    content = (setup + f"  have h : True := by\n    {tactic}\n    exact True.intro\n"
                               "  cases h\n  exact ⟨PUnit.{u+1}⟩\n")
                    self.assert_importable(content, "example : Nonempty Type := answer.{0}", "OriginalTacticUniverse")
                    result = self.run_tool(base, "have2lemma", content, include_have_body=True,
                                           include_whole_context=whole, reconstruct_callsite=True)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["lemma_names"], ["answer.h"])
                    name = "answer.h.{1}" if keeps_let else "answer.h"
                    self.assert_importable(result["content"],
                                           f"example : True := {name}\nexample : Nonempty Type := answer.{{0}}",
                                           "LiftedTacticUniverse")

    def test_lifted_holes_use_the_emitted_lemma_universes(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "reuse a lifted hole with a universe in a retained let")
        options = case["args"].copy()
        source = options.pop("content")
        options.pop("merge_duplicates")
        branch_with_let = "    · let T := Type u\n      exact sorry\n"
        branch_without_let = "    · exact sorry\n"
        swapped = source.replace(branch_with_let + branch_without_let, branch_without_let + branch_with_let)
        self.assertNotEqual(source, swapped)
        with core_gateway() as base:
            for first_polymorphic, content in ((True, source), (False, swapped)):
                for merge in (False, True):
                    with self.subTest(first_polymorphic=first_polymorphic, merge=merge):
                        result = self.run_tool(base, case["tool"], content, merge_duplicates=merge, **options)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        expected = ["answer.sorried"] if merge else ["answer.sorried", "answer.sorried_1"]
                        self.assertEqual(result["lemma_names"], expected)
                        if first_polymorphic and merge:
                            self.assertIn(case["contains"], result["content"])
                        filled = result["content"].replace(":= sorry", ":= by exact True.intro")
                        consumer = case["consumer"] if first_polymorphic else case["consumer"].replace(".{1}", "")
                        self.assert_importable(filled, consumer, "LiftedHoleUniverses")

    def test_lifted_lemma_preserves_typed_local_definitions(self):
        prefix = ("import Init\nnamespace TypedLocal\ntheorem answer (n : Nat) : (0 : Nat) = 0 := by\n"
                  "  let e : Fin (n + 1) := ⟨0, Nat.zero_lt_succ _⟩\n  have h : e.val = 0 := ")
        suffix = "\n  exact h\nend TypedLocal\n"
        formal = prefix + "rfl" + suffix
        with core_gateway() as base:
            for tool, body, name in (("have2lemma", "rfl", "TypedLocal.answer.h"),
                                     ("sorry2lemma", "sorry", "TypedLocal.answer.sorried")):
                with self.subTest(tool=tool):
                    lifted = self.run_tool(base, tool, prefix + body + suffix, reconstruct_callsite=True,
                                           include_have_body=True, include_whole_context=False)
                    self.assertEqual(lifted["lemma_names"], [name])
                    self.assertEqual(lifted["tool_messages"]["errors"], [])
                    self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
                    output = lifted["content"]
                    if tool == "sorry2lemma":
                        repaired = self.run_tool(base, "repair_proofs", output, names=[name],
                                                 repairs=["apply_terminal_tactics"], terminal_tactics=["rfl"])
                        self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 1)
                        output = repaired["content"]
                    verdict = self.run_tool(base, "verify_proof", output, formal_statement=formal)
                    self.assertIs(verdict["okay"], True, verdict)
                    self.assert_importable(output, f"example (n : Nat) : (0 : Nat) = 0 := {name} n", "TypedLocalLift")
            overridden = self.run_tool(base, "have2lemma", formal, include_have_body=True, reparse=False,
                                       delab_options={"pp.letVarTypes": False})
            self.assertIn("let e :=", overridden["content"])

    def test_lifted_have_bodies_keep_order_in_a_wide_proof(self):
        count = 256
        setup = f"import Init\nnamespace WideLift\ntheorem answer (α : Nat) : α + {count - 1} = α + {count - 1} := by\n"
        sites = []
        for i in range(count):
            proof = "rfl" if i % 2 == 0 else "by rfl"
            sites.append(f"  have h{i} : α + {i} = α + {i} := {proof}\n")
            if i < count - 1:
                sites.append(f"  clear h{i} -- α\n")
        source = setup + "".join(sites) + f"  exact h{count - 1}\nend WideLift\n"
        with core_gateway() as base:
            result = self.run_tool(base, "have2lemma", source, include_have_body=True,
                                   include_whole_context=False, reconstruct_callsite=True)
            self.assertEqual(result["lean_messages"]["errors"], [])
            self.assertEqual(result["tool_messages"]["warnings"], [])
            self.assertEqual(result["lemma_names"], [f"WideLift.answer.h{i}" for i in range(count)])
            verdict = self.run_tool(base, "verify_proof", result["content"], formal_statement=source)
            self.assertIs(verdict["okay"], True, verdict["failed_declarations"])

    def test_lifted_tactics_retain_locals_dropped_from_the_kernel_proof(self):
        with core_gateway() as base:
            for tactic in ("clear n", "guard_hyp n : Nat"):
                with self.subTest(tactic=tactic):
                    source = ("import Init\ntheorem answer (n : Nat) (unused : Bool) : True := by\n"
                              f"  have h : True := by\n    {tactic}\n    exact True.intro\n"
                              "  exact h\n")
                    self.assert_importable(source, "", "OriginalTactics")
                    result = self.run_tool(base, "have2lemma", source, include_have_body=True,
                                           include_whole_context=False, reconstruct_callsite=True)
                    self.assertEqual(result["lemma_names"], ["answer.h"])
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    reader = "example : Nat → True := @answer.h\nexample : True := answer 5 true\n"
                    self.assert_importable(result["content"], reader, "LiftedTactics")
                    verdict = self.run_tool(base, "verify_proof", result["content"], formal_statement=source)
                    self.assertIs(verdict["okay"], True, verdict)

    def test_lifted_proof_preserves_explicit_and_section_universes(self):
        source = ("import Init\nset_option Elab.async false\nnamespace Universes\nuniverse u\n"
                  "theorem answer.{v} (α : Type u) (x : α) : x = x := by\n"
                  "  have h : x = x := by\n    let T := Type v\n    rfl\n  exact h\nend Universes\n")
        consumer = ("example : true = true := @Universes.answer.h.{0, 1} Bool true\n"
                    "example : false = false := @Universes.answer.{0, 2} Bool false\n")
        with core_gateway() as base:
            for reconstruct in (False, True):
                with self.subTest(reconstruct=reconstruct):
                    result = self.run_tool(base, "have2lemma", source, reconstruct_callsite=reconstruct,
                                           include_have_body=True, include_whole_context=False)
                    self.assertEqual(result["lemma_names"], ["Universes.answer.h"])
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertFalse(result["tool_messages"]["errors"], result)
                    checked = self.run_tool(base, "verify_proof", result["content"], formal_statement=source)
                    self.assertIs(checked["okay"], True, checked)
                    self.assert_importable(result["content"], consumer, "LiftedUniverses")

    def test_lemma_lifting_keeps_recursive_proofs_in_scope(self):
        recursive = ("    have dependent : True := by\n      exact match n with\n"
                     "        | 0 => trivial\n        | n + 1 => second n\n")
        source = ("import Init\nnamespace RecursiveLift\nmutual\n"
                  "  theorem first (n : Nat) : True ∧ True := by\n"
                  "    have independent : True := trivial\n" + recursive +
                  "    exact ⟨independent, dependent⟩\n"
                  "  theorem second (n : Nat) : True := by\n    cases n with\n"
                  "    | zero => trivial\n    | succ n => exact (first n).2\nend\nend RecursiveLift\n")
        with core_gateway() as base:
            original = self.run_tool(base, "check", source)
            self.assertIs(original["okay"], True, original)
            lifted = self.run_tool(base, "have2lemma", source, include_have_body=True,
                                   include_whole_context=False, reconstruct_callsite=True)
            self.assertEqual(lifted["lemma_names"], ["RecursiveLift.first.independent"])
            self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
            self.assertEqual(lifted["tool_messages"]["errors"], [])
            self.assertIn("recursive declaration 'RecursiveLift.second'",
                          lifted["tool_messages"]["warnings"][0])
            self.assertIn(recursive, lifted["content"])
            verdict = self.run_tool(base, "verify_proof", lifted["content"], formal_statement=source)
            self.assertIs(verdict["okay"], True, verdict)
            self.assert_importable(lifted["content"], "example : True := RecursiveLift.first.independent",
                                   "MutualLift")

    def test_lifting_preserves_goals_that_depend_on_a_where_declaration(self):
        for strict in (True, False):
            header = "set_option autoImplicit false\n" if strict else ""
            base_source = (header + "def answer : Nat := by\n  have safe : True := trivial\n"
                           "  have linked : val = val := rfl\n  exact val\nwhere\n  val : Nat := 7\n")
            cases = (
                ("have2lemma", base_source, "answer.safe", "have linked : val = val := rfl"),
                ("sorry2lemma", base_source.replace(":= trivial", ":= sorry").replace(":= rfl", ":= sorry"),
                 "answer.sorried", "have linked : val = val := sorry"),
            )
            with core_gateway() as base:
                for tool, source, name, kept in cases:
                    with self.subTest(tool=tool, strict=strict):
                        result = self.run_tool(base, tool, source, theorems_only=False, reconstruct_callsite=True)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertEqual(result["tool_messages"]["errors"], [], result)
                        self.assertEqual(result["lemma_names"], [name], result)
                        self.assertEqual(len(result["tool_messages"]["warnings"]), 1, result)
                        self.assertIn("local declaration 'answer.val'", result["tool_messages"]["warnings"][0])
                        self.assertIn(kept, result["content"])
                        ready = result["content"].replace(f"theorem {name} : True := sorry", f"theorem {name} : True := trivial")
                        ready = ready.replace("have linked : val = val := sorry", "have linked : val = val := rfl")
                        checked = self.run_tool(base, "check", ready)
                        self.assertIs(checked["okay"], True, checked)
                        self.assertEqual(checked["failed_declarations"], [], checked)
                        consumer = f"example : True := {name}\nexample : answer = 7 := rfl\n"
                        self.assert_importable(ready, consumer, "ScopedLift")

    def test_lifting_preserves_proof_local_scopes_without_leaking_them(self):
        scoped_instance = (
            "import Init\ninductive Light where\n  | on\n  | off\n"
            "namespace Settings\nscoped instance : Inhabited Light := ⟨.on⟩\nend Settings\n"
            "theorem answer : True := by\n  open scoped Settings in\n"
            "    have linked : (default : Light) = .on := rfl\n  trivial\n"
            "theorem outside : True := by\n"
            "  fail_if_success exact (by let _ := (default : Light); trivial)\n  trivial\n"
        )
        classical = (
            "import Init\ntheorem answer (p : Prop) : True := by\n  classical\n"
            "  have linked : decide p = decide p := rfl\n  trivial\n"
            "theorem outside (_p : Prop) : True := by\n"
            "  fail_if_success exact (by let _ := decide _p; trivial)\n  trivial\n"
        )
        cases = (
            ("scoped instance", scoped_instance,
             "open scoped Settings in\nexample : (default : Light) = Light.on := {name}\n"),
            ("classical", classical, "example (p : Prop) : @decide p (Classical.propDecidable p) =\n"
             "    @decide p (Classical.propDecidable p) := {name} p\n"),
        )
        with core_gateway() as base:
            for scope, source, consumer in cases:
                original = self.run_tool(base, "check", source)
                self.assertIs(original["okay"], True, original)
                for tool, text, name, options in (
                    ("have2lemma", source, "answer.linked", {"include_have_body": True}),
                    ("sorry2lemma", source.replace(":= rfl", ":= sorry"), "answer.sorried", {"extract_errors": False}),
                ):
                    with self.subTest(tool=tool, scope=scope):
                        result = self.run_tool(base, tool, text, reconstruct_callsite=True,
                                               include_whole_context=False, **options)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertEqual(result["tool_messages"]["errors"], [], result)
                        self.assertEqual(result["lemma_names"], [name], result)
                        complete = result["content"].replace(":= sorry", ":= rfl")
                        checked = self.run_tool(base, "check", complete)
                        self.assertIs(checked["okay"], True, checked)
                        self.assertEqual(checked["failed_declarations"], [], checked)
                        self.assert_importable(complete, consumer.format(name=name), "LocalProofScope")

    def test_lifted_lemmas_keep_their_proof_local_options(self):
        header = (
            "import Lean\nopen Lean Elab Tactic\n"
            "def requireUniverses (enabled : Bool) : TacticM Unit := do\n"
            "  unless (← getOptions).getBool `pp.universes false == enabled do\n"
            '    throwError "incorrect proof-local option"\n'
            "theorem answer : True := by\n"
            "  set_option pp.universes true in\n"
            "    have linked : True := "
        )
        proof = "by\n      run_tac requireUniverses true\n      trivial"
        tail = "\n    exact linked\ntheorem outside : True := by\n  run_tac requireUniverses false\n  trivial\n"
        with core_gateway(imports="import Lean") as base:
            original = self.run_tool(base, "check", header + proof + tail)
            self.assertIs(original["okay"], True, original)
            for tool, body, name, options in (
                ("have2lemma", proof, "answer.linked", {"include_have_body": True}),
                ("sorry2lemma", "sorry", "answer.sorried", {"extract_errors": False}),
            ):
                with self.subTest(tool=tool):
                    lifted = self.run_tool(base, tool, header + body + tail,
                                           include_whole_context=False, reconstruct_callsite=True, **options)
                    self.assertEqual(lifted["lean_messages"]["errors"], [], lifted)
                    self.assertEqual(lifted["tool_messages"]["errors"], [], lifted)
                    self.assertEqual(lifted["lemma_names"], [name], lifted)
                    complete = lifted["content"].replace(
                        f"theorem {name} : True := sorry", f"theorem {name} : True := {proof}",
                    )
                    checked = self.run_tool(base, "check", complete)
                    self.assertIs(checked["okay"], True, checked)
                    self.assert_importable(complete, f"example : True ∧ True ∧ True := ⟨{name}, answer, outside⟩\n",
                                           "LiftedOptions")

    def test_lifted_lemma_names_match_the_compiled_module(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        macro = catalog["tools"]["have2lemma"]["args"]["content"].split("\n\n", 1)[0]
        cases = [
            ("have collision", "have2lemma",
             "namespace Demo\ntheorem answer.h : ¬False := id\ntheorem answer : True := by\n"
             "  have h : True := trivial\n  exact h\ntheorem answer.h_1 : 1 = 1 := rfl\nend Demo",
             ["Demo.answer.h_2"], "example : True := Demo.answer.h_2\nexample : ¬False := Demo.answer.h\n"
             "example : 1 = 1 := Demo.answer.h_1", "Demo.answer"),
            ("sorry collision", "sorry2lemma",
             "namespace Demo\ntheorem answer.sorried : ¬False := id\ntheorem answer : True ∧ True := by\n"
             "  constructor\n  · sorry\n  · trivial\nend Demo",
             ["Demo.answer.sorried_1"], "example : True := Demo.answer.sorried_1\nexample : ¬False := Demo.answer.sorried",
             "Demo.answer"),
            ("quoted components", "have2lemma",
             "namespace Demo\ntheorem «outer.part».answer.«h.k» : ¬False := id\n"
             "theorem «outer.part».answer : True := by\n  have «h.k» : True := trivial\n  exact «h.k»\nend Demo",
             ["Demo.«outer.part».answer.«h.k_1»"], "example : True := Demo.«outer.part».answer.«h.k_1»",
             "Demo.«outer.part».answer"),
            ("repeated name", "have2lemma", "namespace Demo\ntheorem answer : True ∧ True := by\n"
             "  constructor\n  · have h : True := trivial\n    exact h\n  · have h : True := trivial\n    exact h\nend Demo",
             ["Demo.answer.h", "Demo.answer.h_1"], "example : True ∧ True := ⟨Demo.answer.h, Demo.answer.h_1⟩", "Demo.answer"),
            ("qualified parent", "sorry2lemma", "namespace Outer\ntheorem Inner.answer : True ∧ 1 = 1 := by\n"
             "  constructor <;> sorry\nend Outer", ["Outer.Inner.answer.sorried", "Outer.Inner.answer.sorried_1"],
             "example : True ∧ 1 = 1 := ⟨Outer.Inner.answer.sorried, Outer.Inner.answer.sorried_1⟩", "Outer.Inner.answer"),
            ("root parent", "have2lemma", "namespace Outer\ntheorem _root_.rootAnswer : True := by\n"
             "  have h : True := trivial\n  exact h\nend Outer", ["rootAnswer.h"], "example : True := rootAnswer.h", "rootAnswer"),
            ("independent namespaces", "have2lemma", "\n".join("namespace " + ns + "\n"
             "theorem answer : True := by\n  have h : True := trivial\n  exact h\nend " + ns for ns in ("A", "B")),
             ["A.answer.h", "B.answer.h"], "example : True ∧ True := ⟨A.answer.h, B.answer.h⟩", "B.answer"),
            ("nested haves", "have2lemma", "theorem answer : True := by\n  have outer : True := by\n"
             "    have inner : True := trivial\n    exact inner\n  exact outer", ["answer.outer", "answer.inner"],
             "example : True ∧ True := ⟨answer.outer, answer.inner⟩", "answer"),
            ("shadowed nested call", "have2lemma",
             "namespace answer.answer\ntheorem inner : False → False := id\nend answer.answer\n"
             "theorem answer : True := by\n  have outer : True := by\n"
             "    have inner : True := trivial\n    exact inner\n  exact outer", ["answer.outer", "answer.inner"],
             "example : True ∧ True := ⟨answer.outer, answer.inner⟩", "answer"),
            ("quantified have", "have2lemma", "theorem answer : 0 = 0 := by\n"
             "  have h : ∀ n : Nat, n = n := fun n => rfl\n  exact h 0", ["answer.h"],
             "example : 3 = 3 := answer.h 3", "answer"),
            ("quantified hole", "sorry2lemma", "theorem answer (n : Nat) : ∀ m : Nat, m + n = m + n := sorry",
             ["answer.sorried"], "example : 3 + 2 = 3 + 2 := answer.sorried 2 3", "answer"),
            ("separate tactic contexts", "sorry2lemma",
             "theorem answer : (True → True) ∧ (False → False) := by\n  constructor <;> (intro h; sorry)",
             ["answer.sorried", "answer.sorried_1"],
             "example : True → True := answer.sorried\nexample : False → False := answer.sorried_1", "answer"),
            ("pending sibling", "sorry2lemma",
             "theorem answer : True ∧ 1 = 1 := by\n  constructor\n  sorry\n  rfl",
             ["answer.sorried"], "example : True := answer.sorried", "answer"),
            ("shadowed parent", "have2lemma", "theorem answer (answer : True) : True := by\n"
             "  have h : True := answer\n  exact h", ["answer.h"], "example : True := answer.h trivial", "answer"),
        ]
        level_macro = ('macro "lemma" name:ident ".{" us:ident,* "}" bs:bracketedBinder* ":" ty:term ":=" value:term : command =>\n'
                       '  `(theorem $name.{$us,*} $bs* : $ty := $value)\n')
        for label, prefix, name in [("declared universe", "", "answer.{u}"), ("section universe", "universe u\n", "answer")]:
            cases.append((label, "have2lemma", level_macro + "set_option autoImplicit false\nnamespace Demo\n" + prefix
                          + "theorem " + name + " (α : Type u) (x : α) : x = x := by\n  have h : x = x := rfl\n  exact h\nend Demo",
                          ["Demo.answer.h"], "example : 2 = 2 := Demo.answer.h Nat 2", "Demo.answer"))
        with core_gateway() as base:
            for label, tool, declarations, expected, reader, parent in cases:
                with self.subTest(label=label):
                    source = macro + "\n\n" + declarations
                    original = self.run_tool(base, "check", source)
                    self.assertEqual(original["lean_messages"]["errors"], [])
                    options = {"include_have_body": True} if tool == "have2lemma" else {}
                    result = self.run_tool(base, tool, source, reconstruct_callsite=True, **options)
                    self.assertEqual(result["lemma_names"], expected)
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assert_importable(result["content"], reader, "Lifted")
                    extracted = self.run_tool(base, "extract_decls", result["content"])["documents"]
                    refs = extracted[parent]["local_value_dependencies"]
                    self.assertTrue(any(name in refs for name in expected), (expected, refs))

    def test_lifted_lemmas_resolve_global_references_in_their_new_namespace(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        wanted = (
            "lift a proof without capturing a name in the lemma namespace",
            "lift a hole without changing its proposition in the lemma namespace",
            "lift a proof without replacing its instance in the lemma namespace",
        )
        with core_gateway() as base:
            for name in wanted:
                case = next(row for row in cases if row["name"] == name)
                with self.subTest(fixture=name):
                    args = dict(case["args"])
                    source = args.pop("content")
                    original = self.run_tool(base, "check", source)
                    self.assertEqual(original["lean_messages"]["errors"], [], original)
                    result = self.run_tool(base, case["tool"], source, **args)
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["errors"], [], result)
                    self.assertEqual(result["lemma_names"], case["expected"]["lemma_names"])
                    self.assert_importable(result["content"], case["consumer"] + "\n", "LiftedNamespace")

    def test_only_propositions_are_exported_as_lemmas(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        macro = catalog["tools"]["have2lemma"]["args"]["content"].split("\n\n", 1)[0]
        data = ("theorem answer (n : Nat) : True := by\n  have k := n + 1\n"
                "  have h : k = k := rfl\n  trivial")
        both = "theorem answer : ∃ _ : Nat, True := by\n  refine ⟨?_, ?_⟩ <;> sorry"
        separate = "theorem answer : True := by\n  let k : Nat := sorry\n  have h : True := sorry\n  exact h"
        cases = [
            ("have2lemma", data, "answer.h", "example (n : Nat) : n = n := answer.h n",
             "have k := n + 1", {"include_have_body": True}),
            ("have2lemma", data, "answer.h", "example (n : Nat) : n = n := answer.h n",
             "have k := n + 1", {"include_have_body": False}),
            ("sorry2lemma", both, "answer.sorried", "example : True := answer.sorried",
             "refine ⟨?_, ?_⟩ <;> sorry", {}),
            ("sorry2lemma", separate, "answer.sorried", "example : True := answer.sorried",
             "let k : Nat := sorry", {}),
        ]
        with core_gateway() as base:
            for tool, body, name, reader, kept, options in cases:
                with self.subTest(tool=tool, body=body, options=options):
                    source = macro + "\n\n" + body
                    result = self.run_tool(base, tool, source, reconstruct_callsite=True,
                                           include_whole_context=False, **options)
                    self.assertEqual(result["lemma_names"], [name])
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    self.assertTrue(any("data-valued goal" in msg for msg in result["tool_messages"]["warnings"]))
                    self.assertIn(kept, result["content"])
                    self.assert_importable(result["content"], reader, "Lifted")

    def test_lift_unsolved_goal_from_a_focused_branch(self):
        statement = "import Init\ntheorem answer : True ∧ (0 : Nat) = 0 := "
        source = statement + "by\n  constructor\n  · exact (sorry : True)\n  · skip\n"
        with core_gateway() as base:
            result = self.run_tool(base, "sorry2lemma", source, extract_sorries=False,
                                   extract_errors=True, reconstruct_callsite=True)
            self.assertEqual(result["lemma_names"], ["answer.unsolved"])
            self.assertIn("exact (sorry : True)", result["content"])
            self.assertIn("· skip", result["content"])
            lemma = self.run_tool(base, "repair_proofs", result["content"], names=["answer.unsolved"],
                                  repairs=["apply_terminal_tactics"], terminal_tactics=["rfl"])
            self.assertEqual(lemma["repair_stats"]["apply_terminal_tactics"], 1, lemma)
            self.assertIn("exact (sorry : True)", lemma["content"])
            self.assertIn("· skip", lemma["content"])
            repaired = self.run_tool(base, "repair_proofs", lemma["content"], names=["answer"],
                                      repairs=["apply_terminal_tactics"],
                                      terminal_tactics=["exact answer.unsolved", "exact True.intro"])
            self.assertIs(repaired["okay"], True, repaired)
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], 2, repaired)
            candidate = repaired["content"]
            self.assertIn("exact answer.unsolved", candidate)
            self.assert_importable(candidate, "example : True ∧ (0 : Nat) = 0 := answer\n", "FocusedGoals")
            verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=statement + "sorry")
            self.assertIs(verdict["okay"], True, verdict)

    def test_lift_selected_holes_and_focused_goals_from_two_mutual_blocks(self):
        source = (
            "import Init\nnamespace Claims\n-- αβ before the proof sites\n"
            "mutual\n"
            "  theorem natClaim (n : Nat) : n = n ∧ (1 : Nat) = 1 := by\n"
            "    constructor\n    · exact (sorry : n = n)\n    · skip\n"
            "  theorem untouched : True := trivial\n"
            "  theorem boolClaim (b : Bool) : b = b ∧ true = true := by\n"
            "    constructor\n    · sorry\n    · skip\n"
            "end\n"
            "mutual\n"
            "  theorem later : (3 : Nat) = 3 := by sorry\n"
            "  theorem complete : True := trivial\n"
            "end\nend Claims\n"
        )
        names = ["Claims.later", "Claims.boolClaim", "Claims.natClaim"]
        lifted = [
            "Claims.natClaim.sorried", "Claims.natClaim.unsolved",
            "Claims.boolClaim.sorried", "Claims.boolClaim.unsolved", "Claims.later.sorried",
        ]
        reader = (
            "example (n : Nat) : n = n := Claims.natClaim.sorried n\n"
            "example (b : Bool) : b = b := Claims.boolClaim.sorried b\n"
            "example : (1 : Nat) = 1 := Claims.natClaim.unsolved\n"
            "example : true = true := Claims.boolClaim.unsolved\n"
            "example : (3 : Nat) = 3 := Claims.later.sorried\n"
        )
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    options = {"ignore_imports": ignore_imports}
                    result = self.run_tool(base, "sorry2lemma", source, names=names, **options,
                                           include_whole_context=False, reconstruct_callsite=True)
                    self.assertEqual(result["lemma_names"], lifted, result)
                    self.assertIn("theorem untouched : True := trivial", result["content"])
                    self.assertIn("theorem complete : True := trivial", result["content"])
                    self.assertEqual(result["content"].count("· skip"), 2)
                    candidate = result["content"].replace("· skip", "· exact natClaim.unsolved", 1)
                    candidate = candidate.replace("· skip", "· exact boolClaim.unsolved", 1)
                    repaired = self.run_tool(base, "repair_proofs", candidate, names=lifted, **options,
                                             repairs=["apply_terminal_tactics"], terminal_tactics=["rfl"])
                    self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], len(lifted), repaired)
                    self.assertIs(repaired["okay"], True, repaired)
                    candidate = repaired["content"]
                    self.assert_importable(candidate, reader, "LiftedMutualGoals")
                    verdict = self.run_tool(base, "verify_proof", candidate, **options,
                                            formal_statement=source.replace("· skip", "· rfl"))
                    self.assertIs(verdict["okay"], True, verdict)
                    self.assertEqual(verdict["failed_declarations"], [], verdict)

    def test_lifted_calls_forward_unnamed_local_arguments(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        cases = {case["name"]: case for case in catalog["additional_cases"]}
        with core_gateway() as base:
            for name in ("reconstruct lifted calls under an anonymous match pattern",
                         "copy a macro tactic that renames an unnamed hypothesis",
                         "pass an unnamed hypothesis to a lifted obligation"):
                case = cases[name]
                for ignore_imports in (True, False):
                    with self.subTest(case=name, ignore_imports=ignore_imports):
                        args = dict(case["args"])
                        original = args.pop("content")
                        result = self.run_tool(base, case["tool"], original, ignore_imports=ignore_imports, **args)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        self.assertEqual(result["tool_messages"]["errors"], [], result)
                        self.assertEqual(result["lemma_names"], case["expected"]["lemma_names"])
                        self.assertIn(case["contains"], result["content"])
                        complete = result["content"]
                        if case["tool"] == "sorry2lemma":
                            complete = complete.replace(" := sorry", " := by assumption", 1)
                        verified = self.run_tool(base, "verify_proof", complete, formal_statement=original,
                                                 ignore_imports=ignore_imports)
                        self.assertIs(verified["okay"], True, verified)
                        self.assert_importable(complete, case["consumer"] + "\n", "LiftedAnonymous")

    def test_lifted_hole_forwards_a_strict_implicit_binder(self):
        source = "import Init\ntheorem answer ⦃n : Nat⦄ : True := by\n  exact (sorry : True)\n"
        with core_gateway() as base:
            lifted = self.run_tool(base, "sorry2lemma", source, include_whole_context=True,
                                   reconstruct_callsite=True)
            self.assertEqual(lifted["lemma_names"], ["answer.sorried"])
            self.assertEqual(lifted["lean_messages"]["errors"], [], lifted["content"])
            self.assertIn("@answer.sorried n", lifted["content"])
            complete = lifted["content"].replace(":= sorry", ":= True.intro")
            self.assert_importable(complete, "example : True := @answer 7\n", "ImplicitHole")
            verdict = self.run_tool(base, "verify_proof", complete, formal_statement=source)
            self.assertIs(verdict["okay"], True, verdict)
            self.assertEqual(verdict["failed_declarations"], [])

    def test_lifted_lemmas_keep_their_proof_scope(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        macro = catalog["tools"]["have2lemma"]["args"]["content"].split("\n\n", 1)[0]
        local = ("theorem answer (n : Nat) : n + 1 = n + 1 := by\n"
                 "  let «κ.one» := n + 1\n  have h : «κ.one» = «κ.one» := Eq.refl «κ.one»\n  exact h")
        dependent = ("theorem answer (n : Nat) : n + 2 = n + 2 → ∀ m : Nat, n + 2 + m = n + 2 + m := by\n"
                     "  let k := n + 1\n  let l := k + 1\n  intro hp\n"
                     "  have h : ∀ m : Nat, l + m = l + m := by\n"
                     "    intro m\n    exact congrArg (· + m) (show l = k + 1 from hp)\n  exact h")
        scoped = ("namespace Other\ndef val := 7\nend Other\n"
                  "set_option autoImplicit false in\nopen Other in\n"
                  "theorem answer : val = 7 := by\n  have h : val = 7 := by change val = 7; rfl\n  exact h")
        cases = [
            ("implicit, strict implicit and instance binders",
             "theorem answer {α : Type} ⦃β : Type⦄ [Nonempty α] (x : α) (y : β) : x = x := by\n"
             "  have h : x = x := rfl\n  exact h",
             "example : true = true := answer.h (β := Nat) true 3", {}),
            ("two anonymous instances",
             "class Pick where\n  value : Nat\n"
             "theorem answer [Pick] [Pick] : Pick.value = Pick.value := by\n"
             "  have h : Pick.value = Pick.value := rfl\n  exact h",
             "example (first second : Pick) : @Pick.value second = @Pick.value second := @answer.h first second", {}),
            # Defaults belong to the exported declaration. Some Lean versions erase
            # that annotation from the local context used to construct the new lemma.
            ("optional parameter",
             "theorem answer (n : Nat := 7) : n = n := by\n  have h : n = n := rfl\n  exact h",
             "example : 7 = 7 := answer\nexample : 9 = 9 := answer (n := 9)\n"
             "example : ∀ n : Nat, n = n := @answer.h\nexample : 9 = 9 := answer.h (n := 9)", {}),
            ("local definition", local, "example (n : Nat) : n + 1 = n + 1 := answer.h n", {}),
            ("dependent definitions", dependent, "example (n : Nat) (h : n+2 = n+2) (m : Nat) : "
             "n+2+m = n+2+m := answer.h n h m", {}),
            ("cleaned context", local, "example : 10 = 10 := answer.h 9", {"include_whole_context": False}),
            ("definition used only in the proof",
             "theorem answer (unused : Nat) (impossible : False) : True := by\n  let bottom := impossible\n"
             "  have h : True := False.elim bottom\n  exact h",
             "example (impossible : False) : True := @answer.h impossible", {"include_whole_context": False}),
            ("hypothesis selected by a tactic",
             "theorem answer (unused : Nat) (impossible : False) : True := by\n"
             "  have h : True := by exfalso; assumption\n  exact h",
             "example (impossible : False) : True := @answer.h impossible", {"include_whole_context": False}),
            ("shadowed parameter",
             'theorem answer (x : Nat) (hx : x = 0) : True := by\n  let x := "new"\n'
             '  have h : x = "new" := Eq.refl x\n  exact True.intro',
             'example (n : Nat) (h : n = 0) : "new" = "new" := @answer.h n h', {}),
            ("shadow removed by context cleanup",
             'theorem answer (x : Nat) (hx : x = 0) : x = 0 := by\n  let x := "unused"\n'
             '  have h := hx\n  exact h',
             "example (n : Nat) (h : n = 0) : n = 0 := @answer.h n h", {"include_whole_context": False}),
            ("shadowed parameter in a term hole",
             'theorem answer (x : Nat) (hx : x = 0) : True := by\n  let x := "new"\n  exact (sorry : True)',
             "example (n : Nat) (h : n = 0) : True := @answer.sorried n h", None),
            ("shadowed parameter in a tactic hole",
             'theorem answer («a.b» : Nat) (h : «a.b» = 0) : True := by\n  let «a.b» := "new"\n  sorry',
             "example (n : Nat) (h : n = 0) : True := @answer.sorried n h", None),
            ("scoped name", scoped, "example : Other.val = 7 := @answer.h", {}),
            ("scoped placeholder", scoped, "example : Other.val = 7 := @answer.h", {"include_have_body": False}),
            ("scoped hole", scoped.replace("by change val = 7; rfl", "sorry"),
             "example : Other.val = 7 := @answer.sorried", None),
        ]
        with core_gateway() as base:
            for label, declarations, reader, options in cases:
                with self.subTest(label=label):
                    source = macro + "\n\n" + declarations
                    self.assertEqual(self.run_tool(base, "check", source)["lean_messages"]["errors"], [])
                    tool = "sorry2lemma" if options is None else "have2lemma"
                    args = {} if options is None else {"include_have_body": True, **options}
                    result = self.run_tool(base, tool, source, reconstruct_callsite=True, **args)
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    lemma_name = "answer.sorried" if options is None else "answer.h"
                    self.assertEqual(result["lemma_names"], [lemma_name])
                    self.assert_importable(result["content"], reader, "Lifted")
                    failed = self.run_tool(base, "check", result["content"])["failed_declarations"]
                    self.assertEqual(failed, [] if args.get("include_have_body") else [lemma_name, "answer"])

    def test_nested_lift_preserves_the_context_seen_by_rename_i(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        macro = catalog["tools"]["have2lemma"]["args"]["content"].split("\n\n", 1)[0]
        source = (macro + '\n\ntheorem answer (x : Nat) (hx : x = 0) : True := by\n  let x := "new"\n'
                  '  have outer : True := by\n    rename_i old\n    have inner : old = 0 := hx\n'
                  '    exact True.intro\n  exact outer')
        with core_gateway() as base:
            for whole in (True, False):
                with self.subTest(include_whole_context=whole):
                    result = self.run_tool(base, "have2lemma", source, include_have_body=True,
                                           reconstruct_callsite=True, include_whole_context=whole)
                    self.assertEqual(result["tool_messages"]["errors"], [])
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assertEqual(result["lemma_names"], ["answer.outer", "answer.inner"])
                    reader = ("example (n : Nat) (h : n = 0) : True := @answer.outer n h\n"
                              "example (n : Nat) (h : n = 0) : n = 0 := @answer.inner n h")
                    self.assert_importable(result["content"], reader, "Lifted")

    def test_fast_extraction_reports_definition_holes_and_omits_skipped_proof_edges(self):
        source = ("def missing : Nat := sorry\ntheorem step : missing = missing := rfl\n"
                  "theorem downstream : missing = missing := step")
        with core_gateway() as base:
            full = self.run_tool(base, "extract_decls", source)["documents"]
            result = self.run_tool(base, "extract_decls", source, elaborate_proofs=False, dependencies_only=True)
            fast = result["documents"]
            self.assertEqual(full["downstream"]["local_value_dependencies"], ["step"])
            self.assertEqual(fast["downstream"]["local_type_dependencies"], ["missing"])
            self.assertEqual(fast["downstream"]["local_value_dependencies"], [])
            self.assertEqual(fast["downstream"]["external_value_dependencies"], [])
            self.assertTrue(fast["missing"]["is_sorry"])
            self.assertEqual(fast["missing"]["external_value_dependencies"], full["missing"]["external_value_dependencies"])
            self.assertTrue(any("elaborate_proofs=false" in msg for msg in result["tool_messages"]["warnings"]))

    def test_extracted_sources_compile_for_a_separate_consumer(self):
        unused = "theorem unrelated : 2 + 2 = 4 := rfl\nattribute [simp] unrelated"
        keep = "theorem keep : True := trivial"
        cases = [
            ("later attribute", keep + "\n" + unused, "keep", "example : True := keep"),
            ("earlier attribute", unused + "\n" + keep, "keep", "example : True := keep"),
            ("simp proof", "opaque witness : Nat\naxiom law : witness = 7\nattribute [simp] law\n"
             "theorem keep : witness + 1 = 8 := by simp", "keep", "example : witness + 1 = 8 := keep"),
            ("dotted scope", "namespace A.«B.C»\nsection Vars\nvariable (n : Nat)\nlocal notation \"N\" => Nat\n"
             "def twice (x : N) := x + x\ntheorem keep : twice n = n + n := rfl\nend Vars\n"
             "end «B.C»\n" + unused + "\nend A", "A.«B.C».keep",
             "example (n : Nat) : A.«B.C».twice n = n + n := A.«B.C».keep n"),
            ("erased source reference", "def divisor : Nat := 7\ntheorem keep : True := by\n"
             "  have h : divisor = 7 := rfl\n  clear h\n  trivial", "keep", "example : True := keep"),
            ("whole mutual block", "def base := 7\nmutual\n theorem keep : True := trivial\n"
             " theorem other : base = 7 := rfl\nend", "keep", "example : base = 7 ∧ True := ⟨other, keep⟩"),
            ("exported alias", "namespace Source\ntheorem inner : True := trivial\nend Source\n"
             "export Source (inner)\ntheorem keep : True := inner", "keep", "example : True := keep"),
            ("implicit namespace", "def Values.first := 0\nopen Values\n" + keep, "keep", "example : True := keep"),
        ]
        with core_gateway() as base:
            for label, source, name, reader in cases:
                for tool in ("extract_decls", "extract_theorems"):
                    with self.subTest(label=label, tool=tool):
                        result = self.run_tool(base, tool, source)
                        self.assertEqual(result["lean_messages"]["errors"], [], source)
                        body = result["documents"][name]["content"]
                        self.assertTrue(body)
                        self.assert_importable(body, reader, "Extracted")
                        if label in ("later attribute", "dotted scope"):
                            self.assertNotIn("unrelated", body)
            for tool, options in [("extract_theorems", {"names": ["keep"]}), ("extract_decls", {"indices": [0]}),
                                  ("extract_decls", {"elaborate": False}), ("extract_decls", {"elaborate_proofs": False}),
                                  ("extract_decls", {"dependencies_only": True})]:
                with self.subTest(tool=tool, options=options):
                    result = self.run_tool(base, tool, keep, **options)
                    self.assertEqual(result["documents"]["keep"]["content"], "")

    def test_extraction_dependencies_respect_local_shadowing(self):
        source = (
            "def count : Nat := 17\n"
            "theorem wrap (count : Nat) (id : Nat) : count = count ∧ id = id := ⟨rfl, rfl⟩\n"
            "theorem mixed (count : Nat) : count + _root_.count = count + 17 := rfl\n"
            "theorem erased : True := by\n"
            "  guard_expr count = count\n"
            "  trivial\n"
            "def Left.member : Nat := 7\n"
            "def Right.member : Bool := true\n"
            "open Left Right in\n"
            "theorem overloaded : (∃ n : Nat, n = n) ∧ (∃ b : Bool, b = b) := by\n"
            "  constructor\n"
            "  all_goals exact ⟨member, rfl⟩\n"
        )
        with core_gateway() as base:
            for tool, options in (("extract_decls", {}), ("extract_decls", {"dependencies_only": True}),
                                  ("extract_theorems", {})):
                with self.subTest(tool=tool, options=options):
                    result = self.run_tool(base, tool, source, **options)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    docs = result["documents"]
                    self.assertEqual(docs["wrap"]["local_syntactic_dependencies"], [])
                    self.assertNotIn("id", docs["wrap"]["external_syntactic_dependencies"])
                    self.assertIn("Nat", docs["wrap"]["external_syntactic_dependencies"])
                    self.assertEqual(docs["mixed"]["local_syntactic_dependencies"], ["count"])
                    self.assertEqual(docs["erased"]["local_syntactic_dependencies"], ["count"])
                    self.assertEqual(docs["erased"]["local_value_dependencies"], [])
                    self.assertCountEqual(docs["overloaded"]["local_syntactic_dependencies"],
                                          ["Left.member", "Right.member"])
                    if not options:
                        self.assertNotIn("def count", docs["wrap"]["content"])
                        self.assert_importable(docs["wrap"]["content"],
                                               "example : 2 = 2 ∧ 3 = 3 := wrap 2 3", "Shadowed")
                        self.assert_importable(docs["erased"]["content"],
                                               "example : True := erased", "UsesGlobal")

    def test_extraction_keeps_instances_used_only_to_elaborate_tactics(self):
        source = (
            "import Init\ninductive Flavor where | vanilla\n"
            "def usualFlavor := Flavor.vanilla\n"
            "instance localFlavor : Inhabited Flavor := ⟨usualFlavor⟩\n"
            "instance ignored : Inhabited Unit := ⟨()⟩\n"
            "theorem keep : True := by\n"
            "  guard_expr (default : Flavor) = Flavor.vanilla\n"
            "  trivial\n"
        )
        with core_gateway() as base:
            for tool in ("extract_decls", "extract_theorems"):
                with self.subTest(tool=tool):
                    result = self.run_tool(base, tool, source)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    document = result["documents"]["keep"]
                    self.assertEqual(document["local_type_dependencies"], [])
                    self.assertEqual(document["local_value_dependencies"], [])
                    self.assertNotIn("instance ignored", document["content"])
                    self.assert_importable(document["content"], "example : True := keep", "InferredExtraction")

    def test_extraction_preserves_namespaces_referenced_only_by_local_opens(self):
        library = ("def Library.seed := 7\ndef Library.Nested.entry := 8\n"
                   "def Library.Library.unrelated := 9\ndef unused := 10\n")
        with core_gateway() as base:
            for opening in ("open Library in", "open Library in open Nested in", "open Library in open scoped Nested in"):
                source = library + opening + "\ntheorem keep : True := trivial\n"
                for tool in ("extract_decls", "extract_theorems"):
                    with self.subTest(opening=opening, tool=tool):
                        result = self.run_tool(base, tool, source)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        document = result["documents"]["keep"]
                        self.assertNotIn("Library.seed", document["local_type_dependencies"])
                        self.assertNotIn("Library.seed", document["local_value_dependencies"])
                        body = document["content"]
                        self.assertIn(opening, body)
                        self.assertNotIn("Library.Library.unrelated", body)
                        self.assertNotIn("def unused", body)
                        consumer = "example : True := keep\nexample : Library.seed = 7 := rfl\n"
                        if "Nested" in opening:
                            consumer += "example : Library.Nested.entry = 8 := rfl\n"
                        else:
                            self.assertNotIn("Library.Nested.entry", body)
                        self.assert_importable(body, consumer, "OpenExtraction")

    def test_extraction_replays_proof_local_namespace_opens(self):
        library = ("import Init\ndef Library.seed := 7\ndef Library.Nested.entry := 8\n"
                   "def Library.Library.unrelated := 9\ndef unused := 10\n")
        cases = [
            ("term", "theorem keep : True := open Library in open Nested in by trivial\n", "keep", True),
            ("tactic", "theorem keep : True := by\n  open Library Nested in trivial\n", "keep", True),
            ("command and proof", "open Library in theorem keep : True := open scoped Nested in by trivial\n",
             "keep", True),
            ("qualified declaration", "theorem Library.keep : True := open Nested in by trivial\n",
             "Library.keep", False),
        ]
        with core_gateway() as base:
            for label, proof, name, needs_seed in cases:
                for tool in ("extract_decls", "extract_theorems"):
                    with self.subTest(label=label, tool=tool):
                        result = self.run_tool(base, tool, library + proof)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        document = result["documents"][name]
                        self.assertEqual(document["local_type_dependencies"], [])
                        self.assertEqual(document["local_value_dependencies"], [])
                        body = document["content"]
                        self.assertIn(proof.strip(), body)
                        self.assertEqual("def Library.seed" in body, needs_seed, body)
                        self.assertIn("def Library.Nested.entry", body)
                        self.assertNotIn("Library.Library.unrelated", body)
                        self.assertNotIn("def unused", body)
                        self.assert_importable(body, f"example : True := {name}\n"
                                               "example : Library.Nested.entry = 8 := rfl\n", "ProofLocalOpen")

    def test_extraction_preserves_declarations_named_by_term_local_opens(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "extract a proof with declarations named by term-local opens")
        with core_gateway() as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, case["args"]["content"], ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        document = result["documents"][case["document"]]
                        self.assertEqual(document["local_type_dependencies"], [])
                        self.assertEqual(document["local_value_dependencies"], [])
                        body = document["content"]
                        self.assertIn("def extractionScopeSeed := 7", body)
                        self.assertNotIn("def unrelated", body)
                        self.assert_importable(body, case["consumer"], "TermOpenExtraction")

    def test_extraction_replays_scope_commands_produced_by_macros(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "extract a declaration in a namespace opened by a macro")
        source = case["args"]["content"]
        readers = {
            case["document"]: case["consumer"],
            "outside": "example : True := _root_.outside",
            "withOpen": "example : Nat.succ 0 = 1 := _root_.withOpen",
        }
        with core_gateway() as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ending in ("\n", "\r\n"):
                    result = self.run_tool(base, tool, source.replace("\n", ending))
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    for name, reader in readers.items():
                        with self.subTest(tool=tool, ending=repr(ending), name=name):
                            text = result["documents"][name]["content"]
                            self.assertNotIn("def spare", text)
                            self.assertNotIn("\nemit unused\n", text)
                            self.assert_importable(text, reader + "\n", "MacroScopeExtraction")

    def test_merge_keeps_alternate_proofs_with_comment_delimiters_importable(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "keep comment delimiters in an alternate proof")
        args = case["args"]
        with core_gateway() as base:
            for ignore_imports in (True, False):
                for reparse in (True, False):
                    with self.subTest(ignore_imports=ignore_imports, reparse=reparse):
                        ending = "\n" if reparse else "\r\n"
                        documents = [doc.replace("\n", ending) for doc in args["documents"]]
                        options = dict(args, documents=documents, ignore_imports=ignore_imports, reparse=reparse)
                        merged = self.run_tool(base, case["tool"], "", **options)
                        self.assertEqual(merged["lean_messages"]["errors"], [], merged)
                        self.assertEqual(merged["tool_messages"]["errors"], [], merged)
                        content = merged["content"]
                        self.assertIn(case["contains"], content)
                        self.assertIn("-- alternative\n-- theorem commentAnswer : True := by\n", content)
                        self.assert_importable(content, case["consumer"] + "\n", "MergedAlternateProof")

    def test_extraction_replays_a_compound_namespace_switch(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "extract a theorem after a compound namespace switch")
        with core_gateway() as base:
            for tool in ("extract_decls", "extract_theorems"):
                with self.subTest(tool=tool):
                    result = self.run_tool(base, tool, case["args"]["content"])
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    content = result["documents"][case["document"]]["content"]
                    self.assertIn("\nswitchNS Outer => Next\n", content)
                    self.assertIn("\nactivateNumbers\n", content)
                    self.assertNotIn("\nemitBoth unusedOne unusedTwo\n", content)
                    self.assert_importable(content, case["consumer"] + "\n", "CompoundScopeExtraction")

    def test_extraction_replays_section_variables_notation_and_scope_names(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        names = (
            "extract a theorem with a variable introduced by a compound macro",
            "extract a theorem using notation activated by a compound macro",
            "extract a theorem in a namespace named with a quoted keyword",
        )
        with core_gateway() as base:
            for name in names:
                case = next(row for row in cases if row["name"] == name)
                for tool in ("extract_decls", "extract_theorems"):
                    with self.subTest(tool=tool, case=name):
                        result = self.run_tool(base, tool, case["args"]["content"])
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        content = result["documents"][case["document"]]["content"]
                        self.assert_importable(content, case["consumer"] + "\n", "ExtractionScope")

    def test_extraction_replays_attributes_registered_by_custom_commands(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases
                 if row["name"] == "extract a theorem using a simp rule registered by a custom command")
        source = case["args"]["content"]
        name = case["document"]
        removal = (
            'elab "disableRule" : command => do\n'
            '  Lean.Elab.Command.elabCommand (← `(command| attribute [-simp] key_true))\n'
            'disableRule\n'
            'theorem afterRemoval : True := by\n'
            '  fail_if_success have : key = true := by simp\n'
            '  trivial\n'
        )
        with core_gateway(imports="import Lean") as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, source + removal, ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        documents = result["documents"]
                        picked = documents[name]["content"]
                        after = documents["afterRemoval"]["content"]
                        self.assert_importable(picked + "\n", case["consumer"], "WithRule")
                        self.assert_importable(after + "\n", "example : True := afterRemoval\n", "WithoutRule")
                        self.assertEqual(picked, case["expected"]["documents"][name]["content"])
                        self.assertIn("\ndisableRule\n", after)
                        self.assertNotIn("def spare", after)

    def test_extraction_replays_direct_simp_registrations(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases
                 if row["name"] == "extract a theorem using a simp rule installed directly by a command elaborator")
        name = case["document"]
        removal = (
            'elab "disableRule" : command => liftCoreM <| Attribute.erase `key_true `simp\n'
            'disableRule\n'
            'theorem afterRemoval : True := by\n'
            '  fail_if_success have : key = true := by simp\n'
            '  trivial\n'
        )
        with core_gateway(imports="import Lean") as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        source = case["args"]["content"] + removal
                        result = self.run_tool(base, tool, source, ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        documents = result["documents"]
                        picked = documents[name]["content"]
                        after = documents["afterRemoval"]["content"]
                        self.assert_importable(picked + "\n", case["consumer"], "DirectSimp")
                        self.assert_importable(after + "\n", "example : True := afterRemoval\n", "AfterDirectErase")
                        self.assertEqual(picked, case["expected"]["documents"][name]["content"])
                        self.assertIn("\ndisableRule\n", after)

    def test_extraction_replays_local_simp_overrides(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "extract a theorem with a local override of an existing simp rule")
        name = case["document"]
        with core_gateway(imports="import Lean") as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, case["args"]["content"], ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        content = result["documents"][name]["content"]
                        self.assertEqual(content, case["expected"]["documents"][name]["content"])
                        self.assert_importable(content + "\n", case["consumer"], "LocalSimpOverride")

    def test_extraction_replays_registrations_in_imported_simp_sets(self):
        source = (
            'import ReaderSimpRules\n'
            'open Lean Elab Command Meta\n'
            'def key : Bool := true\n'
            'theorem key_true : key = true := rfl\n'
            'elab "enableRule" : command =>\n'
            '  liftTermElabM do\n'
            '    let some rules ← getSimpExtension? `reader_simp_rules | throwError "missing simp set"\n'
            '    addSimpTheorem rules `key_true true false .global 1000\n'
            'enableRule\n'
            'theorem picked : key = true := by\n'
            '  fail_if_success simp\n'
            '  simp only [reader_simp_rules]\n'
        )
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "ReaderSimpRules.lean"
            fixture.write_text("import Lean\nregister_simp_attr reader_simp_rules\n", encoding="utf-8")
            env = dict(os.environ, LEAN_PATH=folder)
            env.setdefault("ELAN_TOOLCHAIN", (ROOT / "lean/lean-toolchain").read_text().strip())
            compiled = subprocess.run(["lean", "-o", "ReaderSimpRules.olean", fixture.name], cwd=folder,
                                      env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            with core_gateway(imports="import ReaderSimpRules", lean_path=folder) as base:
                for tool in ("extract_decls", "extract_theorems"):
                    for ignore_imports in (True, False):
                        with self.subTest(tool=tool, ignore_imports=ignore_imports):
                            result = self.run_tool(base, tool, source, ignore_imports=ignore_imports)
                            self.assertEqual(result["lean_messages"]["errors"], [], result)
                            content = result["documents"]["picked"]["content"]
                            self.assertIn("\nenableRule\n", content)
                            self.assert_importable(content + "\n", "example : key = true := picked\n",
                                                   "NamedSimpRule", dependency_path=folder)

    def test_extraction_replays_aliases_added_directly_by_custom_commands(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "extract an alias added directly by a custom command")
        source = case["args"]["content"]
        name = case["document"]
        consumer = case["consumer"]
        with core_gateway(imports="import Lean") as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, source, ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        content = result["documents"][name]["content"]
                        self.assert_importable(content + "\n", consumer, "InstalledAlias")
                        self.assertEqual(content, case["expected"]["documents"][name]["content"])

    def test_extraction_replays_aliases_exported_by_custom_commands(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "extract an alias exported by a custom command")
        source = case["args"]["content"]
        name = case["document"]
        consumer = case["consumer"]
        with core_gateway(imports="import Lean") as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, source, ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        content = result["documents"][name]["content"]
                        self.assert_importable(content + "\n", consumer, "ExportedAlias")
                        self.assertEqual(content, case["expected"]["documents"][name]["content"])

    def test_extraction_replays_scoped_notation_activated_by_a_command_elaborator(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases
                 if row["name"] == "extract a theorem using scoped notation activated by a command elaborator")
        source = case["args"]["content"]
        name = case["document"]
        consumer = case["consumer"]
        with core_gateway(imports="import Lean") as base:
            for tool in ("extract_decls", "extract_theorems"):
                for ignore_imports in (True, False):
                    with self.subTest(tool=tool, ignore_imports=ignore_imports):
                        result = self.run_tool(base, tool, source, ignore_imports=ignore_imports)
                        self.assertEqual(result["lean_messages"]["errors"], [], result)
                        content = result["documents"][name]["content"]
                        self.assert_importable(content + "\n", consumer, "ScopedNotationReplay")
                        self.assertEqual(content, case["expected"]["documents"][name]["content"])

    def test_scoped_merge_compiles_for_a_separate_consumer(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        quoted = next(row for row in cases if row["name"] == "merge declarations in a namespace named with a quoted keyword")
        cases = [
            ("namespaces", ["namespace A\ndef val : Nat := 1\nend A",
                            "namespace A\ndef val : Nat := 2\ntheorem result : val = 2 := rfl\nend A"],
             "example : A.val = 1 := rfl\nexample : A.val_1 = 2 := A.result"),
            (quoted["name"], quoted["args"]["documents"], quoted["consumer"]),
            ("fresh global shares a local binder",
             ["namespace Demo\ndef point : Nat × Nat := (1, 2)\nend Demo",
              "namespace Demo\ndef point : Nat × Nat := (7, 8)\n"
              "def read (point_1 : Nat × Nat) := point.fst\nend Demo"],
             "example : Demo.point.fst = 1 := rfl\nexample : Demo.read (3, 4) = 7 := rfl"),
            ("sections", ["section\nvariable (n : Nat)\ndef observed := n + 1\nend"],
             "example : observed 2 = 3 := rfl"),
            ("mutual", ["mutual\n theorem leftGoal : True := trivial\n theorem rightGoal : 1 = 1 := rfl\nend"],
             "example : True := leftGoal\nexample : 1 = 1 := rightGoal"),
            ("command order", ["def specific := 3\n#check specific\nexample : specific = 3 := rfl"],
             "example : specific = 3 := rfl"),
            ("local open", ["namespace Outer\nnamespace Inner\ndef val := 2\nend Inner\n"
                            "section\nopen Inner\ndef saved := val\nend\nend Outer",
                            "namespace Inner\ndef val := false\nend Inner\nopen Inner\ndef other := val"],
             "example : Outer.saved = 2 := rfl\nexample : other = false := rfl"),
            ("later proof", ["namespace A\ntheorem ready : True := sorry\nend A\n"
                             "theorem useReady : True ∧ True := ⟨A.ready, A.ready⟩",
                             "namespace A\nprivate def witness : True := trivial\ntheorem ready : True := witness\nend A"],
             "example : True ∧ True := useReady"),
            ("interleaved proofs", ["namespace A\ndef supporting := 7\ntheorem task : supporting = 7 := sorry\n"
                                    "theorem result : supporting = 7 ∧ True := ⟨task, trivial⟩\nend A",
                                    "namespace A\ndef supporting := 7\ntheorem task : supporting = 7 := rfl\nend A"],
             "example : A.supporting = 7 ∧ True := A.result"),
            ("query before chosen proof", ["namespace A\ntheorem a : ¬False := sorry\n#check a\n"
                                           "theorem b : False → False := id\nend A"],
             "example : ¬False := A.a"),
            ("different proof scope", ["namespace First\ntheorem old : True := sorry\nend First",
                                       "namespace Second\nnamespace First\ndef old : Nat := 7\nend First\n"
                                       "private def proof : True := trivial\ntheorem best : True := proof\n"
                                       "theorem pair : True ∧ True := ⟨best, best⟩\nend Second"],
             "example : True := First.old\nexample : True ∧ True := Second.pair\nexample : Second.First.old = 7 := rfl"),
            ("conflicting recursive definition", ["def count := 9", "def count (count_1 : Nat) : Nat → Nat\n"
                                                "  | 0 => count_1\n  | n+1 => count count_1 n + 1\n"
                                                "def fromOther := count 2 3"],
             "example : count = 9 := rfl\nexample : count_1 2 3 = 5 := rfl\nexample : fromOther = 5 := rfl"),
            ("dotted scope", ["namespace Outer.«A.B»\nsection Vars\nvariable (n : Nat)\ndef inc := n + 1\n"
                              "end Vars\nend «A.B»\ndef next := «A.B».inc 2\nend Outer"],
             "example : Outer.«A.B».inc 5 = 6 := rfl\nexample : Outer.next = 3 := rfl"),
            ("complete mutual alternative", ["theorem item : True := sorry", "mutual\n theorem item : True := trivial\n"
                                             " theorem other : Nat.zero = 0 := rfl\nend"],
             "example : True := item\nexample : Nat.zero = 0 := other"),
            ("repeated mutual", ["mutual\n theorem firstGoal : True := trivial\n theorem nextGoal : True := trivial\nend"] * 2,
             "example : True ∧ True := ⟨firstGoal, nextGoal⟩"),
            ("local notation", ["namespace X\nsection\nlocal notation \"N\" => Nat\ndef value : N := 9\nend\nend X",
                                "section\nlocal notation \"N\" => Bool\ndef other : N := true\nend"],
             "example : X.value = 9 := rfl\nexample : other = true := rfl"),
            ("attribute depends on later winner", ["namespace Q\ntheorem a : ¬False := sorry\nattribute [simp] a\n"
                                                  "theorem b : False → False := id\n#print a\nend Q"],
             "example : ¬False := Q.a"),
        ]
        guide = json.loads((ROOT / "gateway/tools.json").read_text())["merge"]["sections"]["Demo"]
        first, second, reader = re.findall(r"```lean\n(.*?)\n```", guide, flags=re.DOTALL)
        self.assertTrue(reader.startswith("import Merged\n"))
        cases.append(("published guide", [first, second], reader.removeprefix("import Merged\n")))
        with core_gateway() as base:
            for label, documents, consumer in cases:
                with self.subTest(label=label):
                    merged = self.run_tool(base, "merge", "", documents=documents)
                    self.assertEqual(merged["lean_messages"]["errors"], [], merged["content"])
                    self.assertEqual(merged["tool_messages"]["errors"], [])
                    checked = self.run_tool(base, "check", merged["content"] + "\n" + consumer)
                    self.assertEqual(checked["lean_messages"]["errors"], [], merged["content"])
                    self.assertEqual(checked["failed_declarations"], [], checked)
                    self.assert_importable(merged["content"], consumer, "Merged")
                    if label == "command order":
                        self.assertIn("example : specific = 3 := rfl", merged["content"])
                        self.assertTrue(any("specific" in msg for msg in merged["lean_messages"]["infos"]))
                    if label in ("later proof", "interleaved proofs", "complete mutual alternative"):
                        self.assertNotIn("sorry", merged["content"])
                    if label == "repeated mutual":
                        self.assertEqual(merged["content"].count("mutual"), 1)

    def test_merged_definitions_preserve_both_documents_meanings(self):
        # The second file changes a constant used in a definition and in a later theorem's type.
        first = "def val : Nat := 1\ndef twice := val + val\ntheorem doubles : twice = 2 := rfl"
        next_file = ("def val : Nat := 2\ndef twice := val + val\ntheorem doubles : twice = 4 := rfl\n"
                     "def val_1 : Nat := 7")
        consumer = ("\nexample : val = 1 ∧ val_1 = 7 ∧ val_2 = 2 := ⟨rfl, rfl, rfl⟩\n"
                    "example : twice = 2 := doubles\nexample : twice_1 = 4 := doubles_1\n")
        with core_gateway() as base:
            for reparse in (True, False):
                with self.subTest(reparse=reparse):
                    merged = self.run_tool(base, "merge", "", documents=[first, next_file], reparse=reparse)
                    self.assertEqual(merged["lean_messages"]["errors"], [])
                    self.assertEqual(merged["tool_messages"]["errors"], [])
                    checked = self.run_tool(base, "check", merged["content"] + consumer)
                    self.assertIs(checked["okay"], True, checked)
                    self.assertEqual(checked["lean_messages"]["errors"], [])

    def test_merge_preserves_macro_quotations_after_conflict_renames(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "merge conflicting declarations without changing macro captures")
        first, second = case["args"]["documents"]
        first_proof, *second_proofs = case["consumer"].splitlines()
        self.assert_importable(first, first_proof, "OriginalFirstCapture")
        self.assert_importable(second, "\n".join(second_proofs), "OriginalSecondCapture")
        with core_gateway() as base:
            result = self.run_tool(base, case["tool"], "", **case["args"])
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assert_importable(result["content"], case["consumer"], "MergedMacroCaptures")
        self.assertIn(case["contains"], result["content"])

    def test_merged_simp_registration_survives_import(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        examples = {
            "merge duplicate proofs while preserving a simp registration": "swap_for_merge",
            "merge convertible proofs while preserving the original simp rewrite": "merge_rule",
        }
        cases = {row["name"]: row for row in catalog["additional_cases"]}
        with core_gateway() as base:
            for name, theorem in examples.items():
                with self.subTest(name=name):
                    case = cases[name]
                    for source in case["args"]["documents"]:
                        self.assert_importable(source, "", "OriginalSimp")
                    merged = self.run_tool(base, case["tool"], "", **case["args"])
                    self.assertEqual(merged["lean_messages"]["errors"], [], merged)
                    self.assert_importable(merged["content"], case["consumer"], "MergedSimp")
                    self.assertEqual(merged["content"].count(f"theorem {theorem} "), 1)

    def test_merged_simp_rule_can_still_be_used_explicitly_and_removed(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "merge convertible proofs while preserving the original simp rewrite")
        first, second = case["args"]["documents"]
        explicit = case["consumer"].replace("lhs; simp", "lhs; simp only [merge_rule]")
        without_rule = case["consumer"].replace("guard_target =ₛ mergeRight", "guard_target =ₛ mergeNode")
        second += explicit + "\nattribute [-simp] merge_rule\n" + without_rule + "\n"
        self.assert_importable(second, case["consumer"], "OriginalRemovedSimp")
        with core_gateway() as base:
            result = self.run_tool(base, "merge", "", documents=[first, second])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assert_importable(result["content"], case["consumer"], "MergedRemovedSimp")

    def test_merge_keeps_the_pattern_of_an_explicit_simp_alias(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "merge an explicit simp alias without changing its rewrite")
        first, second = case["args"]["documents"]
        reader = case["consumer"]
        self.assert_importable(first, "", "OriginalLeftRule")
        standalone_attribute = (second.replace("theorem rightWitness", "attribute [local simp] rightRule\n"
                                                "theorem rightWitness")
                                .replace("simp only [rightRule]", "simp"))
        with core_gateway() as base:
            for label, document in (("tactic argument", second), ("standalone attribute", standalone_attribute)):
                with self.subTest(reference=label):
                    self.assert_importable(document, reader, "OriginalRightRule")
                    result = self.run_tool(base, case["tool"], "", documents=[first, document])
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assert_importable(result["content"], reader, "MergedExplicitRule")

    def test_merge_preserves_references_under_cross_document_shadowing(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in catalog["additional_cases"]
                 if row["name"] == "merge documents without shadowing open names")
        first, second = case["args"]["documents"]
        first_proof, *second_proofs = case["consumer"].splitlines()
        self.assert_importable(first, first_proof, "OriginalRootName")
        self.assert_importable(second, "\n".join(second_proofs), "OriginalOpenName")
        with core_gateway() as base:
            result = self.run_tool(base, case["tool"], "", **case["args"])
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
        self.assert_importable(result["content"], case["consumer"], "MergedOpenNames")

    def test_merge_protects_projections_from_new_qualified_declarations(self):
        first = "import Init\nnamespace Values.seed\ndef fst : Nat := 100\nend Values.seed\n"
        second = ("import Init\nnamespace Values\ndef seed : Nat × Nat := (7, 8)\nend Values\n"
                  "open Values in\ndef projected : Nat := seed.fst\n"
                  "open Values in\nmacro \"capturedField\" : term => `(seed.fst)\n")
        consumer = "example : projected = 7 := rfl\nexample : capturedField = 7 := rfl"
        self.assert_importable(second, consumer, "OriginalProjections")
        with core_gateway() as base:
            for documents in ([first, second], [second, first]):
                with self.subTest(documents=documents):
                    result = self.run_tool(base, "merge", "", documents=documents)
                    self.assertEqual(result["tool_messages"]["errors"], [], result)
                    self.assertEqual(result["lean_messages"]["errors"], [], result["content"])
                    self.assert_importable(result["content"], consumer, "MergedProjections")

    def test_merge_compares_universe_parameters_by_position(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case, = (row for row in contract["additional_cases"]
                 if row["name"] == "merge declarations across renamed Lean universes")
        with core_gateway() as base:
            for use_def_eq in (True, False):
                with self.subTest(use_def_eq=use_def_eq):
                    merged = self.run_tool(base, "merge", "", **case["args"], use_def_eq=use_def_eq)
                    source = merged["content"]
                    self.assertIn(case["contains"], source)
                    self.assertEqual(merged["lean_messages"]["errors"], [], source)
                    self.assertEqual(merged["tool_messages"]["errors"], [], source)
                    self.assertEqual(merged["tool_messages"]["infos"], case["expected"]["tool_messages"]["infos"])
                    self.assertEqual(source.count("def copy."), 1, source)
                    self.assertNotIn("def copy_1", source)
                    self.assertNotIn("sorry", source)
                    self.assert_importable(source, case["consumer"], "MergedUniverses")

    def test_merge_preserves_distinct_universe_signatures(self):
        shared = "def holdsFor.{z} (_ : Type z) : Prop := True\n"
        first = (shared + "def selectType.{u,v} (α : Type u) (_ : Type v) : Type u := α\n"
                 "theorem unitProof : True := trivial\n")
        second = (shared + "def selectType.{v,u} (α : Type u) (_ : Type v) : Type u := α\n"
                  "theorem paramProof.{w} : holdsFor (ULift.{w} Unit) := trivial\n"
                  "def fromSecond : Type := selectType.{1,0} Nat Type\n"
                  "theorem usesParam : True ∧ True := ⟨paramProof.{1}, trivial⟩\n")
        consumer = ("example : selectType.{0,1} Nat Type = Nat := rfl\n"
                    "example : selectType_1.{1,0} Nat Type = Nat := rfl\n"
                    "example : fromSecond = Nat := rfl\nexample : True := unitProof\n"
                    "example : True := paramProof.{1}\n"
                    "example : True ∧ True := usesParam\n")
        with core_gateway() as base:
            merged = self.run_tool(base, "merge", "", documents=[first, second])
            self.assertEqual(merged["lean_messages"]["errors"], [], merged["content"])
            self.assertEqual(merged["tool_messages"]["errors"], [])
            self.assertIn("renaming `selectType` -> `selectType_1` (document 2)", merged["tool_messages"]["infos"])
            self.assert_importable(merged["content"], consumer, "DistinctUniverses")

    def test_trimming_shared_tactics_keeps_live_goals_and_counts_each_edit_once(self):
        mixed = (
            "import Init\ntheorem mixed : True ∧ 1 = 1 := by\n"
            "  constructor\n  all_goals\n    try exact True.intro\n    rfl\n"
        )
        local_proof = (
            "  have h : True ∧ True := by\n"
            "    constructor\n    all_goals\n      trivial -- retain α\n      exact True.intro\n"
            "  clear h\n"
        )
        count = 64
        source = "import Init\ntheorem finished : True := by\n" + local_proof * count + "  trivial\n"
        expected = source.replace("      exact True.intro\n", "")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    options = {"repairs": ["remove_extraneous_tactics"], "ignore_imports": ignore_imports}
                    protected = self.run_tool(base, "repair_proofs", mixed, **options)
                    self.assertIs(protected["okay"], False, protected)
                    self.assertEqual(protected["content"], mixed)
                    self.assertEqual(protected["repair_stats"]["remove_extraneous_tactics"], 0)
                    errors = protected["lean_messages"]["errors"]
                    self.assertEqual(len(errors), 1, errors)
                    self.assertIn("no goals", errors[0].lower())

                    trimmed = self.run_tool(base, "repair_proofs", source, **options)
                    self.assertIs(trimmed["okay"], True, trimmed)
                    self.assertEqual(trimmed["content"], expected)
                    self.assertEqual(trimmed["repair_stats"]["remove_extraneous_tactics"], count)
                    verified = self.run_tool(base, "verify_proof", trimmed["content"],
                                             formal_statement="import Init\ntheorem finished : True := sorry\n",
                                             ignore_imports=ignore_imports)
                    self.assertIs(verified["okay"], True, verified)
                    self.assertEqual(verified["failed_declarations"], [])

    def test_repair_inserts_placeholder_only_in_the_selected_generated_sibling(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "repair a generated proof whose name extends a complete sibling")
        args = case["args"]
        source = args["content"]
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, "repair_proofs", source, names=args["names"],
                                           repairs=["insert_sorries"], ignore_imports=ignore_imports)
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["repair_stats"]["insert_sorries"], 1)
                    self.assertEqual(result["content"], source.replace("(by skip)", "(by skip; sorry)"))
                    checked = self.run_tool(base, "check", result["content"], ignore_imports=ignore_imports)
                    self.assertEqual(checked["lean_messages"]["errors"], [])
                    self.assertEqual(checked["failed_declarations"], ["finished.pending"])

    def test_repair_keeps_comments_with_their_original_tactics(self):
        source = ("import Init\n"
                  "theorem extra : True := by\n"
                  "  trivial -- witness α\n"
                  "  rfl -- remove the unreachable β\n"
                  "/-- The next theorem has its own comment. -/\n"
                  "theorem pair : True ∧ True := by\n"
                  "  constructor -- split the conjunction\n"
                  "  -- source notes for the reader\n")
        expected = source.replace("  rfl -- remove the unreachable β\n", "").replace(
            "  constructor -- split the conjunction\n",
            "  constructor -- split the conjunction\n  all_goals trivial\n")
        with core_gateway() as base:
            for newline in ("\n", "\r\n"):
                with self.subTest(newline=repr(newline)):
                    result = self.run_tool(base, "repair_proofs", source.replace("\n", newline),
                                           repairs=["remove_extraneous_tactics", "apply_terminal_tactics"],
                                           terminal_tactics=["trivial"])
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["content"], expected.replace("\n", newline))
                    self.assertEqual(result["repair_stats"]["remove_extraneous_tactics"], 1)
                    self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)

    def test_multiline_terminal_tactics_preserve_source_line_endings(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case, = (row for row in cases if row["name"] == "repair multiple holes with a multiline CRLF tactic")
        source = case["args"]["content"]
        tactic, = case["args"]["terminal_tactics"]
        tactic = tactic.replace("\r\n", "\n")
        expected = case["contains"]
        with core_gateway() as base:
            for ignore_imports in (True, False):
                for ending in ("\n", "\r\n"):
                    for tactic_ending in ("\n", "\r\n"):
                        with self.subTest(ignore_imports=ignore_imports, ending=repr(ending),
                                          tactic_ending=repr(tactic_ending)):
                            result = self.run_tool(
                                base, "repair_proofs", source.replace("\n", ending),
                                repairs=["apply_terminal_tactics"],
                                terminal_tactics=[tactic.replace("\n", tactic_ending)],
                                ignore_imports=ignore_imports,
                            )
                            self.assertIs(result["okay"], True, result)
                            self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 3)
                            self.assertEqual(result["content"], expected.replace("\n", ending))
                            verified = self.run_tool(base, "verify_proof", result["content"],
                                                     formal_statement=source, ignore_imports=ignore_imports)
                            self.assertIs(verified["okay"], True, verified)
                            self.assertEqual(verified["failed_declarations"], [])

    def test_terminal_repair_preserves_inline_tactic_comments(self):
        prefix = "import Init\ntheorem repaired : True := by "
        suffix = "/-- Keep the next declaration's comment. -/\ntheorem following : True := repaired\n"
        cases = (
            ("", " -- explain α", "\n"),
            ("{ ", " /- β /- nested -/ -/ -- explain γ", "\n}\n"),
            ("{ ", " /- first line\nsecond line -/", " }\n"),
        )
        options = {"repairs": ["apply_terminal_tactics"], "terminal_tactics": ["trivial"]}
        with core_gateway() as base:
            for opening, comment, closing in cases:
                indentation = " " * len(prefix.rsplit("\n", 1)[-1] + opening)
                proof = prefix + opening + "skip" + comment
                source = proof + closing + suffix
                expected = proof + "\n" + indentation + "trivial" + closing + suffix
                for newline in ("\n", "\r\n"):
                    with self.subTest(opening=opening, comment=comment, newline=repr(newline)):
                        result = self.run_tool(base, "repair_proofs", source.replace("\n", newline), **options)
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["content"], expected.replace("\n", newline))
                        self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
                        repeated = self.run_tool(base, "repair_proofs", result["content"], **options)
                        self.assertEqual(repeated["content"], result["content"])
                        self.assertEqual(repeated["repair_stats"]["apply_terminal_tactics"], 0)
                self.assert_importable(expected, "example : True := following\n", "InlineRepairComment")

    def test_repairs_insert_inside_named_and_anonymous_branches(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"] if row["name"] == "close an open named tactic branch")
        source = case["args"]["content"]
        region = "case left =>\n    skip -- keep this proof note\n  case right => rfl"
        next_source = source.replace(region, "next => skip\n  next => rfl")
        examples = [(source, source.replace(region, case["contains"])),
                    (next_source, next_source.replace("next => skip", "next => skip; rfl"))]
        with core_gateway() as base:
            for original, expected in examples:
                for stage in (False, True):
                    with self.subTest(stage=stage, expected=expected):
                        content = original
                        if stage:
                            staged = self.run_tool(base, "repair_proofs", content, repairs=["insert_sorries"])
                            self.assertIs(staged["okay"], True, staged)
                            self.assertEqual(staged["repair_stats"]["insert_sorries"], 1)
                            content = staged["content"]
                        result = self.run_tool(base, "repair_proofs", content, repairs=["apply_terminal_tactics"],
                                               terminal_tactics=["rfl"])
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
                        self.assertEqual(result["content"], expected)
                        verified = self.run_tool(base, "verify_proof", result["content"],
                                                 formal_statement=case["formal_statement"])
                        self.assertIs(verified["okay"], True, verified)
                        self.assertEqual(verified["failed_declarations"], [], verified)
                        self.assert_importable(result["content"], case["consumer"], "RepairedCase")

    def test_repairs_insert_inside_elimination_and_match_arms(self):
        with core_gateway() as base:
            for operator, subject, first, second in [
                ("cases", "b : Bool", "false", "true"),
                ("induction", "n : Nat", "zero", "succ n ih"),
                ("match", "b : Bool", "false", "true"),
            ]:
                name = subject[0]
                statement = f"import Init\ntheorem answer ({subject}) : {name} = {name} := "
                before = statement + f"by\n  {operator} {name} with\n"
                open_arm = f"  | {first} =>\n    skip -- retain α\n"
                sibling = f"  | {second} => rfl\n"
                source = before + open_arm + sibling
                expected = before + open_arm + "    rfl\n" + sibling
                for stage in (False, True):
                    with self.subTest(operator=operator, stage=stage):
                        content = source
                        if stage:
                            staged = self.run_tool(base, "repair_proofs", content, repairs=["insert_sorries"])
                            self.assertIs(staged["okay"], True, staged)
                            self.assertEqual(staged["repair_stats"]["insert_sorries"], 1)
                            content = staged["content"]
                        result = self.run_tool(base, "repair_proofs", content, repairs=["apply_terminal_tactics"],
                                               terminal_tactics=["rfl"])
                        self.assertIs(result["okay"], True, result)
                        self.assertEqual(result["repair_stats"]["apply_terminal_tactics"], 1)
                        self.assertEqual(result["content"], expected)
                        verified = self.run_tool(base, "verify_proof", result["content"],
                                                 formal_statement=statement + "sorry")
                        self.assertIs(verified["okay"], True, verified)

    def test_terminal_repairs_keep_successful_sites_and_user_comments(self):
        prefix = ('import Init\n-- saved /- failed: no terminal tactic applied -/ and /- unsafe: could not replace -/\n'
                  'theorem pair (p : Prop) (h : p) : ')
        with core_gateway() as base:
            for goal, left, right, failed_line in [
                ("p ∧ True", "exact h", "sorry", 6),
                ("True ∧ p", "sorry", "exact h", 5),
            ]:
                with self.subTest(goal=goal):
                    header = prefix + goal + " := by\n  constructor\n"
                    source = header + "  · sorry\n  · sorry\n"
                    partial = self.run_tool(base, "repair_proofs", source, repairs=["apply_terminal_tactics"],
                                            terminal_tactics=["exact h"])
                    self.assertIs(partial["okay"], False)
                    self.assertEqual(partial["content"], header + f"  · {left}\n  · {right}\n")
                    self.assertEqual(partial["repair_stats"]["apply_terminal_tactics"], 1)
                    self.assertEqual(partial["tool_messages"]["errors"],
                                     [f"apply_terminal_tactics: no terminal tactic closed the goal at line {failed_line} in 'pair'"])
                    verdict = self.run_tool(base, "verify_proof", partial["content"], formal_statement=source)
                    self.assertIs(verdict["okay"], False)
                    self.assertEqual(verdict["failed_declarations"], ["pair"])
                    retry = self.run_tool(base, "repair_proofs", partial["content"], repairs=["apply_terminal_tactics"],
                                          terminal_tactics=["trivial"])
                    self.assertEqual(retry["content"], partial["content"].replace("· sorry", "· trivial"))
                    self.assertIs(retry["okay"], True)
                    verdict = self.run_tool(base, "verify_proof", retry["content"], formal_statement=source)
                    self.assertIs(verdict["okay"], True)

    def test_simplifier_completes_a_deep_proof_within_the_request_deadline(self):
        body = "focus " * 36 + "exact True.intro"
        source = "import Init\ntheorem deep : True := by\n  skip\n  " + body + "\n"
        expected = source.replace("  skip\n", "")
        with core_gateway() as base:
            original = self.run_tool(base, "check", source, ignore_imports=False)
            self.assertIs(original["okay"], True, original)
            result = self.run_tool(base, "simplify_theorems", source, ignore_imports=False,
                                   simplifications=["remove_unused_tactics"], timeout_seconds=3)
            self.assertEqual(result.get("content"), expected, result)
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            self.assertEqual(result["simplification_stats"]["remove_unused_tactics"], 1, result)
            following = self.run_tool(base, "check", "theorem followup : True := trivial\n")
            self.assertIs(following["okay"], True, following)
            self.assert_importable(result["content"], "example : True := deep\n", "DeepSimplified")

    def test_simplifier_preserves_proof_dependencies(self):
        cases = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())["additional_cases"]
        case = next(row for row in cases if row["name"] == "simplification preserves proof assumptions")
        source = case["args"]["content"]
        expected = case["expected"]["content"]
        with core_gateway(reuse_worker=True) as base:
            for ignore_imports in (True, False):
                for simplification in ("remove_unused_haves", "remove_unused_tactics"):
                    with self.subTest(ignore_imports=ignore_imports, simplification=simplification):
                        options = dict(case["args"], ignore_imports=ignore_imports,
                                       simplifications=[simplification])
                        options.pop("content")
                        result = self.run_tool(base, "simplify_theorems", source, **options)
                        self.assertEqual(result["content"], expected, result)
                        self.assertEqual(result["simplification_stats"][simplification], 1, result)
                        verified = self.run_tool(base, "verify_proof", result["content"],
                                                 formal_statement=case["formal_statement"],
                                                 ignore_imports=ignore_imports)
                        self.assertIs(verified["okay"], True, verified)
                        self.assertEqual(verified["failed_declarations"], [])

    def test_simplifier_audits_linked_proofs_within_the_request_deadline(self):
        declarations = ["theorem link0 : True := target\n"]
        declarations.extend(f"theorem link{i} : True := link{i - 1}\n" for i in range(1, 1400))
        source = ("import Init\ntheorem target : True := by\n"
                  "  have unused : Nat := 3\n  exact True.intro\n" + "".join(declarations))
        expected = source.replace("  have unused : Nat := 3\n", "")
        with core_gateway() as base:
            for ignore_imports in (True, False):
                with self.subTest(ignore_imports=ignore_imports):
                    result = self.run_tool(base, "simplify_theorems", source, names=["target"],
                                           simplifications=["remove_unused_haves"], timeout_seconds=5,
                                           ignore_imports=ignore_imports)
                    self.assertEqual(result.get("content"), expected, result)
                    self.assertEqual(result["simplification_stats"]["remove_unused_haves"], 1)
                    self.assertEqual(result["lean_messages"]["errors"], [])

    def test_simplifier_removes_first_inline_tactics_and_keeps_comments(self):
        cases = (
            ("skip; skip; exact True.intro", "exact True.intro", 2),
            ("{ skip /- α /- ; -/ note -/; exact True.intro }",
             "{ /- α /- ; -/ note -/ exact True.intro }", 1),
            ("skip; /- keep β -/ exact True.intro", "/- keep β -/ exact True.intro", 1),
        )
        with core_gateway() as base:
            for original, expected, count in cases:
                with self.subTest(original=original):
                    prefix = "import Init\ntheorem inlineProof : True := by "
                    result = self.run_tool(base, "simplify_theorems", prefix + original + "\n",
                                           simplifications=["remove_unused_tactics"])
                    self.assertEqual(result["content"], prefix + expected + "\n", result)
                    self.assertEqual(result["lean_messages"]["errors"], [], result)
                    self.assertEqual(result["simplification_stats"]["remove_unused_tactics"], count, result)
                    self.assert_importable(result["content"], "example : True := inlineProof\n", "InlineSimplified")
                    repeated = self.run_tool(base, "simplify_theorems", result["content"],
                                             simplifications=["remove_unused_tactics"])
                    self.assertEqual(repeated["content"], result["content"])
                    self.assertEqual(repeated["simplification_stats"]["remove_unused_tactics"], 0)

    def test_simp_linter_removes_arguments_across_comments_and_line_breaks(self):
        source = (
            "import Init\nset_option linter.unusedSimpArgs true\nnamespace Ω\n"
            "theorem target (n m : Nat) : (n + 0, 0 + m) = (n, m) := by\n"
            "  simp only [Nat.mul_one /- keep α, /- nested -/ -/\n    , Nat.add_zero,"
            " Nat.zero_add, -- keep β,\n    Nat.one_mul]\n"
            "theorem untouched (n : Nat) : n + 0 = n := by simp [Nat.mul_one]\n"
            "end Ω\n"
        )
        expected = source.replace("Nat.mul_one /-", " /-", 1).replace("    , Nat.add_zero", "     Nat.add_zero")
        expected = expected.replace("Nat.zero_add, -- keep β,\n    Nat.one_mul", "Nat.zero_add -- keep β,\n    ")
        with core_gateway() as base:
            original = self.run_tool(base, "check", source)
            errors = original["lean_messages"]["errors"]
            options = {"names": ["Ω.target"], "simplifications": ["apply_linter_hints"]}
            if len(errors) == 1 and "unknown option" in errors[0].lower() and "linter.unusedSimpArgs" in errors[0]:
                old_source = source.replace("set_option linter.unusedSimpArgs true\n", "")
                result = self.run_tool(base, "simplify_theorems", old_source, **options)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["content"], old_source, result)
                self.assertEqual(result["simplification_stats"]["apply_linter_hints"], 0)
                return
            self.assertEqual(errors, [], original)
            result = self.run_tool(base, "simplify_theorems", source, **options)
            self.assertEqual(result["content"], expected, result)
            self.assertEqual(result["simplification_stats"]["apply_linter_hints"], 2)
            self.assertEqual(result["lean_messages"]["errors"], [], result)
            verified = self.run_tool(base, "verify_proof", result["content"], formal_statement=source)
            self.assertIs(verified["okay"], True, verified)
            self.assert_importable(result["content"], "example : (2 + 0, 0 + 3) = (2, 3) := Ω.target 2 3",
                                   "SimpHintTrivia")
            repeated = self.run_tool(base, "simplify_theorems", result["content"], **options)
            self.assertEqual(repeated["content"], result["content"])
            self.assertEqual(repeated["simplification_stats"]["apply_linter_hints"], 0)

    def test_simplifier_checks_alternatives_and_applies_the_full_suggested_edit(self):
        # The first alternative fails. The second is one editor action spanning two lines.
        source = r'''import Lean
open Lean Elab Tactic
elab "finish_hint" : tactic => do
  Meta.Tactic.TryThis.addSuggestions (← getRef) #[
    { suggestion := .string "exact false" },
    { suggestion := .string "refine id ?_\n  exact True.intro" }]
  evalTactic (← `(tactic| trivial))
elab "plain_hint" : tactic => do
  logInfo "Try this: trivial"
  evalTactic (← `(tactic| trivial))
elab "bad_hint" : tactic => do
  Meta.Tactic.TryThis.addSuggestion (← getRef) { suggestion := .string "sorry" }
  evalTactic (← `(tactic| trivial))
theorem multi : True := by
  finish_hint -- keep this comment
theorem plain : True := by plain_hint
theorem keep : True := by bad_hint
'''
        expected = source.replace("  finish_hint --", "  refine id ?_\n  exact True.intro --")
        expected = expected.replace(":= by plain_hint", ":= by trivial")
        with core_gateway(imports="import Lean") as base:
            result = self.run_tool(base, "simplify_theorems", source,
                                   names=["multi", "plain", "keep"], simplifications=["apply_try_this"])
            self.assertEqual(result["content"], expected)
            self.assertEqual(result["simplification_stats"]["apply_try_this"], 2)
            self.assertEqual(result["lean_messages"]["errors"], [])
            checked = self.run_tool(base, "verify_proof", result["content"], formal_statement=source)
            self.assertIs(checked["okay"], True, checked)

    def test_written_macro_have_can_be_erased_and_repaired(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "erase a written have in a generated theorem")
        args = case["args"]
        formal = args["content"]
        with core_gateway() as base:
            erased = self.run_tool(base, "have2sorry", formal, names=args["names"])
            self.assertIn(case["contains"], erased["content"])
            incomplete = self.run_tool(base, "verify_proof", erased["content"], formal_statement=formal)
            self.assertIs(incomplete["okay"], False, incomplete)
            self.assertEqual(incomplete["failed_declarations"], case["unfinished"])

            repaired = self.run_tool(base, "repair_proofs", erased["content"], names=args["names"],
                                     repairs=["apply_terminal_tactics"],
                                     terminal_tactics=case["repair"]["terminal_tactics"])
            self.assertEqual(repaired["repair_stats"]["apply_terminal_tactics"], case["repair"]["applied"])
            candidate = repaired["content"]
            verdict = self.run_tool(base, "verify_proof", candidate, formal_statement=formal)
            self.assertIs(verdict["okay"], True, verdict)
            self.assertEqual(verdict["failed_declarations"], [])
            self.assert_importable(candidate, case["consumer"] + "\n", "RepairedMacroHave")

    def test_renamed_macro_proof_can_be_erased_and_restored(self):
        catalog = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())
        case = next(row for row in catalog["additional_cases"]
                    if row["name"] == "erase a proof written as a command macro argument")
        with core_gateway() as base:
            renamed = self.run_tool(base, "rename", case["args"]["content"],
                                    declarations={"Claims.exampleClaim": "Claims.restored"})
            self.assertEqual(renamed["tool_messages"]["errors"], [])
            self.assertEqual(renamed["lean_messages"]["errors"], [])
            self.assertIn("emitClaim restored := True.intro", renamed["content"])

            erased = self.run_tool(base, "theorem2sorry", renamed["content"], names=["Claims.restored"])
            self.assertEqual(erased["tool_messages"]["warnings"], [])
            self.assertIn("emitClaim restored := sorry", erased["content"])
            incomplete = self.run_tool(base, "verify_proof", erased["content"],
                                       formal_statement=erased["content"])
            self.assertIs(incomplete["okay"], False, incomplete)
            self.assertIn("Claims.restored", incomplete["failed_declarations"])
            complete = self.run_tool(base, "verify_proof", renamed["content"],
                                     formal_statement=erased["content"])
            self.assertIs(complete["okay"], True, complete)
            self.assertEqual(complete["failed_declarations"], [])

            result = self.run_tool(base, "extract_theorems", renamed["content"])
            replay = result["documents"]["Claims.restored"]["content"]
            readback = self.run_tool(base, "check", replay + "\nexample : True := Claims.restored\n")
            self.assertIs(readback["okay"], True, readback)
            self.assertEqual(readback["failed_declarations"], [])

    def test_every_tool_through_the_compiled_worker(self):
        contract = json.loads((ROOT / "tests/contracts/tool-results.json").read_text())

        def check_fields(actual, expected, path):
            for name, value in expected.items():
                self.assertIn(name, actual, path)
                self.assertIs(type(actual[name]), type(value), f"{path}.{name}")
                if isinstance(value, dict):
                    check_fields(actual[name], value, f"{path}.{name}")
                else:
                    self.assertEqual(actual[name], value, f"{path}.{name}")

        with core_gateway(anon_rate_limit=300) as base:
            with urlopen(base + "/v1/tools", timeout=10) as response:
                catalog = json.load(response)
            self.assertEqual(set(contract["tools"]), set(catalog))
            cases = list(contract["tools"].items())
            cases.extend((case["tool"], case) for case in contract.get("additional_cases", []))
            for name, case in cases:
                with self.subTest(tool=name, case=case.get("name", name)):
                    args = dict(case.get("args", {}), environment=ENVIRONMENT, timeout_seconds=30)
                    if "documents" not in args:
                        args.setdefault("content", contract["source"])
                    req = Request(f"{base}/api/v1/{name}", data=json.dumps(args).encode(),
                                  headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=60) as response:
                        self.assertEqual(response.status, 200)
                        result = json.load(response)
                    self.assertEqual(result["info"]["environment"], ENVIRONMENT)
                    errors = result["lean_messages"]["errors"]
                    if "leanError" in case:
                        self.assertTrue(any(case["leanError"] in message for message in errors), errors)
                    else:
                        self.assertFalse(errors, name)
                    self.assertFalse(result["tool_messages"]["errors"], name)
                    required_outputs = {field["name"] for field in catalog[name]["outputs"]
                                        if not field.get("optional")}
                    self.assertEqual(required_outputs - result.keys(), set(), result)
                    check_fields(result, case.get("expected", {}), name)
                    if "contains" in case:
                        self.assertIn(case["contains"], result["content"])
                    if "consumer" in case or "formal_statement" in case:
                        source = result["documents"][case["document"]]["content"] if "document" in case else result["content"]
                        if "consumer" in case:
                            source += "\n" + case["consumer"]
                        followup = {"ignore_imports": args.get("ignore_imports", True)}
                        if "formal_statement" in case:
                            checked = self.run_tool(base, "verify_proof", source,
                                                    formal_statement=case["formal_statement"], **followup)
                        else:
                            checked = self.run_tool(base, "check", source, **followup)
                        self.assertIs(checked["okay"], True, checked)
                        self.assertEqual(checked["failed_declarations"], case.get("unfinished", []))
                        self.assertEqual(checked["lean_messages"]["errors"], [])
