#!/usr/bin/env bash
# Before copying, zipping or handing over this folder (SEC-001, 9 Dec 2026): fail if any credential or secret is in it.
# Secrets belong in ~/.config/vulcan-sap-dashboard/ (local) or Secret Manager (Cloud Run), and go to people through a
# password manager, never as files.
#   deploy/check_handover.sh          exit 0 = clean, 1 = secrets found (each listed), warnings never fail
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PRUNE=( -path ./frontend/node_modules -o -path ./.venv -o -path ./backend/.venv -o -path ./.git -o -path ./frontend/dist )
bad=0

echo "== Secret files"
while IFS= read -r f; do echo "  SECRET FILE: $f"; bad=1; done < <(
  find . \( "${PRUNE[@]}" \) -prune -o -type f \( \
      -name ".env" -o -name ".env.*" ! -name ".env.example" -o -name "*.sap_env" -o -name ".sap_env" \
      -o -iname "credential*.md" -o -iname "demo_credentials*" -o -iname "*credentials*.json" \
      -o -name "*service-account*.json" -o -name "*.pem" -o -name "*.key" -o -name "*.p12" -o -name "*.pfx" \
    \) -print | grep -v "\.env\.example$" | sort)

echo "== Secret-looking values in files"
while IFS= read -r hit; do echo "  SECRET VALUE: $hit"; bad=1; done < <(
  grep -rIEn --exclude-dir=node_modules --exclude-dir=.venv --exclude-dir=.git --exclude-dir=dist --exclude="*.example" \
    --exclude="check_handover.sh" \
    -e '-----BEGIN [A-Z ]*PRIVATE KEY-----' \
    -e '^\s*(export\s+)?(SMTP_PASSWORD|SAP_PASSWORD|SAP_API_KEY|GEMINI_API_KEY|AUTH_SECRET|SESSION_SECRET|DEMO_USER_PASSWORD)\s*=\s*["'"'"']?[^"'"'"'<$[:space:]]{6,}' \
    -e 'AIza[0-9A-Za-z_-]{30,}' . 2>/dev/null | grep -vE 'os\.(getenv|environ)|_env\(' | sed -E 's/(=\s*["'"'"']?.{0,3})[^ ]*/\1***/' | sort)

echo "== Local data (not secrets; leave out of a handover unless intended)"
for d in backend/data backups; do [ -e "$d" ] && echo "  warning: $d/ ($(find "$d" -type f | wc -l | tr -d ' ') files)"; done
find . \( "${PRUNE[@]}" \) -prune -o -type f \( -name "*.db" -o -name "*.sqlite*" \) -print | sed 's/^/  warning: /'

if [ "$bad" -ne 0 ]; then
  echo "FAIL: move the files above to ~/.config/vulcan-sap-dashboard/ (or delete them) before handing over."
  exit 1
fi
echo "OK: no credentials or secrets in $ROOT"
