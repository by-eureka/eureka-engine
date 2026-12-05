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
