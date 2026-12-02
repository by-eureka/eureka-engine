# Python API

Eureka Engine speaks AXLE's protocol, so the official client is the Python API:

```bash
pip install axiom-axle
export AXLE_API_URL=https://by-eureka.org
# Set AXLE_API_KEY to the key from your Eureka account.
```

```python
import asyncio
from axle import AxleClient

async def main():
    async with AxleClient() as client:
        result = await client.check(content="import Mathlib\ndef x := 1", environment="lean-4.33.0")
        print(f"Compiles: {result.okay}")
        print(f"Valid proof: {result.okay and not result.failed_declarations}")

asyncio.run(main())
```

For hosted access, first [create an API key](configuration.md#authentication). To reproduce a project, choose its [environment](../environments/index.md) explicitly.

Every tool has a method with the parameters listed on its page (`verify_proof`, `check`,
`extract_decls`, `extract_theorems`, `extract_proof_states`, `rename`, `theorem2lemma`,
`theorem2sorry`, `merge`, `simplify_theorems`, `repair_proofs`, `have2lemma`, `have2sorry`,
`sorry2lemma`, `disprove`, `normalize`), plus `environments()` and `get_latest_environment()`.
Pass options the client does not know (such as `use_comparator`) through `client.run_one("verify_proof", {...})`.

## Error Handling

| Exception | HTTP Status | Cause |
|-----------|-------------|-------|
| `AxleIsUnavailable` | 503 / connection error | Server unreachable; retried automatically |
| `AxleRateLimitedError` | 429 | Over the concurrency limit; retried automatically |
| `AxleInvalidArgument` | 400 or `user_error` body | Bad request: fix the arguments |
| `AxleNotFoundError` | 404 | Unknown tool |
| `AxleInternalError` | 500 or `internal_error` body | A bug in the engine; please report it |
| `AxleRuntimeError` | `error` body | The request reached a worker but failed (crash, all attempts exhausted) |
| `LeanResourceExceeded` | `error` + `error_type` | The worker hit its memory limit |
| `LeanTimeout` | `error` + `error_type` | The worker exceeded `timeout_seconds` |

Responses carry an `info` object with `request_id`, `environment`, `total_request_time_ms`,
`queue_time_ms`, `execution_time_ms` and `cached_response`.
