#!/usr/bin/env bash
# Idempotent env setup — run by the asteam daemon on container start.
# Declares deps that live outside requirements.txt / package.json.
set -euo pipefail
ROOT="/workspace/patent-agno2"

# mermaid-cli (mmdc) for server-side flowchart/figure PNG rendering.
# It drives the Playwright Chromium already present at /opt/ms-playwright, so we
# skip puppeteer's own Chromium download. Only (re)install if the bin is missing.
if [ ! -x "$ROOT/tools/node_modules/.bin/mmdc" ]; then
  echo "[setup] installing @mermaid-js/mermaid-cli (mmdc)…"
  cd "$ROOT/tools"
  PUPPETEER_SKIP_DOWNLOAD=1 npm install --no-audit --no-fund \
    --registry=https://registry.npmmirror.com || echo "[setup] mmdc install failed (figures will degrade)"
fi
echo "[setup] done"
