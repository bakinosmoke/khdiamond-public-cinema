# Termux Quick Start, Public Cinema & Streaming Architecture

## 1. Run in One Command on Termux

If you are on a fresh Termux install, ensure Python and FFmpeg are installed once:

```bash
pkg update && pkg install -y python ffmpeg
```

> **Important on Termux:** Run the project from Termux home (`~/projects/khdiamon-project-full`), not `/sdcard`, because Android shared storage blocks executable virtualenvs and weakens file permissions.

Start everything (API + Web UI + auto-worker + wake-lock) on **one single port (`8790`)**:

```bash
cd ~/projects/khdiamon-project-full
chmod +x start_termux.sh
./start_termux.sh
```

Then open:
- **On the same Android phone:** `http://127.0.0.1:8790`
- **From any phone, tablet, laptop, or TV on the same Wi-Fi / Hotspot:** `http://<printed-LAN-IP>:8790`

---

## 2. Public Access vs. Admin Password (`1122`)

- **Public Viewers (No Login / No Password):**
  - Open the app directly into **Home & Watch**, **Movies & Series**, **Watch Player**, and **Ready Downloads**.
  - Watch any movie right in the browser and download full `.mp4` files at maximum speed.
  - All owner-added enabled accounts in `data/khdiamond.db` + `data/vault.json` act as the **default shared account pool** behind the scenes. Emails, passwords, session cookies, and tokens are **never** exposed to public visitors.
- **Admin Controls (Password `1122`, configurable via `KHDIAMOND_ADMIN_PASSWORD`):**
  - Required to open **Accounts**, **Planner**, **Queue**, **Diagnostics**, **Settings**, or trigger **Catalog Scans / Metadata Fetch / Reconcile**.
  - Unlocking issues a signed 24-hour admin token (`POST /api/v1/auth/admin/unlock`). Existing CLI/API bearer tokens remain 100% supported.

---

## 3. Managing Invalid / Re-auth Accounts

1. Open **Accounts** and unlock with the admin password (`1122`).
2. Click **Verify all** to test every account against KhDiamond login, or filter using the tabs: `All`, `Valid`, `Needs Re-auth`, `Invalid`, `Disabled`.
3. Click **`Remove needs re-auth / invalid (N)`** in the header to purge all bad accounts in one click (or use the highlighted **Remove** / **Re-auth** buttons per row).

---

## 4. Streaming & Fast Download Design

1. **Instant Local MP4 Streaming (`GET /api/v1/media-files/{file_id}/stream`):**
   - Full **HTTP Range (`206 Partial Content`)** support with `1 MiB` buffered chunks for instant seeking and tiny RAM usage on Termux.
   - Smart path resolution automatically finds files under `KhDiamond_Library/` even if the project folder was moved.
2. **On-Demand Live HLS Proxy (`GET /api/v1/stream/media/{media_id}/playlist.m3u8`):**
   - Lets public viewers immediately watch any movie in the shared account pool *before* it is downloaded to local disk, using bundled `hls.js` (and native HLS on Safari/iOS).
   - Rotates automatically across healthy enabled accounts if an older session expired.
3. **Fast Public Downloads (`GET /api/v1/media-files/{file_id}/download` & `POST /api/v1/public/prepare-download`):**
   - Supports HTTP Range resume and parallel multi-connection downloaders (Chrome, Safari, ADM, IDM) with UTF-8 Khmer filenames (`filename*=UTF-8''...`).
   - If a movie is not cached on server disk yet, clicking **Download Movie** automatically assigns a shared account, downloads with `16` parallel segments + `-movflags +faststart`, displays live progress, and triggers the browser `.mp4` download when complete.
