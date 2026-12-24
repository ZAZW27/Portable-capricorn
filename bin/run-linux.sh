#!/usr/bin/env bash
set -euo pipefail

BIN_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ASSISTANT_DIR="$(cd -- "$BIN_DIR/.." && pwd)"
APP_BIN="$BIN_DIR/linux-x64/Capri"

if [[ ! -x "$APP_BIN" ]]; then
    printf '%s\n' "Capri Linux binary not built yet. Run: bash \"$BIN_DIR/build-linux.sh\"" >&2
    exit 1
fi

export CAPRI_DATA_DIR="$ASSISTANT_DIR/data"
mkdir -p "$CAPRI_DATA_DIR"
exec "$APP_BIN" "$@"
