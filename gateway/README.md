# Gateway

The HTTP front of Eureka Engine: an AXLE-compatible API (`POST /api/v1/<tool>`) in front of
pools of Lean workers running in Docker. Python 3.12 standard library only.

```
client (axle, curl) ── POST /api/v1/check ──> gateway/server.py ── stdin/stdout ──> docker run eureka-engine/<env>
                                                 │  validate, auth, cache, log            (one worker, one request)
                                                 └─ pool.py keeps `warm` workers per environment
```

## Running

```bash
scripts/start.sh                      # nohup python3 -m gateway.server; log in logs/gateway.log, pid in logs/gateway.pid
scripts/stop.sh                       # SIGTERM, then docker kill any worker containers left behind (by label)
python3 -m gateway.server             # in the foreground, from the repo root
python3 -m unittest tests.test_gateway -v
```

Without Docker, or while the worker image is still being built, run against the fake worker:

```bash
WORKER_BACKEND=subprocess ENVIRONMENTS_FILE=gateway/environments_test.json python3 -m gateway.server
curl -s -X POST localhost:8420/api/v1/check -d '{"content": "theorem t : 1 = 1 := rfl", "environment": "lean-4.33.0"}'
```

The official client needs nothing but the URL: `AXLE_API_URL=http://127.0.0.1:8420 axle environments`.

`tests/smoke.sh [BASE_URL] [environment]` sends a request per tool family to a running gateway
and checks the answers; `python3 -m unittest tests.test_worker` exercises the Lean worker directly.

## Configuration

Every setting is an environment variable with a working default; `scripts/start.sh` exports
`gateway.env` from the repo root if it exists. The full list, with defaults, is the docstring of
[`config.py`](config.py). The ones that matter most:

| Setting | Default | Meaning |
|---|---|---|
| `HOST`, `PORT` | `127.0.0.1`, `8420` | listen address; set `TRUST_PROXY=1` behind Caddy or Cloudflare |
| `ENVIRONMENTS_FILE` | `environments.json` | the environment catalog (`image`, `warm` and `mathlib_rev` are private fields) |
| `WORKER_BACKEND` | `docker` | `docker` runs each environment's image; `subprocess` runs `WORKER_COMMAND` (`{env}` is the environment name) |
| `WARM_WORKERS` | from the catalog | overrides, e.g. `lean-4.33.0=2,cslib=0` |
| `MAX_WORKERS_PER_ENV` | `8` | busy + idle + starting workers per environment |
| `RECYCLE_WORKERS` | `always` | a worker serves one request and is replaced; `never` reuses it |
| `WORKER_MEMORY`, `WORKER_CPUS`, `WORKER_TMPFS_SIZE`, `WORKER_PIDS_LIMIT`, `WORKER_USER`, `WORKER_DOCKER_ARGS` | `16g`, `2`, `1g`, `512`, `1000:1000`, none | container limits |
| `WORKER_START_TIMEOUT` | `300` | seconds for a worker to load its imports and print the ready line |
| `DEFAULT_TIMEOUT`, `MAX_TIMEOUT`, `TIMEOUT_GRACE_SECONDS` | `120`, `900`, `10` | `timeout_seconds` default and cap; the worker is killed at timeout + grace |
| `MAX_ATTEMPTS` | `3` | fresh workers tried when one crashes mid-request |
| `CACHE_SIZE` | `2000` | successful responses kept in memory |
| `DATA_DIR`, `DOCS_DIR` | `gateway/data`, `docs` | the request log database; the markdown served under `/v1/docs` |

Secrets live in `gateway/.secrets/` (never committed): `supabase-service.key` and `admin.token`,
both optional.

## Authentication and limits

`Authorization: Bearer <token>` is optional. A token is, in this order:

1. **the admin token** (`ADMIN_TOKEN_FILE`): no concurrency limit, `timeout_seconds` up to `ADMIN_MAX_TIMEOUT` (3600);
2. **an API key**: its sha256 hex is looked up in the Supabase table `engine_api_keys`
   (`id, user_id, key_hash, label, created_at, last_used_at, revoked`) with the service key in
   `SUPABASE_SERVICE_KEY_FILE`. Without that file API keys are not recognised and the gateway still
   runs. `last_used_at` is updated at most once a minute per key;
3. **a Supabase user JWT** (starts with `eyJ`): validated with `GET /auth/v1/user` and the
   publishable key (`SUPABASE_ANON_KEY`);
4. otherwise **anonymous**, identified by client IP.

Lookups are cached for 60 s. Anonymous clients may have `ANON_CONCURRENCY` (10) requests in flight
per IP, authenticated ones `AUTH_CONCURRENCY` (20) per key or user; beyond that the gateway answers
`429 {"detail": "Too many active requests"}`.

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
and headers (`Authorization, Content-Type, X-Request-Source`) and `Access-Control-Max-Age: 86400`;
`OPTIONS` answers 204.

The gateway validates `environment` (required, must be enabled), `timeout_seconds` (number,
0 < t ≤ cap, default 120) and the required inputs and types in `tools.json`, producing AXLE's
wording: `{"user_error": "invalid args: content: String expected"}`,
`{"user_error": "Unknown environment: X. Available environments: a, b"}`. Everything else is left
to the worker. Successful responses are cached by sha256 of the tool and the canonical JSON of the
arguments (without `timeout_seconds`); a hit is served with `info.cached_response = true`, a new
`request_id` and zero timings. Fatal results are never cached.

`info`: `request_id`, `environment`, `total_request_time_ms`, `queue_time_ms`,
`execution_time_ms`, `cached_response`, `_executor_commit_sha` (the repo's HEAD, or null),
`_executor_docker_image_id` (the environment's local image id, or null), `environment_pool_size`
(the configured warm count).

## Comparator verification (extension)

`verify_proof` accepts `use_comparator: true`. After the worker's elaborator-level check passes,
the gateway judges the proof again with Lean FRO's [Comparator](https://github.com/leanprover/comparator)
on the host (`gateway/comparator.py`): a fresh copy of the harness's problem template gets the
statement as `Challenge.lean` and the candidate as `Solution.lean`, the prebuilt packages are
linked in, and `lake env comparator config.json` runs as a transient systemd user unit (landrun
sandboxes inside), as the harness does. The worker lists the statement's theorems and sorried
definitions in a private `_formal_declarations` field, which the gateway removes. The verdict is
returned as `comparator: {okay, verdict, report}`; a rejection or failure also sets `okay: false`
and adds a `tool_messages` error, and `timings.comparator_ms` records the cost (tens of seconds).
Comparator is only run for the environment whose toolchain matches the host's Comparator build
(`COMPARATOR_ENVIRONMENT`, default `lean-4.33.0`); elsewhere the field says `unavailable`.
Settings: `COMPARATOR_ROOT` (default `~/eureka`), `COMPARATOR_PACKAGES`, `COMPARATOR_TEMPLATE`,
`COMPARATOR_TIMEOUT`.

## Worker protocol

A worker is a process reading request lines from stdin and writing response lines to stdout;
stderr is log output, relayed to the gateway log with a `[eureka-<env>-<id>]` prefix. The docker
backend runs

```
docker run --rm -i --init --network none --read-only --tmpfs /tmp:size=1g --memory 16g --memory-swap 16g
           --cpus 2 --pids-limit 512 --cap-drop ALL --security-opt no-new-privileges --user 1000:1000
           --name eureka-<env>-<shortid> --label eureka-engine.worker=1 <image>
```

and the image's entrypoint is the worker; the subprocess backend runs `WORKER_COMMAND` with
`EUREKA_ENVIRONMENT` set.

1. On start-up the worker prints `{"event": "ready", "environment": "...", "imports": [...], "import_ms": N}`.
   Nothing is sent before that line; `WORKER_START_TIMEOUT` bounds the wait.
2. Each request is one line: `{"id": "<uuid>", "tool": "check", "args": {...}}`. `args` is the
   request body minus `environment`, with `timeout_seconds` always present (the worker's
   cooperative budget).
3. The response is one line: `{"id": "<uuid>", "result": {...}}`, where `result` is the response
   body or a fatal envelope. Lines may be tens of megabytes.

What the gateway does when things go wrong:

| Event | Response | Worker |
|---|---|---|
| no response within `timeout_seconds` + grace | `{"error": "lean worker timeout after Ns", "error_type": "LeanTimeout"}` | `docker kill` |
| exit 137 or `.State.OOMKilled` | `{"error": "signal: killed (memory limit exceeded)", "error_type": "LeanResourceExceeded"}` | gone; not retried |
| any other exit, or a line that is not `{"id": <ours>, "result": {...}}` | retried on a fresh worker, then `{"error": "All executors failed after N attempt(s)"}` | killed, never reused |
| no worker ready within `QUEUE_TIMEOUT` (600 s) | `{"error": "No executor became available for <env> within Ns"}` | |

After every request the worker is recycled (`RECYCLE_WORKERS=always`): killed, and a fresh one
started in the background so the warm count is restored. Each environment keeps
`max(warm, queued requests)` workers idle or starting, up to `MAX_WORKERS_PER_ENV`; requests
queue FIFO when all workers are busy.

`fake_worker.py` implements the protocol for tests and development. Hooks in `content`
(`-- fake: sleep 5`, `crash`, `oom`, `garbage`, `user_error`, `internal_error`, `lean_error MSG`)
provoke each failure path; see its docstring.

## Run history (workbench)

Besides the local request log, every request made by a signed-in user (web, Supabase token) or
with an API key is recorded for that account in Supabase's `engine_runs` table (`gateway/runs.py`),
with the arguments and the response body (fields over 256 KB are cut down and `truncated` set).
The workbench at `/app/` reads it through row-level security; the gateway writes with the service
key from a background thread, so recording never delays a response. Anonymous requests are not
recorded there. Schema: `~/eureka-web/schema-workbench.sql`.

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
