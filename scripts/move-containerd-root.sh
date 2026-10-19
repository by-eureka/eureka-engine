#!/usr/bin/env bash
# Second half of moving the image store: this Docker keeps image layers in the system
# containerd's snapshotter (/var/lib/containerd), not in Docker's data-root. Move containerd's
# root to the big disk as well. Needs root; stops Docker and containerd for the copy.
#
#   sudo scripts/move-containerd-root.sh /data/containerd
set -euo pipefail
NEW=${1:-/data/containerd}
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
OLD=/var/lib/containerd
CFG=/etc/containerd/config.toml
mkdir -p "$NEW" /etc/containerd
if [ ! -s "$CFG" ]; then containerd config default > "$CFG"; fi
echo "stopping Docker and containerd ($OLD -> $NEW)"
systemctl stop docker.socket docker containerd
rsync -aHAX --info=progress2 "$OLD/" "$NEW/"
if grep -qE '^\s*root\s*=' "$CFG"; then
    sed -i -E "s|^(\s*)root\s*=.*|\1root = \"$NEW\"|" "$CFG"
else
    # `root` is a top-level key: put it right after the version line (or at the top).
    if grep -qE '^version' "$CFG"; then sed -i -E "0,/^version.*/s||&\nroot = \"$NEW\"|" "$CFG"; else sed -i "1i root = \"$NEW\"" "$CFG"; fi
fi
systemctl start containerd docker
sleep 3
echo "containerd root: $(grep -E '^\s*root\s*=' "$CFG")"
echo "docker sees $(docker image ls -q | wc -l) images; disk:"; df -h / "$NEW" | tail -2
echo "when satisfied, reclaim the old copy: rm -rf $OLD"
