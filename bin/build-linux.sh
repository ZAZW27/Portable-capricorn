#!/usr/bin/env bash
set -euo pipefail

BIN_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ASSISTANT_DIR="$(cd -- "$BIN_DIR/.." && pwd)"
REPO_DIR="$ASSISTANT_DIR/capri-desktop"
OUT_DIR="$BIN_DIR/linux-x64"

DOTNET_BIN="${DOTNET_BIN:-$(command -v dotnet || true)}"
if [[ -z "$DOTNET_BIN" && -x "$HOME/.dotnet/dotnet" ]]; then
    DOTNET_BIN="$HOME/.dotnet/dotnet"
fi
if [[ -z "$DOTNET_BIN" ]]; then
    printf '%s\n' "ERROR: .NET 10 SDK (dotnet) not found on PATH or in \$HOME/.dotnet/dotnet." >&2
    exit 1
fi

printf 'Building native Wayland input helper (capri-input)...\n'
make -C "$REPO_DIR/cross/native"

printf 'Publishing Capri (cross/) for linux-x64 into %s...\n' "$OUT_DIR"
export NUGET_PACKAGES="$ASSISTANT_DIR/.nuget"
export NUGET_HTTP_CACHE_PATH="/tmp/capri-nuget-http"
export DOTNET_CLI_HOME="/tmp/capri-dotnet-home"
export DOTNET_CLI_TELEMETRY_OPTOUT=1
export DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
mkdir -p "$NUGET_PACKAGES" "$NUGET_HTTP_CACHE_PATH" "$DOTNET_CLI_HOME"
rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR"
"$DOTNET_BIN" publish "$REPO_DIR/cross/Capri.Cross.csproj" \
    -c Release \
    -r linux-x64 \
    --self-contained true \
    -o "$OUT_DIR" \
    -p:RestoreLockedMode=true \
    -p:NuGetLockFilePath="packages.linux-x64.lock.json" \
    -p:DebugType=none

install -Dm755 "$REPO_DIR/cross/native/capri-input" "$OUT_DIR/native/capri-input"
install -Dm644 "$REPO_DIR/LICENSE.md" "$OUT_DIR/LICENSE.md"
install -Dm644 "$REPO_DIR/THIRD-PARTY-NOTICES.md" "$OUT_DIR/THIRD-PARTY-NOTICES.md"

printf 'Done! Launch with: %s/run-linux.sh\n' "$BIN_DIR"
