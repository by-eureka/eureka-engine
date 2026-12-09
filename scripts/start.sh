#!/usr/bin/env bash
# Start the gateway (python3 -m gateway.server) in the background. Settings come from
# gateway.env in the repo root if it exists (plain KEY=value lines; see gateway/config.py);
# the log is logs/gateway.log and the PID logs/gateway.pid. Safe to rerun: a running
# gateway is left alone.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs

# Lock the PID file's lifecycle for this checkout. The launcher holds the
# descriptor after Python acquires the lock and closes it in the daemon.
exec 9>>logs/gateway.lock
python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)'

if [ -f gateway.env ]; then
    set -a; source gateway.env; set +a
fi

if [ -f logs/gateway.pid ] && kill -0 "$(cat logs/gateway.pid)" 2>/dev/null; then
    echo "gateway already running (pid $(cat logs/gateway.pid))"
    exit 0
fi

# Docker workers need the docker group. A shell opened before joining it needs sg, which
# must record the gateway's own PID so stop.sh can stop it.
if [ "${WORKER_BACKEND:-docker}" != docker ] || id -nG | grep -qw docker; then
    nohup python3 -u -m gateway.server > logs/gateway.log 2>&1 9>&- &
    echo $! > logs/gateway.pid
else
    sg docker -c 'nohup python3 -u -m gateway.server > logs/gateway.log 2>&1 & echo $! > logs/gateway.pid' 9>&-
fi
echo "started gateway (pid $(cat logs/gateway.pid)); log in logs/gateway.log"
