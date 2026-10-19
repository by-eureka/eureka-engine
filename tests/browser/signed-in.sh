#!/usr/bin/env bash
# Signed-in browser scenario: creates a throwaway account, runs signed-in.mjs in the Playwright
# image as that user (save a file, run history, projects, API keys, sharing), deletes the account.
#
#   tests/browser/signed-in.sh [BASE_URL]
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=${PLAYWRIGHT_IMAGE:-mcr.microsoft.com/playwright:v1.56.1-noble}
read -r UID_ EMAIL PASSWORD < <(python3 test-account.py create)
trap 'python3 test-account.py delete "$UID_" >/dev/null' EXIT
echo "test account $EMAIL"
docker run --rm -v "$PWD:/t" -w /t --ipc=host -e TEST_EMAIL="$EMAIL" -e TEST_PASSWORD="$PASSWORD" \
    "$IMAGE" node signed-in.mjs "${1:-https://by-eureka.org}"
