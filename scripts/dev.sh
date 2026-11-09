#!/usr/bin/env bash
# Runs the API on :8096 and the Vite dev server on :5173. Ctrl-C stops both.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null || { echo "uv is required; see README.md" >&2; exit 1; }
command -v npm >/dev/null || { echo "Node 26 is required; see README.md" >&2; exit 1; }

(cd "$root/backend" && uv sync --quiet)
[ -d "$root/frontend/node_modules" ] || (cd "$root/frontend" && npm ci --no-audit --no-fund)

trap 'kill 0' EXIT
(cd "$root/backend" && uv run uvicorn app.asgi:app --host "${APP_HOST:-0.0.0.0}" --port 8096 --reload) &
(cd "$root/frontend" && npm run dev) &
wait
