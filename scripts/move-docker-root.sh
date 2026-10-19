#!/usr/bin/env bash
# Move Docker's storage to a bigger disk so the whole environment catalog (19 images, ~14 GB
# each) can stay resident. Needs root; stops Docker for the copy (the gateway's workers and any
# other container restart afterwards: `unless-stopped` containers come back on their own).
#
#   sudo scripts/move-docker-root.sh /data/docker
set -euo pipefail
NEW=${1:-/data/docker}
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
OLD=$(docker info --format '{{.DockerRootDir}}')
[ "$OLD" != "$NEW" ] || { echo "Docker already uses $NEW"; exit 0; }
[ -s /etc/docker/daemon.json ] && echo "note: /etc/docker/daemon.json exists; data-root is merged in" || true
mkdir -p "$NEW"
echo "stopping Docker ($OLD -> $NEW)"
systemctl stop docker.socket docker
rsync -aHAX --info=progress2 "$OLD/" "$NEW/"
python3 - "$NEW" <<'PY'
import json, pathlib, sys
p = pathlib.Path("/etc/docker/daemon.json")
cfg = json.loads(p.read_text()) if p.is_file() and p.read_text().strip() else {}
cfg["data-root"] = sys.argv[1]
p.write_text(json.dumps(cfg, indent=2) + "\n")
PY
systemctl start docker
echo "Docker now uses $(docker info --format '{{.DockerRootDir}}'); images: $(docker image ls -q | wc -l)"
echo "when satisfied, reclaim the old copy: rm -rf $OLD"
