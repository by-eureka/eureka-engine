# Self-host Eureka Engine with Docker workers

Run your own HTTP API for Lean proofs. A Python gateway listens on your machine and launches a Docker worker with the compiler and libraries you choose. Your clients send proofs to that gateway. It also serves a copy of this documentation at `/v1/docs/`. For a single file that you prefer to check directly over stdin, use [Run locally with Docker](docker.md).

## Prepare your first environment

Start from an Engine source checkout on the machine that will serve requests. You need Python 3.12, Git and a running Docker daemon. The account that runs the gateway needs access to that daemon. Sign in to Docker Hub with an account that can pull the private Engine worker repository. For a local compiler available to anyone, see [public Lean Beam images](../guides/lean-beam.md).

```bash
docker login
```

Run the following from the checkout root. The helper pulls the immutable Lean 4.35.0 image, writes a catalog containing that environment, and creates a random bearer token in your state directory. Save that directory across restarts. Rerunning the helper keeps the existing token.

```bash
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/eureka-engine"
python3 docs/examples/prepare_self_host.py --state-dir "$STATE" lean-4.35.0
```

To serve more versions, pass the **full list** of [environment IDs](../environments/index.md) you want, for example `lean-4.35.0 lean-4.28.0 cslib`. The helper replaces the catalog after every selected image has been pulled. Restart the gateway to load the new list. Workers start on the first request for each environment.

## Host the gateway

In the same terminal, start the gateway in the foreground. This configuration listens on loopback, allows one worker per environment, and requires your local bearer token for proof requests on a fresh checkout.

```bash
HOST=127.0.0.1 PORT=8420 \
  ENVIRONMENTS_FILE="$STATE/environments.json" DATA_DIR="$STATE/data" \
  ADMIN_TOKEN_FILE="$STATE/admin.token" REQUIRE_TACC=1 \
  MAX_WORKERS_PER_ENV=1 WORKER_DOCKER_ARGS="--pull=never" \
  python3 -m gateway.server
```

On Apple Silicon, when all selected images are AMD64-only, add `--platform=linux/amd64` inside `WORKER_DOCKER_ARGS` so Docker Desktop runs those workers through emulation. The [Docker guide](docker.md#run-on-macos) explains how to inspect a release. Each running worker defaults to a 16 GB memory limit and two CPUs. Account for concurrency across environments when sizing the Docker host.

## Check your deployment

In a second terminal on the same machine, set the client URL and credential. These settings also apply to the [CLI](cli-reference.md), [Python client](python-api.md), and the HTTP examples throughout this guide. The commands below use curl and jq.

```bash
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/eureka-engine"
export AXLE_API_URL=http://127.0.0.1:8420
export AXLE_API_KEY="$(cat "$STATE/admin.token")"
curl -fsS "$AXLE_API_URL/v1/environments" | jq -r '.[].name'
```

For the single-environment setup, the catalog prints `lean-4.35.0`. Send a proof to confirm the gateway can start its worker and read its reply.

```bash
curl --fail-with-body -sS "$AXLE_API_URL/api/v1/check" \
  -H "Authorization: Bearer $AXLE_API_KEY" -H 'Content-Type: application/json' \
  -d '{"environment":"lean-4.35.0","content":"import Mathlib\ntheorem local_check (n : Nat) : n + 0 = n := by simp"}' |
  jq '{okay, failed_declarations, environment: .info.environment}'
```

```json
{"okay":true,"failed_declarations":[],"environment":"lean-4.35.0"}
```

Omitting the authorization header on this POST should return HTTP 401. Catalog, status and documentation GET requests are readable on this loopback address. Open `http://127.0.0.1:8420/v1/docs/` to browse the docs bundled with your checkout. The browser workbench on by-eureka.org uses the hosted service.

## Use your own authentication

For a single trusted automation client, the setup helper creates the credential for you. Store it in the client's secret store. The `REQUIRE_TACC=1` setting tells the gateway to reject anonymous proof requests. The local admin token satisfies that check, so this setup works without a TACC account, Tapis, or Supabase. The gateway exempts the admin credential from per-user limits. To rotate it, replace the contents of `admin.token` with a new random secret, keep its file permissions private, restart the gateway, and update the client.

For teammates, put an HTTPS reverse proxy in front of the loopback gateway and have it authenticate users with your identity provider. Have the proxy set the upstream authorization header to the gateway token after authentication. Keep the token on the proxy and allow access to the upstream port only from the proxy. Protect the catalog and docs there too if they should be private. In this setup the gateway sees one service credential. Apply per-user limits and record user identities at the proxy. [Client credentials and hosted sign-in](configuration.md#authentication)

## Restart and troubleshoot

Press Ctrl+C in the gateway terminal for a graceful shutdown. Restart from the same checkout with the same state directory and settings. The SQLite database at `$STATE/data/requests.sqlite` retains request statistics across restarts. The response cache lives in memory. With the gateway stopped, back up the state directory, including the token, under the same access controls.

| What you see | Where to look |
| --- | --- |
| Docker Hub denies the pull | Check the signed-in Docker account's read access to `debganguly/eureka-engine`. |
| The catalog is empty or the environment is missing | Check the gateway's `ENVIRONMENTS_FILE`. As its OS user, run `docker image inspect` on the digest in that catalog. Both the pull helper and the gateway must use the same Docker daemon. |
| The catalog loads, but a proof fails | Inspect the HTTP response and gateway terminal. Check the worker platform and Docker's memory allocation. The first request also loads the library. [Troubleshoot a request](troubleshooting.md) |
| Requests fail after moving the client to another computer | Loopback refers to the client's own computer. Use the HTTPS URL of your deployment and a credential accepted by its proxy. |

To read the queue, capacity and persisted request counts, query your gateway's `/v1/status`. For the next proof, try [verifying a candidate against the original statement](../guides/verify-a-proof.md).
