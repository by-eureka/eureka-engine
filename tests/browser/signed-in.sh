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
sleep 3   # the admin API dislikes back-to-back creates
read -r UID2 EMAIL2 PASSWORD2 < <(python3 test-account.py create)
trap 'python3 test-account.py delete "$UID_" >/dev/null; python3 test-account.py delete "$UID2" >/dev/null' EXIT
echo "test accounts $EMAIL (owner), $EMAIL2 (collaborator)"
docker run --rm -v "$PWD:/t" -w /t --ipc=host -e TEST_EMAIL="$EMAIL" -e TEST_PASSWORD="$PASSWORD" -e TEST_EMAIL2="$EMAIL2" -e TEST_PASSWORD2="$PASSWORD2" \
    "$IMAGE" node signed-in.mjs "${1:-https://by-eureka.org}"
