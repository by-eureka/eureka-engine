# Python API

Use `AxleClient` to send Lean files to the hosted API or to your own Docker-backed gateway. Install the client in a Python environment, then [set the URL and credential for your gateway](configuration.md#choose-your-gateway).

```bash
pip install axiom-axle
```

```python
import asyncio
import os
from axle import AxleClient

async def main():
    async with AxleClient(url=os.environ["AXLE_API_URL"]) as client:
        result = await client.check(
            environment="lean-4.35.0",
            content="import Mathlib\ntheorem eureka_add_zero (n : Nat) : n + 0 = n := by simp",
        )
        print(result.okay, result.failed_declarations)

asyncio.run(main())
```

The example prints `True []`. Replacing `by simp` with `by sorry` produces `True ['eureka_add_zero']`. For a fixed problem, send the original statement and the candidate to [verify_proof](../guides/verify-a-proof.md). Choose your project's [environment](../environments/index.md) explicitly.

Each [tool reference](../tools/index.md) includes an executable Python example. Use `await client.environments()` to list the gateway's environments. For gateway-specific parameters such as `use_comparator`, `await client.run_one("verify_proof", request)` accepts the same dictionary you would send over HTTP and returns a dictionary.

## Error Handling

An invalid Lean proof returns a result that you can inspect. A request that fails before producing a tool result raises an exception. These names are exported by `axle` in the tested client version, 1.9.1.

| Exception | HTTP Status | Cause |
|-----------|-------------|-------|
| `AxleIsUnavailable` | 503 / connection error | Server unreachable; retried automatically |
| `AxleRateLimitedError` | 429 | Over the concurrency limit; retried automatically |
| `AxleInvalidArgument` | 400 or `user_error` body | Read the message for the missing or invalid argument. A hosted HTTP 401 also uses this exception in AXLE 1.9.1. |
| `AxleForbiddenError` | 403 | Sign in with a TACC-linked account and check which account issued the key. |
| `AxleNotFoundError` | 404 | Unknown tool |
| `AxleInternalError` | 500 or `internal_error` body | Record the error and environment for the operator. |
| `AxleRuntimeError` | `error` body without a recognized `error_type` | Read the message for an unavailable worker, gateway shutdown, or failed worker attempts. |
| `LeanResourceExceeded` | `error` + `error_type` | The worker hit its memory limit |
| `LeanTimeout` | `error` + `error_type` | The worker exceeded `timeout_seconds` |

Omitting `timeout_seconds` or sending `null` uses the gateway default. If a requested Comparator check is unavailable or encounters an execution error, retrying the request runs the check again.

Gateway results include `info` with `request_id`, `environment`, `total_request_time_ms`, `queue_time_ms`, `execution_time_ms` and `cached_response`. For a slow call or a dropped connection, see [Troubleshoot a request](troubleshooting.md#the-request-is-slow-or-the-connection-closed).
