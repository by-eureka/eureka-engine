# Eureka Engine

Open infrastructure for Lean 4 theorem proving: an HTTP service of proof utilities
(verify, check, extract, transform, repair, disprove, merge, normalize) that runs Lean
metaprograms on pre-imported Mathlib environments. The API is wire-compatible with Axiom's
[AXLE](https://axle.axiommath.ai), so the `axiom-axle` Python client, CLI and MCP server
work against it by changing one URL. Built by the Eureka project for the NSF and hosted at
TACC. The Engine source is licensed under Apache-2.0. Pull access to the prebuilt worker images is managed separately on Docker Hub.

```
browser / axle client ── HTTPS ── Cloudflare tunnel ── Caddy ──┬── site/dist (eureka-web)
                                                              └── /api/*, /v1/* ── gateway (127.0.0.1:8420)
                                                                                      │ one request = one JSON line
                                                                                      ▼
                                                 docker run eureka-engine/<environment> ── engine-worker (Lean)
                                                   Lean toolchain + prebuilt Mathlib/library, no network, 16 GB
```

[Check your first proof](docs/setup/quickstart.md) · [Self-host the API with Docker workers](docs/setup/installation.md) · [Run a worker directly](docs/setup/docker.md) · [Choose a version](docs/environments/index.md)

## Layout

| Path | What it is |
|---|---|
| `lean/` | The engine: Lean metaprograms implementing the 16 tools, and the `engine-worker` executable that imports an environment once and answers JSON-line requests on stdin/stdout. Depends on Lean core only; Mathlib is loaded at run time. `lean/compat/` holds the per-toolchain variants of `Compat.lean`. |
| `gateway/` | The HTTP API (Python 3.12, standard library only): routes, validation against `tools.json`, per-environment worker pools over Docker, API keys and limits, response cache, `/v1/status`, machine-readable docs, optional Comparator verification. See `gateway/README.md`. |
| `docker/` | `Dockerfile.env` and `build-env.sh`: one image per environment (toolchain + prebuilt project + engine). |
| `environments.json` | Compiler, library, and imports for every [documented environment](docs/environments/index.md). |
| `docs/` | Documentation served under `/v1/docs`; `docs/generate.py` generates tool and environment guides. Run `python3 docs/generate.py --check` to check them. |
| `tests/` | `test_gateway.py` (unit tests with a fake worker), `worker_client.py` (talk to a worker directly). |
| `scripts/` | `start.sh` / `stop.sh` for the gateway. |
| `dev/` | A Lake project whose `.lake/packages` points at the prebuilt Mathlib on this machine, for running the worker without Docker. |

## Running

Build the engine (Lean 4.33.0 via elan) and run the tests:

```bash
cd lean && lake build && cd ..
python3 -m unittest tests.test_gateway -v
python3 tests/worker_client.py --tool check --content 'theorem foo : 1 = 1 := rfl'
```

Build an environment image and start the gateway (settings in `gateway.env`, see `gateway/config.py`):

```bash
docker/build-env.sh lean-4.35.0            # build the environment you need
PROJECT_BASE=beam-pool:local docker/build-env.sh lean-4.33.0   # reuse the harness's prebuilt project
scripts/start.sh                           # logs/gateway.log, 127.0.0.1:8420
curl -s localhost:8420/v1/environments | jq
curl -s -X POST localhost:8420/api/v1/check -H 'Content-Type: application/json' \
    -d '{"content": "import Mathlib\ntheorem t : 1 + 1 = 2 := by decide", "environment": "lean-4.33.0"}' | jq
scripts/stop.sh
```

Without Docker (development), the gateway can run the worker binary directly:
`WORKER_BACKEND=subprocess WORKER_COMMAND="lean/.lake/build/bin/engine-worker --name {env}"`
with `LEAN_PATH` and `LEAN_SYSROOT` from `lake env` in `dev/project`.

## API

Identical to AXLE's: `POST /api/v1/<tool>` with the tool's JSON arguments plus `environment`;
`GET /v1/environments`, `GET /v1/status`, `GET /v1/tools`, `GET /v1/docs/...`. Fatal errors are
200 responses with `user_error`, `internal_error` or `error` (+ `error_type`). Authentication is a
`Bearer` API key (created on the website) or a signed-in user's token. On by-eureka.org
(`REQUIRE_TACC=1`) a tool runs only for an account that signed in with TACC: anonymous requests get
401, other accounts 403. Without that setting anonymous requests work with lower limits. One extension: `verify_proof` accepts `use_comparator` to have Lean FRO's
Comparator judge the proof as well.

```python
from axle import AxleClient            # pip install axiom-axle
async with AxleClient(url="https://by-eureka.org") as client:
    result = await client.check(content="import Mathlib\n#eval 2 + 2", environment="lean-4.33.0")
```

## How a request is served

1. The gateway validates the body against `gateway/tools.json`, authenticates, and takes a warm
   worker of the environment (or starts one; Mathlib imports in about 6 s).
2. The worker runs the tool: it parses and elaborates the content command by command on top of
   the imported environment, keeping messages, info trees, timings and the constants each command
   added, then computes the tool's answer from them (see `lean/EurekaEngine/*.lean`, one file per
   tool group).
3. The response goes back as one JSON line; the gateway adds the `info` block, logs the request,
   caches successes, and by default retires the container and starts a fresh one.

Timeouts are cooperative inside the worker (a cancel token checked at every heartbeat) and hard
at the gateway (`docker kill` at `timeout_seconds` + grace). Memory is capped by the container.

## Environments and disk

Every environment is a Docker image. `GET /v1/environments` lists the workers installed on that gateway.
Consult the [environment directory](docs/environments/index.md) for compressed layer sizes by platform. Docker also needs space to unpack those layers. Use `docker system df -v` to inspect shared layers and local usage before installing additional workers.

## Website

The playground and API-key management live in the website repository (`~/eureka-web`, page
`/app/`); Caddy proxies `/api/*` and `/v1/*` to the gateway. `schema-engine.sql` there creates
the `engine_api_keys` table the gateway reads.

## Build the documentation

The gateway and workbench serve the guides from `docs/`. Edit the source catalog in `environments.json`, tool schemas in `gateway/tools.json`, and the Docker quickstart template in `docs/templates/docker.md.in`. The other setup and task guides are Markdown. The pinned releases in `docs/image-releases.json` record the registry index digest, platforms, toolchain, library revision and Mathlib commit from each shipped image. Add a release there after inspecting its published index and in-image Lake manifest. For each runnable platform, store the sum of its manifest's `layers[].size` as `compressed_layer_bytes`. The release index also references attestations, which are separate from the worker filesystem.

```sh
python3 docs/generate.py
python3 -m unittest tests.test_docs
python3 docs/export.py /tmp/eureka-engine-guides
```

The specialist-library guides use the complete Lean files in `docs/examples/`. After editing a proof, run `python3 docs/generate.py` and `python3 docs/verify_examples.py --version-guides cslib` (substitute its environment ID). This checks the published proof, verifies it against its statement, and rejects a placeholder in the same worker. Omit the IDs after `--version-guides` to check every pinned environment. Docker pulls any missing images.

Each tool's `example_summary` and `example_response` describe its HTTP example in `gateway/tools.json`. With Docker Hub pull access, run `python3 docs/verify_examples.py` to replay the requests in their pinned worker and compare every published JSON field. The snapshots omit timings, gateway metadata and per-declaration heartbeat counts.

Open `index.html` in the export directory to browse offline, or serve that directory from a static web server. Each page links to its Markdown source. The Documentation workflow checks generated pages and links and makes the HTML collection available as an artifact.
