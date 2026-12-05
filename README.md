# Eureka Engine

Eureka Engine checks Lean code and verifies a proposed proof against a separate theorem statement. Run it in the hosted workbench, call its AXLE-compatible HTTP API, or send requests directly to a Docker worker.

## Check your first proof

Sign in with TACC, open the workbench, and select `lean-4.35.0`. Paste this theorem and choose **Check**.

```lean
import Mathlib

theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp
```

For this proof, `okay` is true and `failed_declarations` is empty. Try replacing `simp` with `sorry`. Lean accepts a placeholder, but the declaration now appears in `failed_declarations`. The quickstart shows the same request over HTTP. [Open the workbench](https://by-eureka.org/app/) · [Follow the quickstart](docs/setup/quickstart.md)

<a id="running"></a>
<a id="api"></a>
<a id="environments-and-disk"></a>

## Choose how to run Engine

| I want to… | Start here |
| --- | --- |
| Call the hosted service from a script | [Create an API key](docs/setup/configuration.md#create-an-api-key-for-hosted-scripts), then use [curl](docs/setup/quickstart.md#send-the-same-proof-over-http), [Python](docs/setup/python-api.md) or the [CLI](docs/setup/cli-reference.md). |
| Work with a particular compiler or library | [Choose a worker by Lean version, Mathlib revision and import header](docs/environments/index.md). |
| Check a candidate against the original problem in CI | [Verify a proof in CI](docs/guides/verify-in-ci.md). |
| Check a file on my machine | [Run an Engine worker offline](docs/setup/docker.md), or [use the public Lean Beam compiler image](docs/guides/lean-beam.md). Prebuilt Engine worker pulls require Docker Hub access. |
| Serve the API for my team | [Self-host a gateway and run its first authenticated check](docs/setup/installation.md). |
| Diagnose a proof or look up a tool | [Debug a proof](docs/guides/debug-a-proof.md) · [Tool reference](docs/tools/index.md) · [All guides](docs/index.md) |

<a id="how-a-request-is-served"></a>

## How a request runs

The gateway validates the request and sends one JSON line to a worker for the chosen environment. The worker uses its preloaded Lean libraries and returns diagnostics or a verification result. The gateway adds a request ID and timing information. The browser and API clients use the same tools. [Gateway reference](gateway/README.md) · [Workbench repository](https://github.com/by-eureka/eureka-web)

<a id="build-the-documentation"></a>

To develop the worker, test the gateway, or correct a guide, start with the [contributor guide](CONTRIBUTING.md). The [Apache-2.0 license](LICENSE) covers the Engine source.
