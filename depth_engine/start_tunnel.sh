#!/usr/bin/env bash
# Start Cloudflare quick tunnel → print public URL for Render DEPTH_ENGINE_URL.
# Usage (Kaggle / Linux):
#   bash depth_engine/start_tunnel.sh
# Or with custom port:
#   PORT=8000 bash depth_engine/start_tunnel.sh

set -euo pipefail
PORT="${PORT:-8000}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="${ROOT}/.bin"
mkdir -p "$BIN_DIR"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "Downloading cloudflared..."
  ARCH="$(uname -m)"
  case "$ARCH" in
    x86_64|amd64) CF_ARCH=amd64 ;;
    aarch64|arm64) CF_ARCH=arm64 ;;
    *) echo "Unsupported arch: $ARCH"; exit 1 ;;
  esac
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${CF_ARCH}" \
    -o "$BIN_DIR/cloudflared"
  chmod +x "$BIN_DIR/cloudflared"
  export PATH="$BIN_DIR:$PATH"
fi

echo "Starting quick tunnel to http://127.0.0.1:${PORT}"
echo "Copy the https://….trycloudflare.com URL into Render → DEPTH_ENGINE_URL"
echo "Keep this process running while the Kaggle session is active."
exec cloudflared tunnel --url "http://127.0.0.1:${PORT}" --no-autoupdate
