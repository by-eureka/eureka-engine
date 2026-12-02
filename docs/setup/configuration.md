# Configuration

## Authentication

Read the [environment catalog](https://by-eureka.org/v1/environments) and documentation without signing in. To run a tool on the hosted service, [sign in with TACC](https://by-eureka.org/app/signin). The workbench sends your session automatically. For curl, the CLI, or Python, create a key on the [API keys page](https://by-eureka.org/app/api). Copy it when it is shown and store it as the environment variable `AXLE_API_KEY`. Revoke a key on the same page.

Send the key as `Authorization: Bearer $AXLE_API_KEY`. HTTP 401 means the gateway did not recognize a signed-in identity. HTTP 403 means the identity lacks the required TACC link. Docker Hub controls access to [private worker images](docker.md) separately. If you operate a gateway, see [Use your own authentication](installation.md#use-your-own-authentication).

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
curl -fsS https://by-eureka.org/v1/environments | jq -r '.[].name'
```

The full [deployment catalog](https://by-eureka.org/v1/catalog) also includes environments without a resident image. A release in the documentation can still be used locally with the pinned Docker image.

## Request limits

The gateway's default worker timeout is 120 seconds. Authenticated clients can request up to 900 seconds with `timeout_seconds` under the default configuration. Worker containers default to 16 GB of memory and run without network access. The default maximum HTTP request body is 10 MB.

HTTP 429 means you hit an active-request or request-rate limit. Reduce parallelism and retry with backoff. Check `info.queue_time_ms` and `info.execution_time_ms` to distinguish waiting for a worker from elaborating Lean. [Troubleshooting](troubleshooting.md)
