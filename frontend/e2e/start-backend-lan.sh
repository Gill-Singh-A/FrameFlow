#!/usr/bin/env bash
# A second backend with LAN access on, for the pairing test. It binds all interfaces so
# the browser can reach it by this machine's LAN address, as another device would.
set -euo pipefail
cd "$(dirname "$0")/../../backend"
data="$(mktemp -d)"
trap 'rm -rf "$data"' EXIT
export APP_ENV=test APP_DATA_DIR="$data" FRONTEND_DIST=../frontend/dist
export ENABLE_LAN_ACCESS=true APP_HOST=0.0.0.0
export TMDB_API_KEY=e2e-key TMDB_API_BASE_URL=http://127.0.0.1:9911/3
export TMDB_IMAGE_BASE_URL=http://127.0.0.1:9911 TVMAZE_API_BASE_URL=http://127.0.0.1:9911
export METADATA_DNS=system LOG_LEVEL=WARNING
# Pin settings a developer's own .env might change, so tests never reach the internet.
export CATALOG_INTERNET_ARCHIVE_ENABLED=false
export TORRENT_LISTEN_HOST=127.0.0.1 TORRENT_LISTEN_PORT=51997 TORRENT_ENABLE_DHT=false
uv run uvicorn app.asgi:app --host 0.0.0.0 --port 8298 --log-level warning
