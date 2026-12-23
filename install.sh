#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

PORT="${TAKTVIEW_PORT:-8000}"
URL="http://localhost:${PORT}"
LOCAL=0

for arg in "$@"; do
  case "$arg" in
    --local) LOCAL=1 ;;
    -h|--help)
      echo "Usage: ./install.sh [--local]"
      echo "Starts Taktview and prints the dashboard URL."
      exit 0
      ;;
  esac
done

mkdir -p data data/media models

have_docker() {
  command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1
}

wait_for_health() {
  local i
  for i in $(seq 1 60); do
    if command -v curl >/dev/null 2>&1; then
      if curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
        return 0
      fi
    elif command -v wget >/dev/null 2>&1; then
      if wget -qO- "${URL}/api/health" >/dev/null 2>&1; then
        return 0
      fi
    fi
    sleep 1
  done
  echo "Taktview did not become ready. Check the logs and try again."
  return 1
}

print_login_hint() {
  echo
  echo "Taktview is ready."
  echo "Open this address in your browser:"
  echo "  ${URL}"
  echo
  echo "On first open, log in with the one-time username and password below."
  echo "Then set your own password. This takes about 10 seconds."
  if [[ -f data/initial-admin.txt ]]; then
    echo
    echo "First-login details (also saved in data/initial-admin.txt):"
    sed 's/^/  /' data/initial-admin.txt
  else
    echo "If you already changed the password, use the password you chose."
  fi
}

if [[ "$LOCAL" -eq 0 ]] && have_docker; then
  echo "Starting Taktview with Docker..."
  docker compose up --build -d
  wait_for_health
  print_login_hint
  exit 0
fi

if [[ "$LOCAL" -eq 0 ]]; then
  echo "Docker was not found."
  echo "Install Docker Desktop from https://docs.docker.com/get-docker/"
  echo "Or run: ./install.sh --local"
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 is also missing. Install Python 3.11 or newer, then retry."
    exit 1
  fi
  echo "Python is available, so continuing with a local install."
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is missing. Install Python 3.11 or newer from https://www.python.org/downloads/"
  exit 1
fi

echo "Starting Taktview with a local Python environment..."
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -q -e .
if [[ ! -f data/config.yaml ]]; then
  cp config.example.yaml data/config.yaml
fi
export TAKTVIEW_CONFIG="${ROOT}/data/config.yaml"
export TAKTVIEW_PORT="$PORT"
python -m taktview >/tmp/taktview-install.log 2>&1 &
wait_for_health
print_login_hint
