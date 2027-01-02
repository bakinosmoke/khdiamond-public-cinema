# Multi-Platform Admin (`/admin`) & Telegram Download Bot Guide

## Part 1 — Multi-Platform Account Management (`KhDiamond` + `SabayFlix`)

KhDiamond Cinema v2.0 separates **server ownership** from **public viewing**:
- **Public Viewers (`/`, `/catalog`, `/media/:id`, `/watch/:id`, `/watchlist`, `/library`):** Zero login, zero admin buttons, zero account exposure.
- **Server Owner (`/admin` or `kh` CLI):** Enrolls **KhDiamond** and/or **SabayFlix** accounts into the encrypted AES-256-GCM vault (`data/vault.json`).

### 1. Changing the Default Admin Password
Before exposing your server on home/office Wi-Fi or a public tunnel, always set a strong custom admin password:

```bash
export KHDIAMOND_ADMIN_PASSWORD="ChangeMe-StrongSecret-2027!"
bash start_termux.sh
```

*(Note: `POST /api/v1/auth/admin/unlock` enforces constant-time password comparison and locks out an IP with `HTTP 429 Too Many Requests` for 5 minutes after 5 failed attempts.)*

### 2. Using the Hidden `/admin` Web Portal
1. Open `http://127.0.0.1:8790/admin` directly in your browser.
2. Enter your `KHDIAMOND_ADMIN_PASSWORD` to receive a signed 24-hour admin token.
3. Switch between the two platform tabs:
   - **KhDiamond (`khdiamond.net`):** Normal cinema posters on public pages. Supports full 4K/1080p/720p live HLS proxy streaming, ~150ms variant switching, and 16-segment parallel MP4 downloads.
   - **SabayFlix (`sabayflix.net`):** Posters automatically display a compact **SabayFlix** SVG badge on public pages. Syncs entitled movies & TV series (skipping unrented pay-per-view items so every public title plays cleanly) and supports live HLS streaming, lazy series episode hydration, and background MP4 downloads.
4. **Single Enrollment:** Fill in Email/Username, Password, and an optional Label, then click **Add & Sync**.
5. **Bulk Paste Import:** Paste multiple lines in `username_or_email:password` format:
   ```text
   user1@example.com:PassOne123!
   user2@example.com:PassTwo456!
   ```
6. **Maintenance Actions:**
   - **Verify All:** Re-checks login health across all accounts (`valid` vs `needs_reauth`).
   - **Sync All:** Refreshes catalog titles, episodes, posters, genres, and cast across all active accounts.
   - **Remove Invalid:** Purges invalid accounts in one click.
   - **Lock:** Logs out your browser session immediately.

### 3. Managing Accounts via CLI (`kh`)
```bash
# Enroll KhDiamond or SabayFlix accounts
PYTHONPATH=src python3 -m khdiamon.cli.main enroll user@example.com --provider khdiamond --label "KH-1"
PYTHONPATH=src python3 -m khdiamon.cli.main enroll sabay_username --provider sabayflix --label "SF-1"

# Inspect, verify, and sync
PYTHONPATH=src python3 -m khdiamon.cli.main account list
PYTHONPATH=src python3 -m khdiamon.cli.main account test --all
PYTHONPATH=src python3 -m khdiamon.cli.main account sync --all
```

---

## Part 2 — Anonymous Download-Only Telegram Bot

The Telegram bot (`src/khdiamon/interfaces/telegram/bot.py`) lets users search and download 4K/1080p/720p/480p `.mp4` movies & series episodes directly inside Telegram in **English** or **Khmer (`ភាសាខ្មែរ`)**, with **zero extra Python dependencies** (`requests` only) and **zero admin/account exposure**.

### 1. Create Your Bot with `@BotFather`
1. Message **[@BotFather](https://t.me/BotFather)** on Telegram and send `/newbot`.
2. Follow the prompts to name your bot and copy the bot token (`123456789:ABC...`).
3. *(Optional)* Set bot commands in `@BotFather` via `/setcommands`:
   ```text
   start - Open main cinema menu
   search - Search movies & series by keyword
   latest - Browse latest added movies
   top - Browse top-rated movies
   instant - Browse instant zero-wait MP4s
   series - Browse TV series & dramas
   lang - Switch language (Khmer / English)
   ```

### 2. Configure & Start the Bot
#### Run Alongside the Web Server (Recommended)
```bash
export KHDIAMOND_TELEGRAM_BOT_TOKEN="123456789:ABC..."
export KHDIAMOND_PUBLIC_BASE_URL="http://192.168.1.50:8790"
bash start_termux.sh --bot
```

#### Run Standalone
```bash
export KHDIAMOND_TELEGRAM_BOT_TOKEN="123456789:ABC..."
PYTHONPATH=src python3 -m khdiamon.cli.main bot run --public-url "https://cinema.yourdomain.com"
```

### 3. How Small vs. Large MP4 Files Are Delivered
Telegram's standard Bot HTTP API caps direct bot file uploads at **50 MB**:
- **Clips / episodes `≤ 49 MiB`:** Uploaded directly into the user's Telegram chat (`sendDocument`) with a clean UTF-8 `.mp4` filename.
- **Full-length HD / 4K movies `> 49 MiB`:** The bot downloads and caches the `.mp4` on your server while updating a live progress message (`⏳ Preparing… 75%`), then sends an inline **⬇️ Fast Download MP4** button linking to `${KHDIAMOND_PUBLIC_BASE_URL}/api/v1/media-files/{file_id}/download` (full HTTP 206 Range resume & multi-connection speed).
  - For friends outside your home Wi-Fi, point `KHDIAMOND_PUBLIC_BASE_URL` to an HTTPS reverse proxy or free Cloudflare Tunnel (`cloudflared tunnel --url http://127.0.0.1:8790`).
