#!/bin/sh
# Hosted volumes mount root-owned over DATA_DIR. Fix ownership, then drop root.
set -e
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA_DIR" /home/measulor
  chown -R measulor:measulor "$DATA_DIR" /home/measulor || true
  export HOME=/home/measulor
  if command -v setpriv >/dev/null 2>&1; then
    exec setpriv --reuid=measulor --regid=measulor --init-groups -- "$@"
  fi
  # util-linux missing: stay root rather than crash the deploy.
  exec "$@"
fi
exec "$@"
