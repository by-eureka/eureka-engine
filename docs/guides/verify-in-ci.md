# Verify a proof in CI

Make a CI job pass only when a candidate proves the statement you supplied. Use a reachable [self-hosted or hosted gateway](../setup/configuration.md#choose-your-gateway). To keep both files on the runner, [use the offline Docker example](#run-on-an-offline-worker) with a pre-pulled worker and jq.

## Prepare the two inputs

Use the `Statement.lean` and `Candidate.lean` files from [Verify a proof against a statement](verify-a-proof.md#give-engine-both-files). Commit them at the repository root for this example. If a solver generates the candidate, keep the reference statement in a location the solver cannot overwrite. Choose the [environment](../environments/index.md) that matches the reference.

## Run the check

Set `AXLE_API_URL` in the runner's environment and `AXLE_API_KEY` in its secret store. From the directory containing the two files, run:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install 'axiom-axle==1.9.1'
.venv/bin/axle verify-proof Statement.lean Candidate.lean \
  --environment lean-4.35.0 --strict
```

The final command exits 0 for the worked solution. Replace the candidate's `by simp` with `by sorry`, or change the candidate's conclusion to `0 = 0`. Both cases exit 3. The CLI prints Lean and verification messages with the verdict. A credential or connection error also fails the job. [CLI exit codes](../setup/cli-reference.md)

## Use GitHub Actions

Set the repository Actions variable `AXLE_API_URL` to your gateway's base URL and add its credential as the Actions secret `AXLE_API_KEY`. For the hosted service, use `https://by-eureka.org`. A private gateway needs a runner with network access to that address. Save this as `.github/workflows/verify-proof.yml` in the project that owns the proofs.

```yaml
name: Verify Lean proof
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  verify:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09 # v5
        with:
          persist-credentials: false
      - name: Install the AXLE client
        run: |
          python3 -m venv .venv
          .venv/bin/python -m pip install 'axiom-axle==1.9.1'
      - name: Verify the candidate
        env:
          AXLE_API_URL: ${{ vars.AXLE_API_URL }}
          AXLE_API_KEY: ${{ secrets.AXLE_API_KEY }}
        run: |
          : "${AXLE_API_URL:?Set the AXLE_API_URL repository variable}"
          .venv/bin/axle verify-proof Statement.lean Candidate.lean --environment lean-4.35.0 --strict
```

## Run on an offline worker

To keep both files on your runner, pull the [pinned Lean 4.35.0 worker](../environments/lean-4.35.0.md#pull-the-worker) with an authorized Docker Hub account. Keep its `IMAGE` variable set. Run the following in Bash with jq installed. The worker receives the files over stdin and runs with networking disabled.

```bash
set -euo pipefail
jq -nc --rawfile statement Statement.lean --rawfile candidate Candidate.lean \
  '{id:"ci", tool:"verify_proof", args:{formal_statement:$statement, content:$candidate}}' |
  docker run --rm -i --pull never --network none --platform linux/amd64 "$IMAGE" |
  jq -se 'map(select(.id == "ci")) | length == 1 and .[0].result.okay == true'
```

The last command reads past the worker's ready event and checks the reply for request `ci`. It prints `true` for a verified proof and exits nonzero for a rejected proof or a missing verdict. For compiler or verification messages, inspect the reply's `result.lean_messages` and `result.tool_messages`. [Docker worker protocol](../setup/docker.md#check-a-file-offline)
