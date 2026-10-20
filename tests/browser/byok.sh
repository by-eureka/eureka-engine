#!/usr/bin/env bash
# Bring-your-own-key scenario: a throwaway account adds a DeepSeek key with a spend limit on
# /app/prove, submits a job while VISTA is offline, and sees it run on that key (with a fake key
# DeepSeek refuses it, which still proves the routing, the accounting and the reporting).
#
#   tests/browser/byok.sh [BASE_URL]
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=${PLAYWRIGHT_IMAGE:-mcr.microsoft.com/playwright:v1.56.1-noble}
read -r UID_ EMAIL PASSWORD < <(python3 test-account.py create)
trap 'python3 test-account.py delete "$UID_" >/dev/null' EXIT
echo "test account $EMAIL"
docker run --rm -v "$PWD:/t" -w /t --ipc=host -e TEST_EMAIL="$EMAIL" -e TEST_PASSWORD="$PASSWORD" \
    "$IMAGE" node byok.mjs "${1:-https://by-eureka.org}"
