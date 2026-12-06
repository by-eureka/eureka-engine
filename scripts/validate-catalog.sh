#!/usr/bin/env bash
# Build every environment that has not been validated yet, run the smoke test against it
# through the running gateway, record the verdict, and drop the image again unless it is in
# KEEP (so the whole catalog can be verified on a disk that cannot hold it all at once).
#
#   scripts/validate-catalog.sh            # all environments, in catalog order
#   KEEP="lean-4.33.0 lean-4.35.0" scripts/validate-catalog.sh lean-4.31.0 lean-4.30.0
#   KEEP=all scripts/validate-catalog.sh         # enough disk: keep every image (the whole catalog resident)
# Environments whose earlier attempt failed (build or smoke) are retried.
#
# Results: logs/catalog-validation.tsv (name, built-at, build status, smoke status, kept).
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs
KEEP=${KEEP:-"lean-4.33.0 lean-4.35.0 cslib physlib primegapslib"}
MIN_FREE_GB=${MIN_FREE_GB:-30}
GATEWAY=${GATEWAY:-http://127.0.0.1:8420}
TSV=logs/catalog-validation.tsv
[ -f "$TSV" ] || printf 'environment\tbuilt_at\tbuild\tsmoke\tkept\n' > "$TSV"
names=("$@")
[ ${#names[@]} -gt 0 ] || names=($(python3 -c 'import json; print(" ".join(e["name"] for e in json.load(open("environments.json"))["environments"]))'))
image_of() { python3 -c "import json,sys; print(next(e['image'] for e in json.load(open('environments.json'))['environments'] if e['name']==sys.argv[1]))" "$1"; }
# Free space where Docker keeps images (containerd's root when the containerd image store is used).
docker_store() { grep -oE '^\s*root\s*=\s*"[^"]+"' /etc/containerd/config.toml 2>/dev/null | sed -E 's/.*"([^"]+)"/\1/' | grep . || docker info --format '{{.DockerRootDir}}'; }
free_gb() { df -BG --output=avail "$(docker_store)" | tail -1 | tr -dc 0-9; }

for name in "${names[@]}"; do
    image=$(image_of "$name")
    if grep -q "^$name	.*	ok	ok	" "$TSV" && docker image inspect "$image" >/dev/null 2>&1; then echo "$(date -Is) $name: already validated and resident"; continue; fi
    # A failed earlier attempt is retried: drop its row.
    sed -i "/^$name	/d" "$TSV"
    # Never build the same image twice at once (other images may build in parallel).
    while pgrep -f "docker build -f docker/Dockerfile[.]env -t $image " >/dev/null; do sleep 30; done
    build_status=0
    if ! docker image inspect "$image" >/dev/null 2>&1; then
        if [ "$(free_gb)" -lt "$MIN_FREE_GB" ]; then
            echo "$(date -Is) $name: only $(free_gb)G free; pruning first"; docker builder prune -af >/dev/null 2>&1
        fi
        echo "$(date -Is) $name: building ($(free_gb)G free)"
        docker/build-env.sh "$name" > "logs/build-$name.out" 2>&1 || build_status=$?
    fi
    if [ "$build_status" -ne 0 ] || ! docker image inspect "$image" >/dev/null 2>&1; then
        printf '%s\t%s\tfailed\tskipped\tno\n' "$name" "$(date -Is)" >> "$TSV"
        echo "$(date -Is) $name: BUILD FAILED (see logs/build-$name.log)"; continue
    fi
    # The gateway rechecks images every minute; wait until it lists the environment.
    for _ in $(seq 40); do
        curl -s "$GATEWAY/v1/environments" | grep -q "\"$name\"" && break; sleep 5
    done
    if tests/smoke.sh "$GATEWAY" "$name" > "logs/smoke-$name.log" 2>&1; then smoke=ok; else smoke=FAIL; fi
    echo "$(date -Is) $name: smoke $smoke"
    # Record what the image contains (Lean toolchain, Mathlib revision) for the API and the website.
    [ "$smoke" = ok ] && scripts/record-versions.py "$name" >/dev/null 2>&1 || true
    kept=no
    if [ "$KEEP" = all ] || [[ " $KEEP " == *" $name "* ]]; then kept=yes
    else
        # Workers of a rotated environment are short-lived (warm count 0); wait for them to go.
        for _ in $(seq 60); do
            [ -z "$(docker ps -q --filter label=eureka-engine.worker --filter ancestor="$image")" ] && break; sleep 5
        done
        docker image rm "$image" >/dev/null 2>&1 && echo "$(date -Is) $name: image removed ($(free_gb)G free)" || kept=stuck
    fi
    printf '%s\t%s\tok\t%s\t%s\n' "$name" "$(date -Is)" "$smoke" "$kept" >> "$TSV"
done
echo "$(date -Is) catalog validation finished"
