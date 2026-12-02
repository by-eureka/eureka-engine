# Installation and self-hosting

The [browser workbench](https://by-eureka.org/app/) and [HTTP quickstart](quickstart.md) run Lean on the hosted service. To use the AXLE client, install it in a Python environment and select the Eureka endpoint:

```bash
python -m pip install axiom-axle
export AXLE_API_URL=https://by-eureka.org
axle environments
```

The catalog is public. Set `AXLE_API_KEY` to your hosted key before submitting a proof. See the [CLI reference](cli-reference.md) or [Python API](python-api.md). For offline checks with an existing image, follow [Run locally with Docker](docker.md).

## Host the gateway

With access to the Engine source checkout, Python 3.12 and Docker, you can serve the same HTTP interface on your own machine. From the checkout, pull an [environment image](../environments/index.md) and tag it with the local image name in `environments.json`. For the Lean 4.35.0 example, use the `IMAGE` variable from [its pull instructions](../environments/lean-4.35.0.md#pull-the-worker):

```bash
docker tag "$IMAGE" eureka-engine/lean-4.35.0:latest
HOST=127.0.0.1 PORT=8420 python3 -m gateway.server
```

In another terminal, `curl -sS http://127.0.0.1:8420/v1/environments` lists the installed environments. Use `http://127.0.0.1:8420` as the API base URL in the quickstart. Operators building from source can run `docker/build-env.sh lean-4.35.0` instead.

## Use your own authentication

For a team deployment, keep the gateway bound to loopback or a private network and put your HTTPS reverse proxy in front. Have the proxy authenticate requests with your organization's identity provider and allow access to the gateway only through that proxy. In this mode the proxy controls admission. Per-user Eureka run history and quotas require a gateway-recognized identity.

For one trusted automation client, the gateway also supports a static bearer token. Put a random secret in a file readable only by the gateway account, set `ADMIN_TOKEN_FILE` to its path, and start the gateway with `REQUIRE_TACC=1`. On a fresh instance with no Supabase identity integration, only that admin token can run tools. Send it as `Authorization: Bearer <token>`. Keep this token in the automation service's secret store. The gateway exempts it from per-user rate and concurrency limits. Catalog and documentation GET routes stay readable unless your proxy protects them too.

A standalone Docker worker communicates over stdin and has no HTTP authentication step. [Local worker protocol](docker.md#check-a-file-offline) · [Hosted authentication](configuration.md#authentication)
