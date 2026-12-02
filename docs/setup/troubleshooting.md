# Troubleshoot a request

Start with the HTTP status and the response body. The gateway can return HTTP 200 with a rejected proof or an invalid tool argument. If Lean points to a line of source, go straight to [Find the failing line in a proof](../guides/debug-a-proof.md).

## The request did not reach a tool

| What you see | What to check |
| --- | --- |
| HTTP 400, `Invalid JSON body` | Send one JSON object. When reading a Lean file, `jq --rawfile` handles quotes and newlines. See the [two-file example](../guides/verify-a-proof.md#give-engine-both-files). |
| HTTP 401 | Sign in again in the workbench, or check that the script sends your key in the `Authorization: Bearer` header. [Hosted authentication](configuration.md#authentication) |
| HTTP 403 | The account is recognized but lacks the required TACC link. Sign in with TACC and use a key from that account. |
| HTTP 404 or 405 | Read catalogs with `GET /v1/environments` and `GET /v1/tools`. Run a tool with `POST /api/v1/<tool>`, using its exact name, such as `verify_proof`. |
| HTTP 413 | The JSON body exceeds the gateway's configured limit. The default is 10 MB. Send only the files required to check the statement. |
| HTTP 429 | The account has too many simultaneous calls or has reached its request-rate limit. Reduce concurrency and space out retries. [Client settings](configuration.md#client-settings) |

## Engine returned a JSON error

| Field in the body | Next step |
| --- | --- |
| `user_error` with `Unknown environment` | Read the available IDs below. Send the complete ID, including any `lean-` prefix. |
| Another `user_error` | Read the named parameter and its expected type in the [tool reference](../tools/index.md). Keep the Lean source unchanged while fixing the request. |
| `error_type: LeanTimeout` | The worker ran out of execution time. Check the timing guidance below. |
| `error_type: LeanResourceExceeded` | The worker hit its memory limit. Reduce the input or isolate the expensive declaration together with its dependencies. |
| `error` with `No executor became available` | The request waited for a worker. Reduce competing requests for the same environment and retry when one is free. |
| `error` with `All executors failed`, or `internal_error` | Keep `info.request_id` if present, along with the tool, environment and smallest input that reproduces the failure. The operator can use these to inspect the gateway and worker logs. |

Find the environments a gateway can run now:

```bash
curl -fsS https://by-eureka.org/v1/environments | jq -r '.[].name'
```

The [version directory](../environments/index.md) describes each release and its local image. If Docker Hub denies a pull, sign in with a Docker Hub account that has read access to `debganguly/eureka-engine`. [Run a worker locally](docker.md)

## The request is slow or the connection closed

Read `info` on a completed request. `queue_time_ms` covers waiting for an available worker, which can include loading a library on a new worker. `execution_time_ms` covers work dispatched to the worker. When `cached_response` is true, the gateway served a prior result and both measurements are zero.

If execution dominates, isolate the slow declaration. You can raise `timeout_seconds` within the gateway's configured limit. If queue time dominates, issuing more copies of the same request can add to the wait. [Request limits](configuration.md#request-limits)

A proxy may close the HTTP connection before the worker finishes. On the hosted service, check [your run history](https://by-eureka.org/app/runs) before resubmitting. To correlate a run across a disconnect, create a UUID before sending the request and pass it as `X-Request-Id`. A completed gateway response echoes it in `info.request_id`. The ID tracks a submission and does not deduplicate retries. [Cloudflare's guide to HTTP 524](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/)

## Lean returned a verdict

If the response has `lean_messages` or `tool_messages`, the worker processed the source. To interpret an incomplete proof, a changed statement or a transformation result, see [Read a tool result](../tools/troubleshooting.md).
