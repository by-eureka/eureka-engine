# Eureka Engine

## Lean proof tools as open infrastructure

Eureka Engine is an open-source, self-hosted service of Lean 4 utilities for theorem proving:
verifying candidate proofs against formal statements, checking files, splitting files into
declarations, converting proofs to `sorry`, extracting `have`s and `sorry`s into lemmas,
repairing and simplifying proofs, disproving statements, merging and normalizing files.
The tools are Lean metaprograms running on a pre-imported Mathlib environment, served over
HTTP, and the API is wire-compatible with Axiom's [AXLE](https://axle.axiommath.ai), so AXLE's
Python client, CLI and MCP server work against it by changing one URL.

It is built by the Eureka project and hosted at TACC for the research community. All of it,
the Lean metaprograms, the Docker environments and the gateway, is open source.

## Usage Methods

1. **Web interface**: the workbench at [https://by-eureka.org/app/](https://by-eureka.org/app/)
2. **Python API**: `pip install axiom-axle`, then `AxleClient(url="https://by-eureka.org")` ([Python API](setup/python-api.md))
3. **CLI**: `AXLE_API_URL=https://by-eureka.org axle check file.lean --environment lean-4.33.0` ([CLI Reference](setup/cli-reference.md))
4. **HTTP API**: `POST https://by-eureka.org/api/v1/<tool>` with a JSON body ([Quick Start](setup/quickstart.md))

## Available Tools

| Endpoint | Description |
|----------|-------------|
| `verify_proof` | Validate a proof against a formal statement (optionally also with Lean FRO's Comparator) |
| `check` | Check Lean code for errors |
| `extract_theorems` | Split file into individual theorems with dependencies (deprecated: use `extract_decls`) |
| `extract_decls` | Split file into individual declarations with dependencies |
| `extract_proof_states` | Extract the proof state at each line of a proof |
| `rename` | Rename declarations |
| `theorem2lemma` | Convert between `theorem` and `lemma` keywords |
| `theorem2sorry` | Strip proofs from theorems |
| `merge` | Combine multiple Lean files |
| `simplify_theorems` | Simplify theorem proofs |
| `repair_proofs` | Attempt to repair broken proofs |
| `have2lemma` | Extract `have` statements to standalone lemmas |
| `have2sorry` | Replace `have` statements with `sorry` |
| `sorry2lemma` | Extract `sorry` and errors to standalone lemmas |
| `disprove` | Attempt to disprove theorems |
| `normalize` | Standardize Lean formatting |

Each tool's page documents its parameters and response fields.

## Environments

Every request names an `environment`: a Lean toolchain with a prebuilt library, most often
Mathlib at the matching release. `GET /v1/environments` lists the ones this deployment serves
(Lean 4.21.0 through 4.35.0 with Mathlib, plus CSLib, Physlib, PrimeGapsLib and Aeneas), each built as
a Docker image by `docker/build-env.sh`. See [Configuration](setup/configuration.md).

## Links

- [Quick Start](setup/quickstart.md)
- [Configuration](setup/configuration.md)
- [Python API](setup/python-api.md)
- [CLI Reference](setup/cli-reference.md)
- [Tool Troubleshooting](tools/troubleshooting.md)
- [Service Troubleshooting](setup/troubleshooting.md)
- [Changelog](changelog.md)

## Machine-Readable Docs

| Endpoint | Description |
|----------|-------------|
| `/v1/docs/pages.json` | Page manifest in navigation order: slug, title, and HTML URL for every page |
| `/v1/docs/all.json` | The same manifest with each page's source markdown inlined |
| `/v1/docs/raw/{slug}.md` | One page's source markdown |
| `/v1/tools` | The tool metadata (inputs, outputs, examples) the web interface and these pages are generated from |

## Source and Issues

The code lives in the `eureka-engine` repository alongside the Eureka harness and website.
Bug reports and feature requests are welcome there.
