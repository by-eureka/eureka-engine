# Engine gateway

The gateway serves the AXLE-compatible HTTP API, queues requests by environment, and exchanges JSON lines with Lean workers. For a real proof, follow the [Docker-backed installation](../docs/setup/installation.md). For client code, use the [HTTP quickstart](../docs/setup/quickstart.md#send-the-same-proof-over-http).

## Running

To exercise HTTP routing on a development machine, open a terminal in the repository root. Python 3.12 or later and the included simulated worker are sufficient.

```sh
WORKER_BACKEND=subprocess ENVIRONMENTS_FILE=gateway/environments_test.json python3 -m gateway.server
```

In another terminal, list the installed test environment and send one request.

```sh
curl -fsS http://127.0.0.1:8420/v1/environments
curl -fsS http://127.0.0.1:8420/api/v1/check \
  -H 'Content-Type: application/json' \
  -d '{"environment":"lean-4.33.0","content":"theorem t : 1 = 1 := rfl"}'
```

Expect the environment named `lean-4.33.0` and a response containing `info.request_id`. The simulated worker exercises the request path. Stop it with Ctrl+C. To test a running **real** worker, use `tests/smoke.sh BASE_URL ENVIRONMENT` or the [offline worker guide](../docs/setup/docker.md).

## Configuration

Set environment variables when starting the process. The background launcher [scripts/start.sh](../scripts/start.sh) also loads `gateway.env` from the checkout root and writes `logs/gateway.log`. [config.py](config.py) lists the supported settings and defaults, including worker resources, warm counts, queue timeouts, request limits and private credential files.

## Authentication and limits

The hosted deployment requires a TACC-linked account for tool requests. The browser supplies the session. Scripts use a bearer API key from that account. Self-hosted operators can require a local administration token. [Client authentication](../docs/setup/configuration.md#authentication) · [Self-hosted access](../docs/setup/installation.md#use-your-own-authentication)

`auth.py` recognizes the admin token, a hashed key in `engine_api_keys`, or a Supabase user session. With `REQUIRE_TACC=1`, tool requests with no recognized identity get HTTP 401 and an unlinked account gets 403. Public catalog and guide reads stay available. Concurrency and per-minute rate limits apply by identity. An HTTP 429 is a signal to reduce the rate or number of simultaneous requests.

## HTTP API

| Route | Answer |
|---|---|
| `POST /api/v1/<tool>` | the worker's JSON body plus an `info` object (below); fatal results are HTTP 200 with `{"user_error"}`, `{"internal_error"}` or `{"error", "error_type"?}`, as AXLE does |
| `GET /v1/environments` | the public catalog fields, only for environments whose image is present locally (every environment with the subprocess backend), in catalog order |
| `GET /v1/catalog` | the whole environment catalog with `available` (image present now) and `validated` (built and smoke-tested on this host before, from `logs/catalog-validation.tsv`) |
| `GET /v1/tools` | the contents of `tools.json`: every tool's inputs, outputs and examples (what the web interface and `docs/generate.py` are built from) |
| `GET /v1/status` | `status`, `up_since`, `executors`, `queue`, `capacity`, `stats` (from the request log), `cache`, `environments` (`warm`, `busy`, `starting`, `queued`, `image_present` per environment) |
| `GET /v1/docs/`, `pages.json`, `all.json`, `raw/<slug>.md`, `<slug>` | the markdown under `DOCS_DIR`; slug = path without `.md`, title = first `# ` heading |
| unknown tool | `404 {"detail": "Not found"}`; non-POST on `/api/v1/*` is `405` with `Allow: POST, OPTIONS` |
| bodies over `MAX_BODY_BYTES` (10 MB) | `413`; malformed JSON is `400` |

Every `/api/v1/` and `/v1/` response carries `Access-Control-Allow-Origin: *`, the allowed methods
and headers (`Authorization, Content-Type, X-Request-Source, X-Request-Id`) and `Access-Control-Max-Age: 86400`;
`OPTIONS` answers 204.

Single-file tools preserve LF or CRLF in the returned `content`. Lean uses LF internally for
diagnostics and source edits. In a file with mixed line endings, unchanged lines keep their original separators.
New lines use the surrounding convention.

The gateway validates `environment` (required, must be enabled), `timeout_seconds` (number,
0 < t ≤ cap, default 120) and the required inputs and types in `tools.json`, producing AXLE's
wording: `{"user_error": "invalid args: content: String expected"}`,
`{"user_error": "Unknown environment: X. Available environments: a, b"}`. Everything else is left
to the worker. Successful responses are cached by sha256 of the tool and the canonical JSON of the
arguments (without `timeout_seconds`); a hit is served with `info.cached_response = true`, a new
`request_id` and zero queue and execution times. The worker timings in the cached response describe
the original execution. Fatal results are never cached.

`info`: `request_id`, `environment`, `total_request_time_ms`, `queue_time_ms`,
`execution_time_ms`, `cached_response`, `_executor_commit_sha` (the repo's HEAD, or null),
`_executor_docker_image_id` (the environment's local image id, or null), `environment_pool_size`
(the configured warm count).

The worker's `timings.total_ms` includes formatting Lean diagnostics. The gateway reports queue,
execution and request times separately in `info`.

## Comparator verification (extension)

`verify_proof` accepts `use_comparator: true` to check the proof independently on the gateway
host. The gateway copies the harness template, writes the statement and candidate into separate
modules, and runs Comparator in a transient systemd user unit. Templates pinned to a Lean
release from 4.35 onwards use `lake comparator --config config.json` with bubblewrap and a
read-only mount of the prebuilt packages. Older templates use the standalone Comparator and
lean4export with landrun. [Standalone Comparator](https://github.com/leanprover/comparator)

The worker reports the statement's theorems and definition holes privately to the gateway.
The API returns `comparator: {okay, verdict, report}` and `timings.comparator_ms` when Comparator
runs. A rejection or execution failure sets `okay: false` and adds a tool error. Requests in
other Engine environments return an `unavailable` Comparator verdict.
Macro-scoped theorem and definition obligations require separate names for the challenge and
solution. The bundled Comparator reports an `error` verdict for these obligations before starting
the comparison.

`COMPARATOR_ROOT` defaults to `~/eureka`, and `COMPARATOR_TEMPLATE` and `COMPARATOR_PACKAGES`
default to `examples/simple` and `pool-packages-tapis` under that root. Use
`COMPARATOR_ENVIRONMENT` to set the matching Engine environment. It defaults to the template's
Lean release for the bundled Comparator and `lean-4.33.0` for the standalone one.
`COMPARATOR_TIMEOUT` controls the maximum runtime in seconds.

For a checkout prepared with the [stable Harness setup](https://github.com/by-eureka/eureka/tree/main#quick-start),
set these paths in `gateway.env` before starting the gateway.

```sh
COMPARATOR_ROOT="$HOME/eureka-stable"
COMPARATOR_PACKAGES="$COMPARATOR_ROOT/lean-packages-stable"
```

If you set `COMPARATOR_TEMPLATE` or `COMPARATOR_ENVIRONMENT` explicitly, match them to
the toolchain in that checkout's `examples/simple/lean-toolchain`.

## Worker protocol

With `ignore_imports=false`, the worker starts a disposable process using the Lean runtime resolved at warm startup. It loads the submitted files’ headers before elaborating their bodies. A missing module appears in the Lean diagnostics. The process exits when the request finishes, reaches its deadline, or loses its parent. The deadline covers initialization, including runtime discovery when the strict worker is launched directly. Its reply uses a private temporary file so subprocess output streams cannot delay the result. Requests using the default import policy use the preloaded environment. If the submitted imports differ in order or modifiers, the worker returns the configured header with the processed source.

A worker is a process reading request lines from stdin and writing response lines to stdout;
stderr is log output, relayed to the gateway log with a `[eureka-<env>-<id>]` prefix. The docker
backend runs

```
docker run --rm -i --init --network none --read-only --tmpfs /tmp:size=1g --memory 16g --memory-swap 16g
           --cpus 2 --pids-limit 512 --cap-drop ALL --security-opt no-new-privileges --user 1000:1000
           --name eureka-<env>-<shortid> --label eureka-engine.worker=1
           --label "eureka-engine.checkout=<resolved checkout path>" <image>
```

and the image's entrypoint is the worker; the subprocess backend runs `WORKER_COMMAND` with
`EUREKA_ENVIRONMENT` set.

`scripts/stop.sh` uses the checkout label to clean up workers left by that checkout. A clean
gateway shutdown still reaps its own workers started before this label was introduced.

1. The worker loads the header configured by `ENGINE_IMPORTS` or `--imports`, then prints `{"event": "ready", "environment": "...", "imports": [...], "import_ms": N}`. The header accepts Lean imports, `module`, `prelude`, and comments. Lean applies the configured module mode and import visibility when the worker reuses this environment. An invalid header or a missing module writes a diagnostic to stderr and exits before the worker reads any requests.
   Nothing is sent before that line; `WORKER_START_TIMEOUT` bounds the wait.
2. Each request is one line: `{"id": "<uuid>", "tool": "check", "args": {...}}`. `args` is the
   request body minus `environment`, with `timeout_seconds` always present (the worker's
   cooperative budget). The frontend checks the budget before and after commands. Diagnostic
   formatting checks it between messages, and the worker checks it again after encoding the response.
   A positive budget below one millisecond returns `LeanTimeout` before the worker dispatches the request.
   A request ends with a newline. If stdin closes mid-line, the warm worker discards that request
   and the strict-import child exits before Lean runtime discovery.
3. The response is one line: `{"id": "<uuid>", "result": {...}}`, where `result` is the response
   body or a fatal envelope. The ready and response lines must end in a newline within 64 MiB.
   The warm worker also requires the newline in the strict-import child's private reply.

What the gateway does when things go wrong:

| Event | Response | Worker |
|---|---|---|
| request transfer and response exceed `timeout_seconds` + grace | `{"error": "lean worker timeout after Ns", "error_type": "LeanTimeout"}` | `docker kill` |
| exit 137 or `.State.OOMKilled` | `{"error": "signal: killed (memory limit exceeded)", "error_type": "LeanResourceExceeded"}` | gone; not retried |
| any other exit, or a line that is not `{"id": <ours>, "result": {...}}` | retried on a fresh worker, then `{"error": "All executors failed after N attempt(s)"}` | killed, never reused |
| no worker ready within `QUEUE_TIMEOUT` (600 s) | `{"error": "No executor became available for <env> within Ns"}` | |

When stdout closes, the gateway waits up to one second for an exit code, within the remaining
startup or request budget. If the process is still running, the gateway retires it and retries.

After every request the worker is recycled (`RECYCLE_WORKERS=always`): killed, and a fresh one
started in the background so the warm count is restored. With `RECYCLE_WORKERS=never`, the warm
worker reuses one deadline watcher and releases each request's deadline before replying. Each environment keeps
`max(warm, queued requests)` workers idle or starting, up to `MAX_WORKERS_PER_ENV`; requests
queue FIFO when all workers are busy.

`fake_worker.py` implements the protocol for tests and development. Hooks in `content`
(`-- fake: sleep 5`, `crash`, `oom`, `garbage`, `user_error`, `internal_error`, `lean_error MSG`)
provoke each failure path; see its docstring.

## Run history (workbench)

Besides the local request log, every request made by a signed-in user (web, Supabase token) or
with an API key is recorded for that account in Supabase's `engine_runs` table (`gateway/runs.py`),
with the arguments and the response body. Each has a 256 KiB limit in its serialized JSON form. When a body exceeds it, `truncated` is true. A shortened string includes its remaining character count. A summarized object or array reports its original size in bytes.
The workbench at `/app/` reads it through row-level security; the gateway writes with the service
key from a background thread, so recording never delays a response. Anonymous requests are not
recorded there. [Workbench schema](https://github.com/by-eureka/eureka-web/blob/main/schema-workbench.sql)

## Request log

Every tool request is a row in `DATA_DIR/requests.sqlite` (`requests`: id, time, tool,
environment, identity, status, error_type, okay, queue_ms, exec_ms, total_ms, content_bytes).
`identity` is `key:<id>`, `user:<id>`, `admin` or `anon:<ip>`. `/v1/status` aggregates it into
`stats.by_tool`; `verify_proof` also gets `okay_proof_count` and `verification_error_count`.

## Files

| File | What it is |
|---|---|
| `server.py` | routes, validation, the `info` block, access log, graceful shutdown |
| `pool.py` | workers (docker or subprocess), per-environment pools, retries, timeouts |
| `auth.py` | admin token, API keys, user JWTs, per-identity concurrency |
| `config.py` | settings from the environment; the environment and tool catalogs |
| `cache.py`, `store.py`, `docs.py` | LRU response cache; SQLite request log; `/v1/docs` pages |
| `fake_worker.py`, `environments_test.json` | the test worker and its one-environment catalog |
| `tools.json` | the 16 tools: inputs (validation), outputs and examples (documentation) |
