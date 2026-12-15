#!/usr/bin/env bash
# Stop the backend and the UI started by ./start.sh.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN="$ROOT/.run"
PORTS=(8000 5173)

descendants() { local c; for c in $(pgrep -P "$1" 2>/dev/null); do descendants "$c"; echo "$c"; done; }

stop_tree() { # pid: stop it and everything it spawned (npm -> node -> vite, uvicorn reloader -> worker)
  local pids; pids="$(descendants "$1") $1"
  kill $pids 2>/dev/null || true
  local i
  for ((i = 0; i < 20; i++)); do
    kill -0 "$1" 2>/dev/null || return 0
    sleep 0.25
  done
  kill -9 $pids 2>/dev/null || true
}

stopped=0
for name in frontend backend; do
  if [ -f "$RUN/$name.pid" ]; then
    pid="$(cat "$RUN/$name.pid")"
    if kill -0 "$pid" 2>/dev/null; then
      stop_tree "$pid"
      echo "• stopped $name (pid $pid)"
      stopped=1
    fi
    rm -f "$RUN/$name.pid"
  fi
done

# Anything still listening on our ports that was started by hand (only uvicorn / vite / node processes).
for port in "${PORTS[@]}"; do
  for pid in $(lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null); do
    cmd="$(ps -o command= -p "$pid" 2>/dev/null)"
    if echo "$cmd" | grep -Eqi 'uvicorn|vite|node'; then
      stop_tree "$pid"
      echo "• stopped process on port $port (pid $pid)"
      stopped=1
    else
      echo "! port $port is used by something else (pid $pid: ${cmd:0:60}), left alone"
    fi
  done
done

[ "$stopped" = 1 ] && echo "Stopped." || echo "Nothing was running."
