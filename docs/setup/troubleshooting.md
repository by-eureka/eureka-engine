# Service Troubleshooting

### "All executors failed after N attempt(s)"

The worker crashed while handling the request, most likely out of memory, and fresh workers
failed the same way. Simplify the input or split it; very large files, deeply nested
expressions and tactics that build huge proof terms are the usual causes.

### "lean worker timeout after Ns" (`LeanTimeout`)

The request exceeded `timeout_seconds` (default 120, maximum 900). Raise it, or make the
input cheaper: use the default header, set `reparse=false` on transformation tools, restrict
work with `names`/`indices`, or `permitted_sorries` on `verify_proof`.

### HTTP 429 "Too many active requests"

You are over the concurrency limit (10 anonymous, 20 with an API key or sign-in). The
official client retries with backoff. Create an API key on the tools page to raise the limit.

### Slow requests

Every environment keeps warm workers with Mathlib already imported, so a request normally
runs in well under a second plus the Lean work itself. When all warm workers of an
environment are busy, the request waits for one to come back (`queue_time_ms` in `info`);
new workers start in the background (a few seconds each). The first request after the
gateway starts, or for a rarely used environment, pays that start-up.

### Cloudflare error 524 or a dropped connection after 100 seconds

by-eureka.org is served through a Cloudflare tunnel, which cuts off responses that take more
than 100 seconds. A single Lean request rarely needs that long, but a long `timeout_seconds`,
Comparator verification (`use_comparator`), or the first request to an environment that was
just built (its image is unpacked on first use) can exceed it. Retry after a moment, or keep
individual requests short and split large files.

### "Unknown environment"

`GET /v1/environments` lists what this deployment serves. An environment in the catalog
without a built image is not listed; build it with `docker/build-env.sh <name>`.
