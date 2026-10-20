# Configuration

## Authentication

Requests may carry `Authorization: Bearer <token>`. Three kinds of token are accepted:

- **API keys** (`ek_…`), created on the [workbench](https://by-eureka.org/app/) after signing in.
  Keys are stored hashed; a key is shown once when created and can be revoked there.
- **Sign-in tokens**: the Supabase session token of a signed-in user of by-eureka.org, which the
  web interface sends automatically.
- **No token**: anonymous requests work with a lower concurrency limit.

| | Active requests at once |
|---|---|
| Anonymous (per client address) | 10 |
| API key or signed-in user | 20 |

Over the limit the server answers HTTP 429; the official client retries with backoff.

## Environment Variables (clients)

The AXLE client and CLI read:

| Variable | Default | Description |
|----------|---------|-------------|
| `AXLE_API_KEY` | — | API key |
| `AXLE_API_URL` | `https://axle.axiommath.ai` | Set to `https://by-eureka.org` for this deployment |
| `AXLE_TIMEOUT_SECONDS` | `1800` | Base client timeout |
| `AXLE_MAX_CONCURRENCY` | `20` | Max concurrent requests |

## Lean Environments

Every request requires an `environment`: a Lean toolchain with a prebuilt library. Discover
the ones this deployment serves:

```bash
curl -s https://by-eureka.org/v1/environments | jq
```

Each entry has `name`, `lean_toolchain`, `repo_url`, `revision`, `subdir`, `umbrella` (a root
module regenerated at build time to import the whole library, for libraries whose root module is
empty, such as TauCeti), `build_env` (extra variables for the build, such as `CI=1`), and, once
the image was built, `lean_version`, `mathlib` (`rev`, `input_rev`), `dependencies` and, for
umbrella libraries, `excluded_modules` (modules left out of the generated root because a name they
define already exists in Mathlib, each with its dependents; TauCeti has a few) recorded
from inside the image by `scripts/record-versions.py` (run by the validator after each smoke
test), so the API and the website show the exact Mathlib each environment contains. It also has
`imports` (the
default header, e.g. `import Mathlib`) and `description`. The catalog mirrors AXLE's:
`lean-4.21.0` … `lean-4.35.0` with Mathlib at the matching release, and the library
environments `cslib`, `physlib` and `primegapslib`. Only environments whose Docker image has
been built on the server are listed; the catalog itself is `environments.json` in the
repository, and `docker/build-env.sh <name>` builds an image.

## Limits

- `timeout_seconds` defaults to 120 and is capped at 900 (15 minutes).
- Each request runs in its own container with 16 GB of memory and no network; exceeding the
  memory returns a `LeanResourceExceeded` error, exceeding the time a `LeanTimeout` error.
- Request bodies are limited to 10 MB.

## Server settings

The gateway (`python3 -m gateway.server`) is configured by environment variables documented
at the top of `gateway/config.py`: listen address, warm workers per environment, container
limits, authentication sources and the Comparator location.
