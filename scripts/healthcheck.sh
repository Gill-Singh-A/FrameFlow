#!/usr/bin/env bash
# Prints readiness. Exit status: 0 for ok or degraded, 1 if failed or unreachable.
set -euo pipefail
url="${1:-http://127.0.0.1:8096}/api/v1/health/ready"
body="$(curl -fsS --max-time 10 "$url")" || { echo "FrameFlow is not responding at $url" >&2; exit 1; }
echo "$body" | python3 -m json.tool
