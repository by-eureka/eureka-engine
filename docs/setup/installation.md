# Installation

Eureka Engine is a hosted service: nothing needs installing to call it over HTTP. For the
Python client and CLI, install Axiom's AXLE package and point it at this deployment:

```bash
pip install axiom-axle
export AXLE_API_URL=https://by-eureka.org
export AXLE_API_KEY=ek_...      # optional, from the tools page after signing in
axle environments
```

## Running your own instance

The engine itself is open source and runs anywhere with Docker and Python 3.12:

```bash
git clone <the eureka-engine repository> && cd eureka-engine
docker/build-env.sh lean-4.35.0            # one image per environment, about 6.5 GB each
python3 -m unittest tests.test_gateway -v  # gateway tests with a fake worker
scripts/start.sh                           # the API on 127.0.0.1:8420
tests/smoke.sh                             # a request per tool against the running gateway
```

Settings (listen address, warm workers per environment, container limits, authentication
sources, Comparator) are environment variables documented in `gateway/config.py` and can be
put in `gateway.env`. Put the gateway behind a reverse proxy for TLS; it trusts
`X-Forwarded-For` only with `TRUST_PROXY=1`.

Building the Lean worker without Docker needs [elan](https://github.com/leanprover/elan):
`cd lean && lake build`. The worker then runs against any prebuilt Lean project through
`LEAN_PATH` (see `tests/worker_client.py`).
