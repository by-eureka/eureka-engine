#!/usr/bin/env bash
# Run tests/browser/check.mjs in the Playwright image already present on this machine
# (mcr.microsoft.com/playwright:v1.56.1-noble has the browsers; the playwright package is
# installed into tests/browser/node_modules on first use). Screenshots land in tests/browser/out/.
#
#   tests/browser/run.sh [BASE_URL]
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=${PLAYWRIGHT_IMAGE:-mcr.microsoft.com/playwright:v1.56.1-noble}
if [ ! -d node_modules/playwright ]; then
    docker run --rm -v "$PWD:/t" -w /t "$IMAGE" sh -c 'npm init -y >/dev/null && npm install --silent playwright@1.56.1' >/dev/null
fi
docker run --rm -v "$PWD:/t" -w /t --ipc=host "$IMAGE" node check.mjs "${1:-https://by-eureka.org}"
