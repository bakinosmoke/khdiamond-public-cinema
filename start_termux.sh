#!/usr/bin/env bash
# ==============================================================================
# KhDiamond Public Cinema & Fast Downloader — 1-Command Termux / Linux Launcher
# ==============================================================================
# - Public access: Everyone can browse, watch, and fast-download movies.
# - Admin lock: Account & server edits require password (default: 1122).
# - Single port: Serves both FastAPI backend and built React UI on port 8790.
# ==============================================================================

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

HOST="${KHDIAMOND_HOST:-0.0.0.0}"
PORT="${KHDIAMOND_PORT:-8790}"

export KHDIAMOND_ADMIN_PASSWORD="${KHDIAMOND_ADMIN_PASSWORD:-1122}"
export KHDIAMOND_AUTO_WORKER="${KHDIAMOND_AUTO_WORKER:-1}"
export KHDIAMOND_PARALLEL_SEGMENTS="${KHDIAMOND_PARALLEL_SEGMENTS:-16}"
export KHDIAMOND_LIBRARY_ROOT="${KHDIAMOND_LIBRARY_ROOT:-$APP_DIR/KhDiamond_Library}"
export PYTHONPATH="$APP_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

# Load existing API bearer token silently if present (never printed or rotated)
TOKEN_FILE="${HOME}/.config/khdiamond/api.token"
if [[ -z "${KHDIAMOND_API_TOKEN:-}" && -f "$TOKEN_FILE" ]]; then
  KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
  export KHDIAMOND_API_TOKEN
fi

# Acquire Termux wake-lock if running on Android Termux so downloads/streams stay fast
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  trap 'command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock || true' EXIT
  echo "[termux] Wake-lock enabled for smooth streaming & background downloads."
fi

# Pick Python interpreter (.venv preferred; auto-create on Termux if missing)
if [[ -x "$APP_DIR/.venv/bin/python" ]]; then
  PY="$APP_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
  if ! "$PY" -c "import fastapi, uvicorn, cryptography" >/dev/null 2>&1; then
    echo "[setup] Creating local Python virtualenv (.venv) and installing dependencies..."
    "$PY" -m venv "$APP_DIR/.venv"
    "$APP_DIR/.venv/bin/pip" install --upgrade pip
    "$APP_DIR/.venv/bin/pip" install -e "$APP_DIR"
    PY="$APP_DIR/.venv/bin/python"
  fi
else
  echo "ERROR: python3 is not installed. On Termux run: pkg install python ffmpeg"
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[tip] ffmpeg not detected. For best MP4 remuxing on Termux run: pkg install ffmpeg"
else
  "$PY" "$APP_DIR/scripts/remux_library_mp4.py" || true
fi

# Detect LAN IP for phones/TVs on same Wi-Fi or Hotspot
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

echo "============================================================"
echo " KhDiamond Cinema & Fast Downloader is starting!"
echo "------------------------------------------------------------"
echo " Local URL   : http://127.0.0.1:${PORT}"
if [[ -n "$LAN_IP" ]]; then
  echo " Wi-Fi / LAN : http://${LAN_IP}:${PORT}  (share with anyone on Wi-Fi)"
fi
echo " Public Mode : ON (everyone can watch & download freely)"
echo " Admin Lock  : Protected by admin password"
echo " Fast Engine : ${KHDIAMOND_PARALLEL_SEGMENTS} parallel segments + HTTP Range 206"
echo "============================================================"

exec "$PY" -m khdiamon.cli.main api serve \
  --host "$HOST" \
  --port "$PORT" \
  --serve-frontend
