"""Run the shipped Plausible tactic through the compiled worker and HTTP gateway."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from urllib.request import Request, urlopen

from tests.integration.core_gateway import ENVIRONMENT, ROOT, core_gateway


class PlausibleContract(unittest.TestCase):
    def test_witness_for_a_false_theorem_only(self):
        package = Path(os.environ["PLAUSIBLE_DIR"]).resolve(strict=True)
        toolchain = (ROOT / "lean/lean-toolchain").read_text().strip()
        self.assertEqual((package / "lean-toolchain").read_text().strip(), toolchain)
        catalog = json.loads((ROOT / "environments.json").read_text())
        runtime = next(e for e in catalog["environments"] if e["lean_toolchain"] == toolchain)
        pin = next(d["rev"] for d in runtime["dependencies"] if d["name"] == "plausible")
        revision = subprocess.check_output(["git", "-C", str(package), "rev-parse", "HEAD"], text=True).strip()
        self.assertTrue(revision.startswith(pin), f"Runtime requires Plausible {pin}, checkout is {revision}")
        library = package / ".lake/build/lib/lean"
        self.assertTrue((library / "Plausible.olean").is_file(), "Build the Plausible library before this test")

        source = ("import Plausible\ntheorem falseClaim (x : Unit) : x ≠ x := by sorry\n"
                  "theorem trueClaim (x : Unit) : x = x := rfl")
        with core_gateway(imports="import Plausible", lean_path=library) as base:
            body = {"content": source, "environment": ENVIRONMENT, "terminal_tactics": []}
            request = Request(base + "/api/v1/disprove", data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=60) as response:
                self.assertEqual(response.status, 200)
                result = json.load(response)
        self.assertEqual(result["lean_messages"]["errors"], [])
        self.assertEqual(result["tool_messages"]["errors"], [])
        self.assertEqual(result["disproved_theorems"], ["falseClaim"])
        self.assertEqual(result["disproof_outcomes"], {"falseClaim": "counterexample", "trueClaim": "inconclusive"})
        self.assertTrue(result["results"]["falseClaim"].startswith("Disprove: Plausible reported a counterexample."))
        self.assertIn("Found a counter-example!", result["results"]["falseClaim"])
        self.assertIn("x := ()", result["results"]["falseClaim"])
        self.assertEqual(result["results"]["trueClaim"], "Disprove: failed to prove negation.")
