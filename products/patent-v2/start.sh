#!/usr/bin/env bash
# Managed-product start command for asteam daemon.
# Reads $PORT (daemon-assigned), binds 0.0.0.0. Single-port: FastAPI serves
# both the UI (/) and the API (/api/*), so no reverse-proxy layer is needed.
set -euo pipefail

ROOT="/workspace/patent-agno2"
cd "$ROOT"

PORT="${PORT:-8800}"
exec "$ROOT/.venv/bin/python" -m uvicorn app.server:app \
  --host 0.0.0.0 --port "$PORT" \
  --timeout-keep-alive 300
