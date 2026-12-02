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

Reduce outstanding requests or slow the request rate. The hosted service requires a TACC-linked account to run tools. See [authentication and limits](configuration.md#authentication).

### Slow requests

A warm worker already has its library imports loaded. Some environments start workers only when requested. When all warm workers of an
environment are busy, the request waits for one to come back (`queue_time_ms` in `info`);
new workers can take minutes to import large libraries. The first request after the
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

### Docker Hub denies the pull

Sign in to Docker Hub with an account that has pull permission on `debganguly/eureka-engine`. A hosted Eureka API key authorizes HTTP requests. [Local Docker guide](docker.md)
