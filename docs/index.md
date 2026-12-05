# Eureka Engine

Check a Lean file, inspect an unfinished proof, or verify a candidate against the theorem you meant to prove. Each request runs in a named environment with a specific Lean compiler and a prebuilt library.

## Check your first proof

The [quickstart](setup/quickstart.md) walks through one theorem in the browser and over HTTP. It shows what Lean returns for a complete proof and what changes if you leave a `sorry`.

| What do you want to do? | Start here |
| --- | --- |
| Try Lean in a browser | [Open the workbench](https://by-eureka.org/app/) |
| Serve the HTTP API from your own machine | [Self-host with Docker workers](setup/installation.md) · [Use your own authentication](setup/installation.md#use-your-own-authentication) |
| Understand a type error | [Find the failing line and inspect its goal](guides/debug-a-proof.md) |
| Call Engine from a script or CI | [HTTP quickstart](setup/quickstart.md#send-the-same-proof-over-http) · [Python](setup/python-api.md) · [CLI](setup/cli-reference.md) |
| Compile a Lean file locally or inspect goals in an MCP client | [Run Lean Beam from its public Docker image](guides/lean-beam.md) |
| Run Eureka's proof tools on your own machine | [Pull an Engine worker and run it offline](setup/docker.md) |
| Match an existing Lean project | [Choose a version and library](environments/index.md) |
| Compare a candidate with a known statement | [Verify a proof](guides/verify-a-proof.md) |
| Fail a CI job when a solution is incomplete | [Verify a proof in CI](guides/verify-in-ci.md) |
| Inspect declarations, transform a file, or repair a proof | [Browse the tool reference](tools/index.md) |

## Find the right environment

Start with the project's `lean-toolchain` file. Two projects on the same Lean version can use different libraries or Mathlib revisions. The [environment directory](environments/index.md) links to the compiler, library revisions, imports, Docker image and proof request for each supported combination.

## Read the docs from code

The [page manifest](/v1/docs/pages.json) lists documentation pages. The [Markdown export](/v1/docs/all.json) includes their contents. The [tool catalog](/v1/tools) describes request parameters and response fields. Each gateway serves these resources alongside its guides. The offline bundle includes all three as JSON files beside `index.html`.

## Report a documentation problem

Include the guide title, environment ID, and the step where the result differed. Contributors can open a repository issue. Readers can also reach the team through the project website. [Engine issues](https://github.com/by-eureka/eureka-engine/issues/new) · [Contact Eureka](https://by-eureka.org/#contact-title)
