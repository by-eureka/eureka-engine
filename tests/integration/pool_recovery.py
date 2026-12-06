"""An interrupted worker must be replaceable without a second HTTP request from the client."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.request import Request, urlopen

from tests.integration.core_gateway import ENVIRONMENT, ROOT, core_gateway


# Inject the first-start failure, then run every replacement with its normal environment.
FIRST_START = """
import json, os, sys
from pathlib import Path
state, mode, binary, *args = sys.argv[1:]
with (Path(state) / "starts").open("a") as f:
    print(os.getpid(), file=f)
try:
    (Path(state) / "first").touch(exist_ok=False)
except FileExistsError:
    os.execv(binary, [binary, *args])
if mode == "invalid-import-header":
    os.environ["ENGINE_IMPORTS"] = "import Init\\n#check Nat"
    os.execv(binary, [binary, *args])
elif mode == "before-ready":
    print("[]", flush=True)
else:
    print(json.dumps({"event": "ready", "environment": args[-1]}), flush=True)
    line = sys.stdin.readline()
    (Path(state) / "interrupted-request").write_text(line)
"""


class WorkerRecovery(unittest.TestCase):
    def test_original_request_completes_on_a_fresh_lean_worker(self):
        cases = json.loads((ROOT / "tests/contracts/proof-results.json").read_text())
        proof = next(row for row in cases if row["tool"] == "verify_proof" and row["okay"])
        payload = {**proof["args"], "environment": ENVIRONMENT}
        for mode in ("before-ready", "invalid-import-header", "mid-request"):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                command = (sys.executable, "-c", FIRST_START, directory, mode)
                with core_gateway(worker_prefix=command) as url:
                    request = Request(url + "/api/v1/verify_proof", data=json.dumps(payload).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=60) as response:
                        self.assertEqual(response.status, 200)
                        result = json.load(response)
                    self.assertIs(result["okay"], True, result)
                    self.assertEqual(result["failed_declarations"], [])
                    self.assertEqual(result["info"]["environment"], ENVIRONMENT)
                starts = (Path(directory) / "starts").read_text().splitlines()
                self.assertEqual(len(starts), 2, starts)
                self.assertNotEqual(*starts)
                if mode == "mid-request":
                    interrupted = json.loads((Path(directory) / "interrupted-request").read_text())
                    self.assertEqual(interrupted["tool"], "verify_proof")
                    self.assertEqual(interrupted["args"]["formal_statement"], payload["formal_statement"])
