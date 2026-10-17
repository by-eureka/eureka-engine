#!/usr/bin/env bash
# Stop the gateway started by start.sh and kill any worker containers it left behind
# (the gateway kills its own on a clean shutdown; this covers a crash or SIGKILL).
# Workers are found by the label pool.py puts on them, never by name: other projects on
# this host also run containers called eureka-*.
cd "$(dirname "$0")/.."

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
    if id -nG | grep -qw docker; then command docker "$@"; else sg docker -c "docker $*"; fi
}
containers=$(docker ps -q --filter label=eureka-engine.worker 2>/dev/null || true)
if [ -n "$containers" ]; then
    docker kill $containers > /dev/null && echo "killed $(echo "$containers" | wc -l) worker container(s)"
fi
