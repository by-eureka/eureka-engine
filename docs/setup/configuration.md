# Configuration

## Choose your gateway

Set `AXLE_API_URL` to the base address of the server that should receive your proofs. The curl, CLI and Python examples use this setting. Give `AXLE_API_KEY` a credential for that same server.

| Where your proof should run | Shell setting | Where the credential comes from |
| --- | --- | --- |
| Your own computer with Docker workers | `export AXLE_API_URL=http://127.0.0.1:8420` | The local token created in the [self-hosting guide](installation.md#check-your-deployment) |
| Your team's deployment | Set `AXLE_API_URL` to the HTTPS URL from your operator | Your operator or identity provider |
| Eureka's hosted service | `export AXLE_API_URL=https://by-eureka.org` | The [hosted API keys page](https://by-eureka.org/app/api) |

The base address ends at the hostname or port. For example, the curl commands append `/api/v1/check` themselves. When switching gateways, change both variables before sending source code.

## Authentication

**Eureka handles the hosted browser session for you.** You never need to generate or copy a Supabase or Tapis session token. Scripts use an API key, and a self-hosted gateway can issue its own local credential.

### Hosted workbench

Choose **Sign in with TACC** and complete the sign-in in your browser. When you return, open the workbench and run your proof. The browser handles the session token automatically. You can read the docs and the hosted environment catalog before signing in. [Sign in](https://by-eureka.org/app/signin) · [Open the workbench](https://by-eureka.org/app/)

### Create an API key for hosted scripts

1. Sign in with your TACC account and open [API keys](https://by-eureka.org/app/api).
2. Choose **Create key**. Copy the full `ek_…` value under **Your new key** while it is visible.
3. For CI, put it in a secret named `AXLE_API_KEY`. For a local Bash or Zsh shell, run the block below. Paste the key when the terminal waits for input and press Enter. Your input stays hidden.

```bash
export AXLE_API_URL=https://by-eureka.org
export AXLE_API_KEY
read -rs AXLE_API_KEY
```

Run the [first proof request](quickstart.md#send-the-same-proof-over-http) in that shell. It sends the key as `Authorization: Bearer $AXLE_API_KEY`. If you lose the key, create a replacement and revoke the old one on the same API keys page. A hosted HTTP 401 means the request needs a recognized credential. For a hosted HTTP 403, sign in with TACC and use a key from that account.

### Your own Docker installation

A [standalone worker](docker.md) reads proofs from stdin and needs no Eureka credential. Docker Hub may ask you to sign in to pull a private image. For a [self-hosted HTTP gateway](installation.md#check-your-deployment), the setup helper creates `admin.token` on your machine. Use that local token for your first client. You can run this setup without a TACC account or a Supabase project. If your team adds single sign-on, use the credential your operator provides. [Use your own authentication](installation.md#use-your-own-authentication)

## Client settings

| Variable | When to set it |
| --- | --- |
| `AXLE_API_URL` | Set to `https://by-eureka.org` for the hosted API or to your own gateway URL. |
| `AXLE_API_KEY` | The bearer credential for the selected gateway. |
| `AXLE_TIMEOUT_SECONDS` | Base wait time for the AXLE client, 1800 seconds by default. The client adds any explicit `timeout_seconds` for the call. |
| `AXLE_MAX_CONCURRENCY` | Limit simultaneous calls from one client. The client default is 20. |

## Lean environments

Each tool request includes an `environment` ID. Match your compiler, Mathlib revision, and library imports using the [version directory](../environments/index.md). To see which images a deployment can run now, ask its gateway:

```bash
curl -fsS "$AXLE_API_URL/v1/environments" | jq -r '.[].name'
```

The full [deployment catalog](https://by-eureka.org/v1/catalog) also includes environments without a resident image. A release in the documentation can still be used locally with the pinned Docker image.

## Request limits

The gateway's default worker timeout is 120 seconds. Authenticated clients can request up to 900 seconds with `timeout_seconds` under the default configuration. Worker containers default to 16 GB of memory and run without network access. The default maximum HTTP request body is 10 MB.

HTTP 429 means you hit an active-request or request-rate limit. Reduce parallelism and retry with backoff. Check `info.queue_time_ms` and `info.execution_time_ms` to distinguish waiting for a worker from elaborating Lean. [Troubleshooting](troubleshooting.md)
