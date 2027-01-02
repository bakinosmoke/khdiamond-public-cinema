#!/usr/bin/env bash
# ==============================================================================
# KhDiamond Cinema (iOS 27 Liquid Glass + SabayFlix + Telegram Bot)
# 1-Command Termux / Android / Linux / macOS Launcher
# ==============================================================================
# Usage:
#   bash start_termux.sh         -> Start public web app + API on port 8790
#   bash start_termux.sh --bot   -> Also start Telegram download bot if token set
#   KHDIAMOND_PORT=8080 bash start_termux.sh
# ==============================================================================

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

HOST="${KHDIAMOND_HOST:-0.0.0.0}"
PORT="${KHDIAMOND_PORT:-8790}"
START_BOT=0
for arg in "$@"; do
  if [[ "$arg" == "--bot" ]]; then
    START_BOT=1
  fi
done

export KHDIAMOND_ADMIN_PASSWORD="${KHDIAMOND_ADMIN_PASSWORD:-1122}"
export KHDIAMOND_AUTO_WORKER="${KHDIAMOND_AUTO_WORKER:-1}"
export KHDIAMOND_PARALLEL_SEGMENTS="${KHDIAMOND_PARALLEL_SEGMENTS:-16}"
export KHDIAMOND_LIBRARY_ROOT="${KHDIAMOND_LIBRARY_ROOT:-$APP_DIR/KhDiamond_Library}"
export PYTHONPATH="$APP_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

# Ensure runtime directories exist on fresh GitHub clones
mkdir -p "$APP_DIR/data" "$KHDIAMOND_LIBRARY_ROOT"

# Load existing API bearer token silently if present (never printed or rotated)
TOKEN_FILE="${HOME}/.config/khdiamond/api.token"
if [[ -z "${KHDIAMOND_API_TOKEN:-}" && -f "$TOKEN_FILE" ]]; then
  KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
  export KHDIAMOND_API_TOKEN
fi

# Detect Android Termux environment
IS_TERMUX=0
if [[ -n "${TERMUX_VERSION:-}" || -d "/data/data/com.termux" ]]; then
  IS_TERMUX=1
fi

# Acquire Termux wake-lock so streaming & background downloads stay fast
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  trap 'command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock || true' EXIT
  echo "[termux] Wake-lock enabled for smooth streaming & downloads."
fi

# Pick a healthy Python interpreter (works both in Termux $HOME and /storage/emulated/0 FUSE folders)
PY=""
for cand in \
  "$APP_DIR/.venv/bin/python" \
  "$HOME/.khdiamond-venv/bin/python" \
  "$(command -v python3 || true)" \
  "$HOME/.local/share/secvenv/bin/python"; do
  if [[ -n "$cand" && -x "$cand" ]] && "$cand" -c "import fastapi, uvicorn, requests, bs4, cryptography" >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done

if [[ -z "$PY" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    SYS_PY="$(command -v python3)"
    echo "[setup] Installing Python dependencies..."
    # Android shared storage (/storage/emulated/0 or /sdcard) blocks symlinks & +x bits;
    # place the virtualenv in $HOME/.khdiamond-venv whenever local venv creation fails or on /storage.
    VENV_TARGET="$APP_DIR/.venv"
    if [[ "$APP_DIR" == /storage/* || "$APP_DIR" == /sdcard/* ]]; then
      VENV_TARGET="$HOME/.khdiamond-venv"
    fi

    VENV_ARGS=()
    if [[ "$IS_TERMUX" -eq 1 ]]; then
      # Reuse Termux's prebuilt python-cryptography wheel cleanly
      VENV_ARGS+=(--system-site-packages)
    fi

    if ! "$SYS_PY" -m venv "${VENV_ARGS[@]+"${VENV_ARGS[@]}"}" "$VENV_TARGET" 2>/dev/null; then
      VENV_TARGET="$HOME/.khdiamond-venv"
      "$SYS_PY" -m venv "${VENV_ARGS[@]+"${VENV_ARGS[@]}"}" "$VENV_TARGET"
    fi

    PY="$VENV_TARGET/bin/python"
    "$PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
    # Install core pure-Python stack first (never blocked if optional native wheels are unavailable on arm64)
    "$PY" -m pip install fastapi uvicorn python-multipart requests beautifulsoup4 cryptography
    "$PY" -m pip install Pillow || echo "[tip] Pillow optional wheel skipped; raw poster caching still works."
    "$PY" -m pip install curl_cffi || echo "[tip] curl_cffi optional wheel skipped; SabayFlix & local MP4 streaming/downloads still work."
  else
    echo "ERROR: python3 is not installed."
    echo "On Termux run: pkg update -y && pkg install -y python ffmpeg git python-cryptography"
    exit 1
  fi
fi

# Verify pre-built frontend UI exists (already bundled in repo so Node.js is NOT required on Termux)
if [[ ! -f "$APP_DIR/frontend/dist/index.html" ]]; then
  if command -v npm >/dev/null 2>&1; then
    echo "[setup] Building frontend UI..."
    (cd "$APP_DIR/frontend" && npm install --no-audit --no-fund && npm run build)
  else
    echo "[warn] frontend/dist is missing and npm is not installed. API will run without SPA UI."
  fi
fi

# Auto-remux any legacy MPEG-TS-in-MP4 library files when ffmpeg is installed
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[tip] ffmpeg not detected. For best MP4 remuxing run: pkg install ffmpeg"
else
  "$PY" "$APP_DIR/scripts/remux_library_mp4.py" || true
fi

# Detect LAN IP for sharing on Wi-Fi / Hotspot
LAN_IP="$("$PY" - <<'PYEOF'
import socket
ip = ""
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))
    ip = s.getsockname()[0]
    s.close()
except Exception:
    pass
print(ip)
PYEOF
)"

# Optionally start the anonymous download-only Telegram bot alongside the web server
BOT_PID=""
if [[ "$START_BOT" -eq 1 ]]; then
  if [[ -n "${KHDIAMOND_TELEGRAM_BOT_TOKEN:-}" ]]; then
    echo "[bot] Starting Telegram download bot in background..."
    "$PY" -m khdiamon.cli.main bot run &
    BOT_PID="$!"
    trap '[[ -n "$BOT_PID" ]] && kill "$BOT_PID" 2>/dev/null || true; command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock || true' EXIT
  else
    echo "[bot] Skipped: set KHDIAMOND_TELEGRAM_BOT_TOKEN to enable Telegram bot."
  fi
fi

echo "============================================================"
echo " KhDiamond Cinema (iOS 27 Glass + SabayFlix) is LIVE!"
echo "------------------------------------------------------------"
echo " Public Web App : http://127.0.0.1:${PORT}"
if [[ -n "$LAN_IP" ]]; then
  echo " Wi-Fi / LAN    : http://${LAN_IP}:${PORT}"
fi
echo " Private Admin  : http://127.0.0.1:${PORT}/admin"
echo " Streaming      : 4K/HD HLS + 48 MiB Segment Prefetch Cache"
echo " Downloads      : ${KHDIAMOND_PARALLEL_SEGMENTS} parallel segments + HTTP Range 206"
echo "============================================================"

exec "$PY" -m khdiamon.cli.main api serve \
  --host "$HOST" \
  --port "$PORT" \
  --serve-frontend
