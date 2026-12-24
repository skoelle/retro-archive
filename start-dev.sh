#!/usr/bin/env bash
# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
# Start retro-archive locally with all data under a temp directory.
#
#   ./start-dev.sh                          # UI at http://<host>:8049 (0.0.0.0, like the container)
#   ./start-dev.sh --fresh                  # delete the temp data first, start clean
#   ARCHIVE_ROOT=/tmp/archive ./start-dev.sh
#
# Overrides: PORT, HOST, ARCHIVE_ROOT, CONFIG_DIR, RELOAD, INSTALL.
# Precedence: environment > .env > temp defaults.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

case "${1:-}" in
  "" | --fresh) ;;
  *) echo "usage: start-dev.sh [--fresh]" >&2; exit 2 ;;
esac

# Remember caller exports before .env is read.
ENV_ARCHIVE="${ARCHIVE_ROOT-}"
ENV_CONFIG="${CONFIG_DIR-}"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

if [ -n "$ENV_ARCHIVE" ]; then ARCHIVE_ROOT="$ENV_ARCHIVE"; fi
if [ -n "$ENV_CONFIG" ]; then CONFIG_DIR="$ENV_CONFIG"; fi

TMP_BASE="${TMPDIR:-/tmp}/retro-archive"
ARCHIVE_ROOT="${ARCHIVE_ROOT:-$TMP_BASE/archive}"
CONFIG_DIR="${CONFIG_DIR:-$TMP_BASE/config}"
PORT="${PORT:-8049}"
HOST="${HOST:-0.0.0.0}"
RELOAD="${RELOAD:-1}"

is_tmp_path() {
  case "$1" in
    /tmp/*) return 0 ;;
    "${TMPDIR:-/nonexistent}"/*) return 0 ;;
    *) return 1 ;;
  esac
}

if [ "${1:-}" = "--fresh" ]; then
  for d in "$ARCHIVE_ROOT" "$CONFIG_DIR"; do
    if is_tmp_path "$d"; then
      rm -rf "$d"
    else
      echo "refusing to delete non-temp path: $d" >&2
      exit 1
    fi
  done
fi

if [ ! -x .venv/bin/uvicorn ] || [ "${INSTALL:-0}" = "1" ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt
fi

export PATH="$ROOT/.venv/bin:$PATH"
export ARCHIVE_ROOT CONFIG_DIR
mkdir -p "$ARCHIVE_ROOT" "$ARCHIVE_ROOT/_inbound" "$CONFIG_DIR"

ui_host="$HOST"
case "$HOST" in 0.0.0.0 | ::) ui_host=localhost ;; esac

echo "retro-archive dev"
echo "  url      http://$ui_host:$PORT"
echo "  archive  $ARCHIVE_ROOT"
echo "  config   $CONFIG_DIR"

args=(--host "$HOST" --port "$PORT")
if [ "$RELOAD" = "1" ]; then args+=(--reload); fi
exec uvicorn app.main:app "${args[@]}"
