"""Run the shipped Plausible tactic through the compiled worker and HTTP gateway."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from urllib.request import Request, urlopen

from tests.integration.core_gateway import ENVIRONMENT, ROOT, core_gateway


LOCAL_SAMPLE_GENERATOR = (
    "import Plausible\ninductive Sample where\n  | only\n  deriving DecidableEq\n"
    "section\nlocal instance : Plausible.SampleableExt Sample where\n"
    "  proxy := Unit\n"
    # The Lean 4.21 pin takes Gen here. The current pin takes Arbitrary.
    "  sample := by first | exact pure () | exact ⟨pure ()⟩\n"
    "  interp _ := .only\n"
)


class PlausibleContract(unittest.TestCase):
    def setUp(self):
        package = Path(os.environ["PLAUSIBLE_DIR"]).resolve(strict=True)
        toolchain = os.environ.get("ELAN_TOOLCHAIN") or (ROOT / "lean/lean-toolchain").read_text().strip()
        self.assertEqual((package / "lean-toolchain").read_text().strip(), toolchain)
        catalog = json.loads((ROOT / "environments.json").read_text())
        runtime = next(e for e in catalog["environments"] if e["lean_toolchain"] == toolchain)
        pin = next(d["rev"] for d in runtime["dependencies"] if d["name"] == "plausible")
        revision = subprocess.check_output(["git", "-C", str(package), "rev-parse", "HEAD"], text=True).strip()
        self.assertTrue(revision.startswith(pin), f"Runtime requires Plausible {pin}, checkout is {revision}")
        self.library = package / ".lake/build/lib/lean"
        self.assertTrue((self.library / "Plausible.olean").is_file(), "Build Plausible before this test")

    def disprove(self, source, **options):
        with core_gateway(imports="import Plausible", lean_path=self.library) as base:
            body = {"content": source, "environment": ENVIRONMENT, "terminal_tactics": [], **options}
            request = Request(base + "/api/v1/disprove", data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=60) as response:
                self.assertEqual(response.status, 200)
                return json.load(response)

    def test_witness_for_a_false_theorem_only(self):
        source = ("import Plausible\ntheorem falseClaim (x : Unit) : x ≠ x := by sorry\n"
                  "theorem trueClaim (x : Unit) : x = x := rfl")
        result = self.disprove(source)
        self.assertEqual(result["lean_messages"]["errors"], [])
        self.assertEqual(result["tool_messages"]["errors"], [])
        self.assertEqual(result["disproved_theorems"], ["falseClaim"])
        self.assertEqual(result["disproof_outcomes"], {"falseClaim": "counterexample", "trueClaim": "inconclusive"})
        self.assertTrue(result["results"]["falseClaim"].startswith("Disprove: Plausible reported a counterexample."))
        self.assertIn("Found a counter-example!", result["results"]["falseClaim"])
        self.assertIn("x := ()", result["results"]["falseClaim"])
        self.assertEqual(result["results"]["trueClaim"], "Disprove: failed to prove negation.")

    def test_setup_diagnostic_quoting_the_report_title_is_inconclusive(self):
        source = ("import Plausible\nopaque «Found a counter-example!» : Type := Unit\n"
                  "theorem trueClaim (_ : «Found a counter-example!») : True := trivial\n")
        result = self.disprove(source, ignore_imports=False)
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["disproof_outcomes"], {"trueClaim": "inconclusive"}, result)
        self.assertEqual(result["disproved_theorems"], [])
        self.assertEqual(result["results"]["trueClaim"], "Disprove: failed to prove negation.")

    def test_counterexample_uses_the_sample_generator_active_at_the_selected_theorem(self):
        source = (LOCAL_SAMPLE_GENERATOR +
                  "theorem localClaim (x : Sample) : x ≠ x := sorry\nend\n"
                  "theorem outside (x : Sample) : x ≠ x := sorry\n")
        result = self.disprove(source, names=["localClaim", "outside"])
        self.assertEqual(result["lean_messages"]["errors"], [], result)
        self.assertEqual(result["tool_messages"]["errors"], [], result)
        self.assertEqual(result["disproof_outcomes"], {"localClaim": "counterexample", "outside": "inconclusive"}, result)
        self.assertEqual(result["disproved_theorems"], ["localClaim"])
        self.assertIn("Found a counter-example!", result["results"]["localClaim"])
        self.assertIn("x := ()", result["results"]["localClaim"])

    def test_mutual_disproofs_keep_the_sample_generator_inside_its_section(self):
        source = (LOCAL_SAMPLE_GENERATOR +
                  "mutual\n"
                  "  theorem localFirst (x : Sample) : x ≠ x := sorry\n"
                  "  theorem localSecond (x : Sample) : x ≠ x := sorry\n"
                  "end\nend\n"
                  "mutual\n"
                  "  theorem outsideFirst (x : Sample) : x ≠ x := sorry\n"
                  "  theorem outsideSecond (x : Sample) : x ≠ x := sorry\n"
                  "end\n")
        for cached_imports in (True, False):
            with self.subTest(cached_imports=cached_imports):
                result = self.disprove(source, ignore_imports=cached_imports)
                self.assertEqual(result["lean_messages"]["errors"], [], result)
                self.assertEqual(result["disproof_outcomes"], {
                    "localFirst": "counterexample", "localSecond": "counterexample",
                    "outsideFirst": "inconclusive", "outsideSecond": "inconclusive",
                }, result)
                self.assertEqual(result["disproved_theorems"], ["localFirst", "localSecond"])
                for theorem in result["disproved_theorems"]:
                    self.assertIn("Found a counter-example!", result["results"][theorem])
                    self.assertIn("x := ()", result["results"][theorem])
