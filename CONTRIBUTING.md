# Contribute to Eureka Engine

Describe the reader's task and expected result in an issue before changing a public tool or example. A report can be as short as the page, the environment you selected, and what you expected Lean to return. Update the corresponding guide in the same PR and record how you checked it. [Report a problem with a guide](https://github.com/by-eureka/eureka-engine/issues/new)

## Test the gateway

From the checkout root, use Python 3.12 or later. These tests start a local gateway with a simulated worker and exercise requests, access control and failure responses.

```sh
python3 -m unittest tests.test_gateway tests.test_require_tacc
```

To send your own request to the simulated worker, follow [Run the gateway locally](gateway/README.md#running). Use a real worker to check Lean semantics. [Run a worker directly](docs/setup/docker.md)

## Change a proof tool

Tool implementations live in [lean/EurekaEngine](lean/EurekaEngine). The worker reads requests on stdin. The gateway validates the HTTP arguments against [tools.json](gateway/tools.json) and sends the worker the tool name and arguments. Keep the implementation, schema, example and expected result together in the PR.

Build the worker using elan and the toolchain pinned in [lean/lean-toolchain](lean/lean-toolchain).

```sh
(cd lean && lake build)
```

For development with Mathlib, prepare the matching Lake project in `dev/project` before using `tests/worker_client.py`. To build an environment image from source, use [docker/build-env.sh](docker/build-env.sh) with an environment ID. [Compiler compatibility notes](lean/compat/README.md) · [Worker protocol](gateway/README.md#worker-protocol)

## Change a guide

| Content | Edit this source |
| --- | --- |
| Reader walkthroughs | Markdown in [docs/setup](docs/setup) and [docs/guides](docs/guides). The Docker guide is generated from [its template](docs/templates/docker.md.in). |
| Tool reference | [Tool schemas](gateway/tools.json), including the example request, `example_response` and `example_summary`. |
| Environment reference | [Environment catalog](environments.json), [published image records](docs/image-releases.json) and [specialist proof examples](docs/examples). |

For a new image record, inspect the published index and in-image Lake manifest. Record the immutable index digest, toolchain, library and Mathlib revisions. For each runnable architecture, sum the compressed layer sizes in its manifest. Attestation manifests are separate from runnable platforms.

From the repository root, regenerate the pages after editing their inputs, check the links, and open `index.html` in the export directory.

```sh
python3 docs/generate.py
python3 docs/generate.py --check
python3 -m unittest tests.test_docs
python3 docs/export.py /tmp/eureka-engine-guides
```

The [Documentation workflow](.github/workflows/docs.yml) builds the same offline collection. To recover the guides for an older checkout, export from that revision. For a deployed gateway, `/v1/docs/` serves its own guides.

## Replay a documented proof

With pull access to the pinned Docker workers, run `python3 docs/verify_examples.py` to compare the tool responses with their published examples. For a changed specialist proof, run `python3 docs/verify_examples.py --version-guides cslib` with the affected environment ID. It checks the example, verifies the statement, and rejects a placeholder. Omitting the IDs after `--version-guides` checks every pinned environment and can pull several large images.

## Verify the Engine contracts

Run `python3 -m unittest discover -s tests/unit` for isolated unit tests. To inspect Python coverage, install the coverage.py version from the [Engine workflow](.github/workflows/engine-tests.yml), run `python3 -m coverage run -m unittest discover -s tests/unit`, then `python3 -m coverage report --fail-under=100`. CI requires every Python statement and branch in `gateway/`, `docker/`, `docs/` and `scripts/` to be covered, including files the tests never import.

Run `(cd lean && lake build && lake test)` for the worker and its native unit tests. The tests check request arguments, declaration selection, proof comparisons and tactic edits at UTF-8 byte offsets. CI uses the image build’s compatibility module for each compiler. It runs the native suite, the image release client and the HTTP contracts on the pinned compiler and the versions listed in the [Engine test matrix](.github/workflows/engine-tests.yml).

CI builds the native test driver with `lake build unitTests` so the workflow identifies a stalled build separately from a stalled test run. It runs `lake env .lake/build/bin/unitTests` in separate steps with `--suite engine` for worker and transformation tests and `--suite proof-checks` for verification and disproof tests. The driver logs each test as it starts and runs groups of tests in fresh processes to release their Lean environments between groups. Run `lake test` locally to run all cases.

The pinned and Lean 4.21.0 jobs build the corresponding Plausible revisions from the runtime catalog. They exercise the witness response, declaration-local sample generators and failure to synthesize a testable instance over HTTP. To repeat the test, run `lake build Plausible` in the matching Plausible checkout, then run `PLAUSIBLE_DIR=/path/to/plausible python3 -m unittest tests.integration.plausible` from the Engine repository with the same toolchain used to build the worker.

To measure native unit coverage after the build, use matching versions of Clang, llvm-cov and llvm-profdata.

```sh
python3 tests/native_coverage.py lean-native-unit.json --lcov lean-native-unit.lcov
```

The JSON summary measures functions, branches and lines in the **generated C** for every worker module, including modules with zero hits. Each C filename matches its Lean module. Add `--protocol-report lean-native-protocol.json --protocol-lcov lean-native-protocol.lcov` for the worker protocol and strict-import subprocesses. Add `--http-report lean-native-http.json --http-lcov lean-native-http.lcov` for the HTTP proof and pool recovery suites. CI publishes all three profiles for the pinned compiler. On Linux, continuous profiles retain hits from workers that exit directly or are stopped by the pool. Image-builds qualifies its vendored worker separately.

To find a test gap, open the LCOV report at the module's `SF:` record. `FNDA:` gives the call count for each generated function and `DA:` gives the hit count for each line. CI also publishes the unit and protocol profiles for one compiler per older compatibility module. Compare runs of the same compiler because Lean versions generate different C.


To check the [HTTP proof result cases](tests/contracts/proof-results.json), run `(cd lean && lake build)` and `python3 -m unittest tests.integration.proof_contract -v`. This starts a loopback gateway with a real Lean worker, private temporary state and the compiler's core library. It checks complete, incomplete, invalid and changed statements. To run a consumer against the same provider, use `python3 -m tests.integration.core_gateway COMMAND [ARGS...]`. The command receives `EUREKA_ENGINE_URL` and `EUREKA_ENGINE_ENVIRONMENT`.

In a [shared tool result case](tests/contracts/tool-results.json), add a compilable `formal_statement` beside `args` when testing a repair of invalid source. The provider, Workbench and CLI verify the repaired source against that statement. If the case supplies a `consumer`, they append it to the source before verification. Follow-up checks use the import policy of the original request.

For a `disprove` case, include `disproved_theorems`, `disproof_outcomes`, `results` and `negated` in `expected` so the Workbench can check the displayed verdict, message and goal for each theorem.

The compiler matrix also runs the proof checks from the pinned image release client against each newly built worker. Update its commit in the [Engine workflow](.github/workflows/engine-tests.yml) when the [image qualification tests](https://github.com/by-eureka/image-builds/blob/main/scripts/smoke.py) change.

The [packaged Engine check](.github/workflows/packaged-engine.yml) builds the release canary from the proposed worker and catalog on native x86-64 and ARM64 Linux. It checks the container entrypoint and sends a Mathlib proof through the Docker-backed HTTP gateway. To repeat the HTTP check with a local canary image, run `EUREKA_ENGINE_IMAGE=local/engine:proof-test EUREKA_ENGINE_ENVIRONMENT=lean-4.35.0 python3 -m unittest tests.integration.packaged_engine`, using the environment ID selected at build time.

Run `python3 -m unittest tests.integration.pool_recovery -v` after building Lean to check recovery. The first worker fails during startup or exits during a request. Its replacement must finish the original HTTP request with the compiled Lean worker.
