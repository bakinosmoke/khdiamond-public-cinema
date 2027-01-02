# Complete Android Termux Tutorial — KhDiamond Cinema v2.0

This step-by-step guide walks you from a brand-new Android phone to running **KhDiamond Cinema v2.0** (KhDiamond + SabayFlix 4K/HD web app & optional Telegram Download Bot) smoothly on Termux, and watching from your phone, iPhone, iPad, laptop, or Smart TV on the same Wi-Fi.

---

## 1. Install Termux Properly
1. Install **Termux** from **[F-Droid](https://f-droid.org/en/packages/com.termux/)** (or the official GitHub releases of `termux/termux-app`). Avoid old Google Play Store builds.
2. Open Termux and allow notifications/battery optimization exemption if Android prompts you (keeps background streaming fast when your screen is off).

---

## 2. Install System Packages (One Time Only)
Copy and paste this single line into Termux:

```bash
pkg update -y && pkg upgrade -y
pkg install -y git python ffmpeg python-cryptography libjpeg-turbo zlib tmux
```

- `python` + `python-cryptography`: Runs the FastAPI server and AES-256-GCM encrypted account vault without compiling Rust on your phone.
- `ffmpeg`: Remuxes downloaded streams into fast-seeking `.mp4` (`+faststart`) files.
- `libjpeg-turbo` + `zlib` (or `pkg install -y python-pillow`): Enables crisp `480px`/`1280px` HiDPI WebP poster caching (`5×–40×` smaller images).
- `tmux`: Lets you keep the cinema server running in the background.

*(Optional: run `termux-setup-storage` if you want to save downloaded MP4s to `/sdcard/Movies`.)*

---

## 3. Clone & Start in One Command

### Recommended Location: Termux Home (`~`)
```bash
cd ~
git clone https://github.com/bakinosmoke/khdiamond-public-cinema.git
cd khdiamond-public-cinema
bash start_termux.sh
```

### Alternative Location: `/sdcard/Download` (Shared Storage)
If you downloaded or unzipped the project into `/sdcard/Download/khdiamond-public-cinema`:
```bash
cd /sdcard/Download/khdiamond-public-cinema
bash start_termux.sh
```
> **Why `bash start_termux.sh` works even on `/sdcard`:** Android mounts `/sdcard` with `noexec` (blocking `./script.sh` and executable `venv` binaries). `start_termux.sh` detects `/sdcard` / `/storage/*` automatically and builds its Python virtual environment inside `$HOME/.khdiamond-venv`!

> **Note:** Node.js (`nodejs`) is **NOT needed** because the compiled production web app (`frontend/dist/`) is already included in the repository.

---

## 4. Add Your First KhDiamond or SabayFlix Account
1. Once Termux displays **`KhDiamond Cinema (iOS 27 Glass + SabayFlix) is LIVE!`**, open your phone browser to:
   - **`http://127.0.0.1:8790/admin`**
2. Unlock with your admin password (`1122` by default, or whatever you set in `KHDIAMOND_ADMIN_PASSWORD`).
3. Choose the **KhDiamond** or **SabayFlix** tab, add an account (or bulk-paste `email:password` lines), and wait a few seconds for auto-sync.
4. Tap **Lock**, then visit **`http://127.0.0.1:8790`** to browse, stream in 4K/HD, and download `.mp4` movies!

---

## 5. Watch on Smart TVs, iPhones, Tablets & Laptops Over Wi-Fi / Hotspot
When `start_termux.sh` boots, it prints your phone's LAN IP address:
```text
 Public Web App : http://127.0.0.1:8790
 Wi-Fi / LAN    : http://192.168.1.50:8790
```
- Connect any Smart TV, iPhone, iPad, Android tablet, or laptop to the **same Wi-Fi router** (or turn on your Android phone's **Mobile Hotspot** and connect devices to it).
- Open the browser on that TV/device and type `http://<Wi-Fi-LAN-IP>:8790`.
- Viewers see **only** the anonymous cinema interface—no login, no ads, and no `/admin` buttons.

---

## 6. Run in the Background (24/7) & Custom Options

### Keep Running with `tmux`
```bash
cd ~/khdiamond-public-cinema
KHDIAMOND_ADMIN_PASSWORD="MyStrongPassword99" tmux new -s cinema "bash start_termux.sh"
```
- Detach without stopping: press `Ctrl+B`, release, then press `D`.
- View logs anytime: `tmux attach -t cinema`.
- Stop server: attach and press `Ctrl+C`.

### Custom Port or External SD Card Movie Folder
```bash
KHDIAMOND_PORT=8080 \
KHDIAMOND_LIBRARY_ROOT="/sdcard/Movies/KhDiamond" \
KHDIAMOND_ADMIN_PASSWORD="MyStrongPassword99" \
bash start_termux.sh
```

### Run Web App + Telegram Download Bot Together
```bash
export KHDIAMOND_TELEGRAM_BOT_TOKEN="123456789:ABCDEF..."
export KHDIAMOND_PUBLIC_BASE_URL="http://192.168.1.50:8790"
bash start_termux.sh --bot
```

---

## 7. Updating to New Releases
Your encrypted accounts (`data/vault.json`), database (`data/khdiamond.db`), cached posters (`data/artwork_cache/`), and downloaded movies (`KhDiamond_Library/`) are untracked by Git, so `git pull` never overwrites your data:

```bash
cd ~/khdiamond-public-cinema
git pull
bash start_termux.sh
```
