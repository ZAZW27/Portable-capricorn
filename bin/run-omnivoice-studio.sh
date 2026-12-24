#!/usr/bin/env bash
set -euo pipefail

ASSISTANT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
STUDIO_DIR="$ASSISTANT_DIR/omnivoice-studio"
VOICES_DIR="$ASSISTANT_DIR/data/voices"
PYTHON="${CAPRI_OMNIVOICE_PYTHON:-$HOME/miniconda/bin/python3}"
if [ ! -x "$PYTHON" ]; then
    PYTHON="$(command -v python3)"
fi

export PYTHONPATH="$STUDIO_DIR:${PYTHONPATH:-}"
export PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True"
export CAPRI_VOICES_DIR="$VOICES_DIR"

# Free GPU VRAM from any running Capri OmniVoice worker before starting Studio
pkill -f "omnivoice/worker.py" 2>/dev/null || true
sleep 0.5

echo "Starting OmniVoice Studio on http://127.0.0.1:8001"
echo "Snapshots saved via the UI go straight to: $VOICES_DIR"
exec "$PYTHON" -m omnivoice.cli.demo --ip 127.0.0.1 --port 8001 --no-asr "$@"
