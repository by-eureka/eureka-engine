#!/usr/bin/env bash
# Build environment images one after another, pruning Docker's build cache in between and
# stopping when free disk falls under MIN_FREE_GB (default 25). Waits for any build already
# running. Usage: scripts/build-catalog.sh [name ...]   (default: the priority list below)
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs
MIN_FREE_GB=${MIN_FREE_GB:-25}
names=("$@")
[ ${#names[@]} -gt 0 ] || names=(lean-4.35.0 cslib physlib primegapslib lean-4.33.1 lean-4.34.1 lean-4.32.2 lean-4.31.0 lean-4.30.0 lean-4.29.0 lean-4.28.0 lean-4.27.0 lean-4.26.0 lean-4.25.1 lean-4.24.0 lean-4.23.0 lean-4.22.0 lean-4.21.0)
while pgrep -f "docker build -f docker/Dockerfile.env" >/dev/null; do sleep 20; done
for name in "${names[@]}"; do
    image=$(python3 -c "import json,sys; print(next(e['image'] for e in json.load(open('environments.json'))['environments'] if e['name']==sys.argv[1]))" "$name")
    if docker image inspect "$image" >/dev/null 2>&1; then echo "$(date -Is) $name: image exists, skipping"; continue; fi
    free=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
    if [ "$free" -lt "$MIN_FREE_GB" ]; then echo "$(date -Is) stopping: ${free}G free < ${MIN_FREE_GB}G"; break; fi
    echo "$(date -Is) building $name (${free}G free)"
    docker/build-env.sh "$name" > "logs/build-$name.out" 2>&1
    status=$?
    docker builder prune -af >/dev/null 2>&1
    echo "$(date -Is) $name: exit $status; $(docker image inspect "$image" --format '{{.Id}}' 2>/dev/null || echo 'no image')"
done
echo "$(date -Is) catalog build finished"
