"""Verify Mathlib over HTTP using the candidate image built by the release workflow."""
import json
import os
import subprocess
import unittest
from urllib.request import Request, urlopen

from tests.integration.core_gateway import ROOT, gateway_process


class PackagedEngine(unittest.TestCase):
    def test_mathlib_verification_from_the_candidate_image(self):
        name = os.environ["EUREKA_ENGINE_ENVIRONMENT"]
        image = os.environ["EUREKA_ENGINE_IMAGE"]
        image_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                                           text=True).strip()
        self.assertRegex(image_id, r"^sha256:[0-9a-f]{64}$")
        catalog = json.loads((ROOT / "environments.json").read_text())
        environment = next(row for row in catalog["environments"] if row["name"] == name)
        declaration = environment["imports"] + "\ntheorem square_shift (x : ℤ) : (x + 1)^2 = x^2 + 2*x + 1 := "
        formal = declaration + "by sorry"
        with gateway_process(dict(environment, image=image, warm=0), {"WORKER_BACKEND": "docker"}) as base:
            with urlopen(base + "/v1/environments", timeout=10) as response:
                self.assertEqual([row["name"] for row in json.load(response)], [name])
            for proof, okay, failed in [("by ring", True, []), ("by sorry", False, ["square_shift"])]:
                with self.subTest(proof=proof):
                    body = dict(environment=name, formal_statement=formal, content=declaration + proof)
                    req = Request(base + "/api/v1/verify_proof", data=json.dumps(body).encode(),
                                  headers={"Content-Type": "application/json"})
                    with urlopen(req, timeout=360) as response:
                        result = json.load(response)
                    self.assertIs(result.get("okay"), okay, result)
                    self.assertEqual(result["failed_declarations"], failed)
                    self.assertEqual(result["info"]["environment"], name)
                    self.assertEqual(result["info"]["_executor_docker_image_id"], image_id)
