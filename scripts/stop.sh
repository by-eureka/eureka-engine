#!/usr/bin/env bash
# Stop the gateway started by start.sh and kill any worker containers it left behind
# (the gateway kills its own on a clean shutdown; this covers a crash or SIGKILL).
# Use the same resolved checkout path as gateway/pool.py's ownership label.
cd "$(dirname "$0")/.." || exit
mkdir -p logs || exit

# Synchronize PID handling and cleanup with start.sh in this checkout.
exec 9>>logs/gateway.lock || exit
python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)' || exit

if [ -f logs/gateway.pid ] && kill "$(cat logs/gateway.pid)" 2>/dev/null; then
    pid=$(cat logs/gateway.pid)
    for _ in $(seq 60); do  # the gateway kills its workers on SIGTERM; give it a moment
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
    done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null
    echo "stopped gateway"
fi
rm -f logs/gateway.pid

docker() {  # as in start.sh: use sg when this shell is not yet in the docker group
    if id -nG | grep -qw docker; then
        command docker "$@"
    else
        local docker_command
        docker_command=$(python3 -c 'from shlex import join
from sys import argv
print(join(argv[1:]))' docker "$@") || return
        sg docker -c "$docker_command"
    fi
}
containers=$(docker ps -q --filter "label=eureka-engine.checkout=$(pwd -P)" 2>/dev/null || true)
if [ -n "$containers" ]; then
    workers=()
    while IFS= read -r id; do workers+=("$id"); done <<< "$containers"
    docker kill "${workers[@]}" > /dev/null && echo "killed ${#workers[@]} worker container(s)"
fi
