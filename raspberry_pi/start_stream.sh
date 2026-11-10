#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"
if [[ -f .env ]]; then
    set -a
    source .env
    set +a
fi
export PATH="$HOME/.local/bin:$PATH"
if [[ -x venv/bin/python ]]; then
    PYTHON=venv/bin/python
elif [[ ! -x .venv/bin/python ]]; then
    if ! python3 -c 'import cv2' 2>/dev/null; then
        echo 'Install camera dependencies first: sudo apt install python3-opencv python3-venv'
        exit 1
    fi
    python3 -m venv --system-site-packages .venv
    PYTHON=.venv/bin/python
else
    PYTHON=.venv/bin/python
fi
if ! "$PYTHON" -c 'import firebase_admin, cv2, ultralytics; from google.cloud.firestore_v1.base_query import FieldFilter; from importlib.metadata import version; assert (2,11) <= tuple(int(p) for p in version("google-cloud-firestore").split(".")[:2]) < (3,0)' 2>/dev/null; then
    "$PYTHON" -m pip install --disable-pip-version-check -r requirements.txt
fi
if [[ -z "${SMARTDOSE_PUBLIC_URL:-}" ]] && ! command -v cloudflared >/dev/null; then
    case "$(uname -m)" in
        aarch64) BIN=cloudflared-linux-arm64 ;;
        armv7l|armv6l) BIN=cloudflared-linux-arm ;;
        x86_64) BIN=cloudflared-linux-amd64 ;;
        *) echo 'Unsupported architecture; install cloudflared manually'; exit 1 ;;
    esac
    mkdir -p "$HOME/.local/bin"
    curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/$BIN" \
        -o "$HOME/.local/bin/cloudflared.download"
    chmod +x "$HOME/.local/bin/cloudflared.download"
    mv "$HOME/.local/bin/cloudflared.download" "$HOME/.local/bin/cloudflared"
fi
exec "$PYTHON" -u camera_stream.py
