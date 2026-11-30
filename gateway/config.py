"""Settings for the gateway, read from the environment, plus the environment and tool catalogs.

Everything has a default that works for a development checkout; `python3 -m gateway.server`
with no settings serves environments.json over Docker on 127.0.0.1:8420.

Settings (environment):
  HOST, PORT               listen address (default 127.0.0.1:8420)
  TRUST_PROXY              1 to take the client IP from X-Forwarded-For (behind Caddy/Cloudflare)
  LOG_LEVEL                DEBUG, INFO (default), WARNING
  ENVIRONMENTS_FILE        environment catalog (default environments.json in the repo root)
  TOOLS_FILE               tool metadata (default gateway/tools.json)
  DOCS_DIR                 markdown served under /v1/docs (default docs/)
  DATA_DIR                 the request log database (default gateway/data)
  MAX_BODY_BYTES           request body limit (default 10 MB)
  CACHE_SIZE               successful responses kept in the LRU cache (default 2000)
  DEFAULT_TIMEOUT          timeout_seconds when the request leaves it out (default 120)
  MAX_TIMEOUT              cap on timeout_seconds (default 900); ADMIN_MAX_TIMEOUT for the admin token (3600)
  TIMEOUT_GRACE_SECONDS    seconds past timeout_seconds before the worker is killed (default 10)
  QUEUE_TIMEOUT            seconds a request waits for a worker before failing (default 600)
  MAX_ATTEMPTS             fresh workers tried when one crashes mid-request (default 3)

Workers:
  WORKER_BACKEND           docker (default) or subprocess
  WORKER_COMMAND           subprocess backend: the command to run; {env} is replaced by the
                           environment name (default: python3 gateway/fake_worker.py --env {env})
  WORKER_START_TIMEOUT     seconds to wait for a worker's ready line (default 300)
  WARM_WORKERS             warm count overrides, e.g. lean-4.33.0=2,cslib=0
  MAX_WORKERS_PER_ENV      cap on busy + idle + starting workers per environment (default 8)
  RECYCLE_WORKERS          always (default): a worker serves one request, then is replaced; never: reuse
  WORKER_MEMORY            docker --memory and --memory-swap (default 16g)
  WORKER_CPUS              docker --cpus (default 2)
  WORKER_TMPFS_SIZE        size of the container's /tmp (default 1g)
  WORKER_PIDS_LIMIT        docker --pids-limit (default 512)
  WORKER_USER              docker --user (default 1000:1000)
  WORKER_DOCKER_ARGS       extra `docker run` arguments, shell-split

Auth (all optional; without them every request is anonymous):
  REQUIRE_TACC             1: a tool runs only for the admin token or for an account linked to a
                           TACC identity (a row in Supabase's tapis_tokens, written by the site's
                           Sign in with TACC), by its session token or one of its API keys.
                           Anonymous requests get 401, other accounts 403. Needs the service key.
                           The catalog, status and docs (GET /v1/*) stay open. Default 0.
  SUPABASE_URL             default the project in eureka-web/site/src/lib/supabase.js
  SUPABASE_SERVICE_KEY_FILE  service key for the engine_api_keys and engine_runs tables (default gateway/.secrets/supabase-service.key)
  SUPABASE_ANON_KEY        publishable key used to validate user JWTs
  ADMIN_TOKEN_FILE         a static bearer token with no limits (default gateway/.secrets/admin.token)
  ANON_CONCURRENCY         active requests per anonymous client IP (default 10)
  AUTH_CONCURRENCY         active requests per API key or user (default 20)
  ANON_RATE_LIMIT          requests per minute per anonymous client IP (default 60)
  AUTH_RATE_LIMIT          requests per minute per API key or user (default 600)
"""

import json
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

PUBLIC_ENV_FIELDS = ("name", "lean_toolchain", "lean_version", "mathlib", "dependencies", "excluded_modules", "repo_url", "revision", "subdir", "imports", "description")


@dataclass(frozen=True)
class Environment:
    name: str
    lean_toolchain: str
    repo_url: str | None
    revision: str | None
    subdir: str | None
    imports: str
    description: str
    mathlib_rev: str | None
    image: str
    warm: int
    lean_version: str | None = None       # recorded from the built image (scripts/record-versions.py)
    mathlib: dict | None = None           # {"rev", "input_rev"} of the Mathlib inside the image
    dependencies: list | None = None      # every Lake package in the image's manifest
    excluded_modules: list | None = None  # umbrella libraries: modules dropped from the default header (clash with Mathlib)

    def public(self) -> dict:
        """The fields GET /v1/environments shows, in AXLE's order."""
        return {key: getattr(self, key) for key in PUBLIC_ENV_FIELDS}


@dataclass
class Settings:
    host: str
    port: int
    trust_proxy: bool
    log_level: str
    environments_file: Path
    tools_file: Path
    docs_dir: Path
    data_dir: Path
    max_body_bytes: int
    cache_size: int
    default_timeout: float
    max_timeout: float
    admin_max_timeout: float
    timeout_grace: float
    queue_timeout: float
    max_attempts: int
    backend: str
    worker_command: str
    worker_start_timeout: float
    warm_overrides: dict[str, int]
    max_workers: int
    recycle: str
    worker_memory: str
    worker_cpus: str
    worker_tmpfs_size: str
    worker_pids_limit: str
    worker_user: str
    worker_docker_args: list[str]
    supabase_url: str
    supabase_service_key: str | None
    supabase_anon_key: str
    admin_token: str | None
    require_tacc: bool
    anon_concurrency: int
    anon_rate_limit: int
    auth_concurrency: int
    auth_rate_limit: int
    environments: list[Environment] = field(default_factory=list)
    tools: dict[str, dict] = field(default_factory=dict)

    def warm_for(self, env: Environment) -> int:
        return self.warm_overrides.get(env.name, env.warm)

    def environment(self, name: str) -> Environment | None:
        return next((env for env in self.environments if env.name == name), None)


def _read_secret(path: Path) -> str | None:
    """The stripped contents of a secret file, or None if it does not exist."""
    try:
        return path.read_text().strip() or None
    except FileNotFoundError:
        return None


def _parse_warm(spec: str) -> dict[str, int]:
    overrides = {}
    for item in filter(None, (part.strip() for part in spec.split(","))):
        name, _, count = item.partition("=")
        if not count.isdigit():
            raise ValueError(f"WARM_WORKERS: expected name=count, got {item!r}")
        overrides[name.strip()] = int(count)
    return overrides


def load_environments(path: Path) -> list[Environment]:
    data = json.loads(path.read_text())
    return [Environment(**{key: entry.get(key) for key in Environment.__dataclass_fields__})
            for entry in data["environments"]]


def load(env: dict = os.environ) -> Settings:
    backend = env.get("WORKER_BACKEND", "docker")
    if backend not in ("docker", "subprocess"):
        raise ValueError(f"WORKER_BACKEND must be docker or subprocess, not {backend!r}")
    recycle = env.get("RECYCLE_WORKERS", "always")
    if recycle not in ("always", "never"):
        raise ValueError(f"RECYCLE_WORKERS must be always or never, not {recycle!r}")
    secrets = HERE / ".secrets"
    settings = Settings(
        host=env.get("HOST", "127.0.0.1"),
        port=int(env.get("PORT", "8420")),
        trust_proxy=env.get("TRUST_PROXY", "") in ("1", "true", "yes"),
        log_level=env.get("LOG_LEVEL", "INFO").upper(),
        environments_file=Path(env.get("ENVIRONMENTS_FILE", ROOT / "environments.json")),
        tools_file=Path(env.get("TOOLS_FILE", HERE / "tools.json")),
        docs_dir=Path(env.get("DOCS_DIR", ROOT / "docs")),
        data_dir=Path(env.get("DATA_DIR", HERE / "data")),
        max_body_bytes=int(env.get("MAX_BODY_BYTES", str(10 * 1024 * 1024))),
        cache_size=int(env.get("CACHE_SIZE", "2000")),
        default_timeout=float(env.get("DEFAULT_TIMEOUT", "120")),
        max_timeout=float(env.get("MAX_TIMEOUT", "900")),
        admin_max_timeout=float(env.get("ADMIN_MAX_TIMEOUT", "3600")),
        timeout_grace=float(env.get("TIMEOUT_GRACE_SECONDS", "10")),
        queue_timeout=float(env.get("QUEUE_TIMEOUT", "600")),
        max_attempts=int(env.get("MAX_ATTEMPTS", "3")),
        backend=backend,
        worker_command=env.get("WORKER_COMMAND", "python3 gateway/fake_worker.py --env {env}"),
        worker_start_timeout=float(env.get("WORKER_START_TIMEOUT", "300")),
        warm_overrides=_parse_warm(env.get("WARM_WORKERS", "")),
        max_workers=int(env.get("MAX_WORKERS_PER_ENV", "8")),
        recycle=recycle,
        worker_memory=env.get("WORKER_MEMORY", "16g"),
        worker_cpus=env.get("WORKER_CPUS", "2"),
        worker_tmpfs_size=env.get("WORKER_TMPFS_SIZE", "1g"),
        worker_pids_limit=env.get("WORKER_PIDS_LIMIT", "512"),
        worker_user=env.get("WORKER_USER", "1000:1000"),
        worker_docker_args=shlex.split(env.get("WORKER_DOCKER_ARGS", "")),
        supabase_url=env.get("SUPABASE_URL", "https://oqbbhjzhxcjpbaajvvzn.supabase.co").rstrip("/"),
        supabase_service_key=_read_secret(Path(env.get("SUPABASE_SERVICE_KEY_FILE", secrets / "supabase-service.key"))),
        supabase_anon_key=env.get("SUPABASE_ANON_KEY", "sb_publishable_j4JNxDDrMcRM0n7bqa2cdA_gKMV-uW5"),
        admin_token=_read_secret(Path(env.get("ADMIN_TOKEN_FILE", secrets / "admin.token"))),
        require_tacc=env.get("REQUIRE_TACC", "") in ("1", "true", "yes"),
        anon_concurrency=int(env.get("ANON_CONCURRENCY", "10")),
        anon_rate_limit=int(env.get("ANON_RATE_LIMIT", "60")),
        auth_concurrency=int(env.get("AUTH_CONCURRENCY", "20")),
        auth_rate_limit=int(env.get("AUTH_RATE_LIMIT", "600")),
    )
    settings.environments = load_environments(settings.environments_file)
    settings.tools = json.loads(settings.tools_file.read_text())
    return settings
