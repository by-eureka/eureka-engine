"""Real provider verification of the Engine HTTP proof result contract."""
import json
from urllib.request import Request, urlopen
from uuid import UUID
import unittest

from tests.integration.core_gateway import core_gateway, ENVIRONMENT, ROOT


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
                    if case["name"] == "type error":
                        self.assertTrue(result["lean_messages"]["errors"])
                    if case["tool"] == "verify_proof":
                        self.assertNotIn("_formal_declarations", result)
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

        with core_gateway() as base:
            with urlopen(base + "/v1/tools", timeout=10) as response:
                catalog = json.load(response)
            self.assertEqual(set(contract["tools"]), set(catalog))
            for name, case in contract["tools"].items():
                with self.subTest(tool=name):
                    args = dict(case.get("args", {}), environment=ENVIRONMENT, timeout_seconds=30)
                    if "documents" not in args:
                        args.setdefault("content", contract["source"])
                    req = Request(f"{base}/api/v1/{name}", data=json.dumps(args).encode(),
                                  headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=60) as response:
                        self.assertEqual(response.status, 200)
                        result = json.load(response)
                    self.assertEqual(result["info"]["environment"], ENVIRONMENT)
                    self.assertFalse(result["lean_messages"]["errors"], name)
                    self.assertFalse(result["tool_messages"]["errors"], name)
                    self.assertTrue({field["name"] for field in catalog[name]["outputs"]} <= result.keys())
                    check_fields(result, case.get("expected", {}), name)
                    if "contains" in case:
                        self.assertIn(case["contains"], result["content"])
