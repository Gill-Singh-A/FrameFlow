#!/usr/bin/env bash
# Starts the real backend, with the built UI, against the provider stub and a throwaway database.
set -euo pipefail
cd "$(dirname "$0")/../../backend"
data="$(mktemp -d)"
trap 'rm -rf "$data"' EXIT
export APP_ENV=test APP_DATA_DIR="$data" FRONTEND_DIST=../frontend/dist
export TMDB_API_KEY=e2e-key TMDB_API_BASE_URL=http://127.0.0.1:9911/3
export TMDB_IMAGE_BASE_URL=http://127.0.0.1:9911 TVMAZE_API_BASE_URL=http://127.0.0.1:9911
export METADATA_SEARCH_CACHE_HOURS=0 LOG_LEVEL=WARNING
export TORRENT_LISTEN_HOST=127.0.0.1 TORRENT_LISTEN_PORT=51998 TORRENT_ENABLE_DHT=false
export TORRENT_METADATA_TIMEOUT_SECONDS=1
uv run uvicorn app.asgi:app --host 127.0.0.1 --port 8299 --log-level warning
