# 4K/HD Streaming, Artwork Cache & Termux Performance Architecture

## 1. Dual-Mode Playback Pipeline (`CinemaPlayer` + `streaming.py`)

### Mode A — Instant Local MP4 & Virtual MPEG-TS Streaming
- **`GET /api/v1/media-files/{file_id}/stream`:** Serves verified local `.mp4` files with full **HTTP Range (`206 Partial Content`)** support in `1 MiB` chunks for instant seeking and minimal Termux RAM overhead.
- **`GET /api/v1/media-files/{file_id}/local.m3u8`:** If `ffmpeg` was unavailable during download (leaving raw `188`-byte MPEG-TS packets on disk), the server dynamically exposes a `188`-byte-aligned virtual VOD HLS playlist so `hls.js` transmuxes and plays local files smoothly without FFmpeg!

### Mode B — Fast On-Demand 4K/HD Live HLS Proxy (`KhDiamond` & `SabayFlix`)
- **`GET /api/v1/stream/media/{media_id}/playlist.m3u8?quality=auto|2160|1440|1080|720|480|360`:**
  - Normalizes raw upstream HLS resolutions (including cinemascope crops like `3840x1606` -> `2160` 4K and `1920x800` -> `1080`) and exposes `X-KhDiamond-Resolved-Quality` + `X-KhDiamond-Available-Qualities` headers to the in-video mini-icon quality HUD.
  - **~150ms Fast Quality Switching:** Caches parsed master playlist variants for 15 minutes (`_master_variants_cache`) so switching `1080p <-> 4K` skips re-scraping embed pages and preserves your exact playback timestamp.
  - **Parallel Account Failover:** Resolves primary mapped accounts first with an `8s` fast failover to healthy pool accounts so one expired session never stalls playback.
- **`GET /api/v1/stream/hls/{stream_id}/{seg_index}.ts`:**
  - **48 MiB In-Memory LRU Segment Cache** + **Async Read-Ahead Prefetching (`N+1`, `N+2`)** + **In-Flight Request Coalescing** over persistent HTTP/2 keep-alive sessions eliminate buffering stutters.

---

## 2. Parallel MP4 Downloader & HTTP 206 Direct Downloads
- **`POST /api/v1/public/prepare-download`:** Returns `status="ready"` immediately when cached on disk; otherwise assigns a platform-matched (`khdiamond` or `sabayflix`) pool account, downloads `16` HLS segments in parallel (`KHDIAMOND_PARALLEL_SEGMENTS=16`), remuxes with `ffmpeg -c copy -movflags +faststart`, and triggers the browser download automatically.
- **`GET /api/v1/media-files/{file_id}/download`:** Supports pause/resume and multi-connection download managers (Chrome, Safari, ADM, IDM) with clean UTF-8 Khmer/English `Content-Disposition` filenames.

---

## 3. Opaque HiDPI WebP Artwork Cache (`artwork_cache.py`)
- **`GET /api/v1/artwork/media/{media_id}/{poster|backdrop}?w=480|640|1280`:**
  - Hides upstream image CDNs from public viewers while compressing `200 KB – 1.7 MB` raw images into razor-sharp `q=86` WebP (`~22–85 KB`) with zero blur filters.
  - Automatically upgrades low-res TMDB `/t/p/w300/` posters to `/t/p/w780/` before resizing.
  - Backed by a **`32 MiB` RAM LRU cache** (`~1.7 ms` hit) + **`140 MiB` persistent disk cache** (`data/artwork_cache/`, `~5 ms` hit across server restarts) + `ETag 304` and `Cache-Control: public, max-age=604800, immutable`.
