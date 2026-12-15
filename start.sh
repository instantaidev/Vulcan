#!/usr/bin/env bash
# Start the backend (FastAPI :8000) and the UI (Vite :5173) in the background.
#
#   ./start.sh                  start both with the settings in backend/.env
#   ./start.sh --mock           use built-in sample data instead of SAP (USE_MOCK=true)
#   ./start.sh --assistant      switch the voice assistant on for this run (ASSISTANT_ENABLED=true)
#   ./start.sh --reload         restart the backend automatically when its code changes
#
# Logs: .run/backend.log and .run/frontend.log      Stop with: ./stop.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN="$ROOT/.run"
BACKEND_PORT=8000   # the UI proxies /api to this port (frontend/vite.config.js)
FRONTEND_PORT=5173  # the backend allows this origin (CORS)
ENVV=()
UVICORN_ARGS=()

for arg in "$@"; do
  case "$arg" in
    --mock)      ENVV+=("USE_MOCK=true") ;;
    --assistant) ENVV+=("ASSISTANT_ENABLED=true") ;;
    --reload)    UVICORN_ARGS+=("--reload") ;;
    -h|--help)   sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg (try --help)" >&2; exit 1 ;;
  esac
done

die() { echo "ERROR: $*" >&2; exit 1; }

# ---- preflight -------------------------------------------------------------------------------
PY=""
for candidate in "$ROOT/.venv/bin/python" "$ROOT/backend/venv/bin/python" "$ROOT/backend/.venv/bin/python"; do
  [ -x "$candidate" ] && { PY="$candidate"; break; }
done
[ -n "$PY" ] || die "No Python virtualenv found. Create one:  python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt"
"$PY" -c "import uvicorn, fastapi" 2>/dev/null || die "Backend dependencies missing. Run:  $PY -m pip install -r backend/requirements-dev.txt"
# settings: backend/.env, or (SEC-001) the secrets folder outside the project, or VULCAN_ENV_FILE
SECRET_ENV="${VULCAN_ENV_FILE:-${VULCAN_SECRETS_DIR:-$HOME/.config/vulcan-sap-dashboard}/backend.env}"
[ -f "$ROOT/backend/.env" ] || [ -f "$SECRET_ENV" ] || die "No settings found. Put them in $SECRET_ENV (copy backend/.env.example, chmod 600) and add your keys"
command -v npm >/dev/null || die "npm not found. Install Node 18+ first."

if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "Installing frontend dependencies (first run)..."
  (cd "$ROOT/frontend" && npm install --no-audit --no-fund >/dev/null)
fi

mkdir -p "$RUN"

alive()    { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }
port_pid() { lsof -ti "tcp:$1" -sTCP:LISTEN 2>/dev/null | head -1 || true; }
wait_for() { # url, label, seconds
  local i
  for ((i = 0; i < $3 * 2; i++)); do
    curl -fs -o /dev/null "$1" 2>/dev/null && return 0
    sleep 0.5
  done
  die "$2 did not come up within $3 s. See the log: ${4:-$RUN}"
}

start_one() { # name, port, directory, command...
  local name="$1" port="$2" dir="$3"; shift 3
  if alive "$RUN/$name.pid"; then
    echo "• $name already running (pid $(cat "$RUN/$name.pid")). Run ./stop.sh first to apply new options."
    return 0
  fi
  rm -f "$RUN/$name.pid"
  local other; other="$(port_pid "$port")"
  [ -z "$other" ] || die "Port $port is in use by pid $other ($(ps -o command= -p "$other" | cut -c1-70)). Run ./stop.sh, or free the port."
  # cd first, as its own statement: "cd && cmd &" would background a wrapper shell that keeps this
  # script's output open (hangs `./start.sh | tee`) and would record the wrapper's pid, not the server's.
  ( cd "$dir"; nohup env ${ENVV[@]+"${ENVV[@]}"} "$@" >"$RUN/$name.log" 2>&1 </dev/null & echo $! >"$RUN/$name.pid" )
  echo "• starting $name (pid $(cat "$RUN/$name.pid"))..."
}

# ---- go --------------------------------------------------------------------------------------
start_one backend "$BACKEND_PORT" "$ROOT/backend" "$PY" -m uvicorn main:app --port "$BACKEND_PORT" ${UVICORN_ARGS[@]+"${UVICORN_ARGS[@]}"}
wait_for "http://localhost:$BACKEND_PORT/api/health" "Backend" 30 "$RUN/backend.log"

start_one frontend "$FRONTEND_PORT" "$ROOT/frontend" npm run dev
wait_for "http://localhost:$FRONTEND_PORT/" "UI" 40 "$RUN/frontend.log"

MODE="$(curl -fs "http://localhost:$BACKEND_PORT/api/health" | sed -n 's/.*"mode":"\([^"]*\)".*/\1/p')"
if curl -fs "http://localhost:$BACKEND_PORT/api/live/status" | grep -q '"enabled":true'; then
  ASSISTANT="on"
else
  ASSISTANT="off"
fi

# First run with real login (AUTH_MODE=local): there are no users until someone creates them.
AUTH_HINT=""
if curl -fs "http://localhost:$BACKEND_PORT/api/auth/config" | grep -q '"authMode":"local"'; then
  if (cd "$ROOT/backend" && "$PY" -m app.auth.cli list-users 2>/dev/null) | grep -q "No users yet"; then
    AUTH_HINT="  First run  no users yet. Create demo users:  cd backend && ../.venv/bin/python -m app.auth.cli seed-demo"
  fi
fi

cat <<MSG

Ready.
  UI        http://localhost:$FRONTEND_PORT
  API docs  http://localhost:$BACKEND_PORT/docs
  Data      $MODE
  Assistant $ASSISTANT
  Logs      .run/backend.log, .run/frontend.log
  Stop      ./stop.sh
MSG
[ -z "$AUTH_HINT" ] || echo "$AUTH_HINT"
