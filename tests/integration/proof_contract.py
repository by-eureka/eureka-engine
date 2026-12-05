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
