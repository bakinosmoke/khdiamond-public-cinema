"""KhDiamond Cinema — Anonymous Download-Only Telegram Bot.

Zero extra dependencies (uses ``requests`` directly against the official
Telegram Bot HTTP API). Shares the exact same ``CoreEngine`` and 4K/HD
download pipeline as the iOS 27 Liquid Glass web app, while strictly keeping
the bot download-only, anonymous, and free of any admin or account exposure.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from khdiamon.core.models import ContentType, JobStatus
from khdiamon.interfaces.api.routes.streaming import (
    _select_shared_pool_account,
    get_on_disk_files_snapshot,
    resolve_local_media_file_path,
)

logger = logging.getLogger("khdiamon.interfaces.telegram")

DEFAULT_TG_API_BASE = "https://api.telegram.org"
STANDARD_UPLOAD_LIMIT_BYTES = 49 * 1024 * 1024  # 49 MiB (safe under Telegram's 50 MB Bot API cap)
PAGE_SIZE = 6

_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "welcome": (
            "🎬 *KhDiamond Free Cinema Bot*\n\n"
            "Download Khmer & International movies in *4K / 1080p / 720p MP4* — "
            "100% free, fast, and anonymous.\n\n"
            "🔎 *Just type any movie or series name* to search, or pick a category below:"
        ),
        "btn_latest": "🎬 Latest Movies",
        "btn_top": "⭐ Top Rated",
        "btn_instant": "⚡ Instant MP4",
        "btn_series": "📺 TV Series",
        "btn_lang": "🌐 ភាសាខ្មែរ",
        "btn_back": "⬅️ Menu",
        "btn_prev": "◀️ Prev",
        "btn_next": "Next ▶️",
        "btn_instant_dl": "⚡ Instant MP4",
        "btn_dl_4k": "⬇️ 4K / Best",
        "btn_dl_1080": "⬇️ 1080p FHD",
        "btn_dl_720": "⬇️ 720p HD",
        "btn_dl_480": "⬇️ 480p SD",
        "no_results": "No matching titles found. Try another Khmer or English keyword.",
        "not_found": "That title could not be found.",
        "preparing": "⏳ Preparing *{title}* ({quality})…\nPlease wait while your MP4 is built.",
        "progress": "⏳ Preparing *{title}* ({quality})… *{pct:.0f}%*",
        "uploading": "📤 Uploading *{title}* ({size}) to Telegram…",
        "ready_link": (
            "✅ *{title}* is ready!\n"
            "📦 Size: `{size}` · Format: `MP4`\n\n"
            "File exceeds Telegram's direct bot upload limit ({limit}). "
            "Tap the button below for maximum-speed direct MP4 download:"
        ),
        "ready_no_url": (
            "✅ *{title}* is ready (`{size}`, MP4)!\n"
            "Because it exceeds Telegram's {limit} bot upload limit, open the Web App "
            "Downloads tab to save the full file."
        ),
        "dl_button": "⬇️ Fast Download MP4",
        "failed": "❌ Download could not be completed right now. Please try again or pick 720p.",
        "unavailable": "⚠️ This title is temporarily unavailable for download.",
        "episodes_header": "📺 *Select an episode to download:*",
        "no_episodes": "Episodes for this series are not available yet.",
    },
    "km": {
        "welcome": (
            "🎬 *KhDiamond Cinema Bot (ទាញយកដោយសេរី)*\n\n"
            "ទាញយកភាពយន្តខ្មែរ និងអន្តរជាតិកម្រិត *4K / 1080p / 720p MP4* ដោយឥតគិតថ្លៃ លឿន និងសុវត្ថិភាព។\n\n"
            "🔎 *វាយឈ្មោះភាពយន្ត ឬរឿងភាគ* ដើម្បីស្វែងរក ឬជ្រើសរើសប្រភេទខាងក្រោម៖"
        ),
        "btn_latest": "🎬 ភាពយន្តថ្មីៗ",
        "btn_top": "⭐ ពិន្ទុខ្ពស់",
        "btn_instant": "⚡ ទាញយកភ្លាម MP4",
        "btn_series": "📺 រឿងភាគ",
        "btn_lang": "🌐 English",
        "btn_back": "⬅️ ម៉ឺនុយ",
        "btn_prev": "◀️ មុន",
        "btn_next": "បន្ទាប់ ▶️",
        "btn_instant_dl": "⚡ ទាញយកភ្លាម MP4",
        "btn_dl_4k": "⬇️ 4K / ច្បាស់បំផុត",
        "btn_dl_1080": "⬇️ 1080p FHD",
        "btn_dl_720": "⬇️ 720p HD",
        "btn_dl_480": "⬇️ 480p SD",
        "no_results": "រកមិនឃើញភាពយន្តនេះទេ។ សូមសាកល្បងពាក្យគន្លឹះផ្សេងទៀត។",
        "not_found": "រកមិនឃើញភាពយន្តនេះទេ។",
        "preparing": "⏳ កំពុងរៀបចំ *{title}* ({quality})…\nសូមរង់ចាំបន្តិច។",
        "progress": "⏳ កំពុងរៀបចំ *{title}* ({quality})… *{pct:.0f}%*",
        "uploading": "📤 កំពុងផ្ញើ *{title}* ({size}) មក Telegram…",
        "ready_link": (
            "✅ *{title}* រួចរាល់ហើយ!\n"
            "📦 ទំហំ: `{size}` · ប្រភេទ: `MP4`\n\n"
            "ឯកសារនេះធំជាងដែនកំណត់ផ្ញើផ្ទាល់របស់ Telegram ({limit})។ "
            "ចុចប៊ូតុងខាងក្រោមដើម្បីទាញយក MP4 ល្បឿនលឿន៖"
        ),
        "ready_no_url": (
            "✅ *{title}* រួចរាល់ហើយ (`{size}`, MP4)!\n"
            "ឯកសារធំជាង {limit} — សូមបើកផ្ទាំង Downloads ក្នុង Web App ដើម្បីទាញយក។"
        ),
        "dl_button": "⬇️ ទាញយក MP4 លឿន",
        "failed": "❌ ការទាញយកត្រូវបានផ្អាក។ សូមសាកល្បងម្តងទៀត ឬជ្រើសរើស 720p។",
        "unavailable": "⚠️ ភាពយន្តនេះមិនទាន់អាចទាញយកបាននៅពេលនេះទេ។",
        "episodes_header": "📺 *ជ្រើសរើសភាគដើម្បីទាញយក៖*",
        "no_episodes": "មិនទាន់មានភាគសម្រាប់រឿងនេះនៅឡើយទេ។",
    },
}


def _fmt_bytes(n: int) -> str:
    val = float(max(0, int(n)))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024 or unit == "GB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} GB"


def _esc_md(text: str) -> str:
    """Escape Telegram legacy Markdown control characters in dynamic titles."""
    for ch in ("*", "_", "`", "["):
        text = text.replace(ch, "")
    return text


@dataclass(frozen=True)
class BotConfig:
    token: str
    api_base: str = DEFAULT_TG_API_BASE
    public_base_url: str = ""
    max_upload_bytes: int = STANDARD_UPLOAD_LIMIT_BYTES
    poll_timeout: int = 25

    @classmethod
    def from_env(
        cls,
        *,
        token: str | None = None,
        public_base_url: str | None = None,
        max_upload_mb: int | None = None,
        poll_timeout: int = 25,
    ) -> BotConfig:
        tok = (token or os.environ.get("KHDIAMOND_TELEGRAM_BOT_TOKEN") or "").strip()
        if not tok:
            raise ValueError(
                "Missing Telegram bot token. Set KHDIAMOND_TELEGRAM_BOT_TOKEN in your environment."
            )
        api_base = (
            os.environ.get("KHDIAMOND_TELEGRAM_API_BASE") or DEFAULT_TG_API_BASE
        ).strip().rstrip("/")
        pub_url = (
            public_base_url
            if public_base_url is not None
            else os.environ.get("KHDIAMOND_PUBLIC_BASE_URL", "")
        ).strip().rstrip("/")
        if max_upload_mb is not None and max_upload_mb > 0:
            max_bytes = int(max_upload_mb) * 1024 * 1024
        else:
            env_mb = os.environ.get("KHDIAMOND_TELEGRAM_MAX_UPLOAD_MB", "").strip()
            if env_mb.isdigit() and int(env_mb) > 0:
                max_bytes = int(env_mb) * 1024 * 1024
            elif api_base != DEFAULT_TG_API_BASE:
                max_bytes = 1950 * 1024 * 1024  # Local Bot API server supports up to 2 GB
            else:
                max_bytes = STANDARD_UPLOAD_LIMIT_BYTES
        return cls(
            token=tok,
            api_base=api_base,
            public_base_url=pub_url,
            max_upload_bytes=max_bytes,
            poll_timeout=max(5, int(poll_timeout)),
        )


class TelegramApiClient:
    """Minimal, zero-dependency HTTP client for the Telegram Bot API."""

    def __init__(self, token: str, api_base: str = DEFAULT_TG_API_BASE) -> None:
        self._token = token
        self._base = f"{api_base.rstrip('/')}/bot{token}"
        self._session = requests.Session()

    def _call(self, method: str, payload: dict[str, Any] | None = None, *, timeout: int = 35) -> Any:
        url = f"{self._base}/{method}"
        resp = self._session.post(url, json=payload or {}, timeout=timeout)
        resp.raise_for_status()
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API {method} failed: {body.get('description', 'unknown')}")
        return body.get("result")

    def get_me(self) -> dict[str, Any]:
        return self._call("getMe", timeout=15)

    def get_updates(self, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = self._call("getUpdates", payload, timeout=timeout + 15)
        return list(result or [])

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "Markdown",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload)

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "Markdown",
    ) -> Any:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._call("editMessageText", payload)

    def send_photo(
        self,
        chat_id: int,
        photo_url: str,
        caption: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "Markdown",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "photo": photo_url,
            "caption": caption[:1020],
            "parse_mode": parse_mode,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._call("sendPhoto", payload)

    def answer_callback_query(self, callback_id: str, text: str = "") -> Any:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:180]
        return self._call("answerCallbackQuery", payload, timeout=15)

    def send_document(
        self,
        chat_id: int,
        file_path: Path,
        *,
        filename: str,
        caption: str = "",
        parse_mode: str = "Markdown",
    ) -> dict[str, Any]:
        url = f"{self._base}/sendDocument"
        data: dict[str, str] = {"chat_id": str(chat_id), "parse_mode": parse_mode}
        if caption:
            data["caption"] = caption[:1020]
        with file_path.open("rb") as fh:
            resp = self._session.post(
                url,
                data=data,
                files={"document": (filename, fh, "video/mp4")},
                timeout=600,
            )
        resp.raise_for_status()
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(f"sendDocument failed: {body.get('description', 'unknown')}")
        return body.get("result")

    def close(self) -> None:
        self._session.close()


class KhDiamondDownloadBot:
    """Download-only anonymous Telegram bot backed by ``CoreEngine``."""

    def __init__(
        self,
        engine: Any,
        config: BotConfig,
        *,
        api: TelegramApiClient | None = None,
        sync_downloads: bool = False,
    ) -> None:
        self.engine = engine
        self.config = config
        self.api = api or TelegramApiClient(config.token, api_base=config.api_base)
        self._sync_downloads = sync_downloads
        self._chat_lang: dict[int, str] = {}
        self._chat_query: dict[int, str] = {}
        self._stop_event = threading.Event()
        self._offset: int | None = None

    def _lang(self, chat_id: int) -> str:
        return self._chat_lang.get(chat_id, "en")

    def _t(self, chat_id: int, key: str, **kwargs: Any) -> str:
        lang = self._lang(chat_id)
        tmpl = _STRINGS.get(lang, _STRINGS["en"])[key]
        return tmpl.format(**kwargs) if kwargs else tmpl

    def _home_keyboard(self, chat_id: int) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": self._t(chat_id, "btn_latest"), "callback_data": "browse:latest:0"},
                    {"text": self._t(chat_id, "btn_top"), "callback_data": "browse:top:0"},
                ],
                [
                    {"text": self._t(chat_id, "btn_instant"), "callback_data": "browse:instant:0"},
                    {"text": self._t(chat_id, "btn_series"), "callback_data": "browse:series:0"},
                ],
                [
                    {"text": self._t(chat_id, "btn_lang"), "callback_data": "lang:toggle"},
                ],
            ]
        }

    def handle_update(self, update: dict[str, Any]) -> None:
        try:
            if "message" in update and isinstance(update["message"], dict):
                self._handle_message(update["message"])
            elif "callback_query" in update and isinstance(update["callback_query"], dict):
                self._handle_callback(update["callback_query"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("bot update error: %s", type(exc).__name__)

    def _handle_message(self, msg: dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        chat_id = int(chat.get("id", 0))
        if not chat_id:
            return
        text = str(msg.get("text") or "").strip()
        if not text:
            return

        lower = text.lower()
        if lower.startswith("/start") or lower.startswith("/help"):
            self._send_welcome(chat_id)
            return
        if lower.startswith("/latest"):
            self._send_browse(chat_id, "latest", 0)
            return
        if lower.startswith("/top"):
            self._send_browse(chat_id, "top", 0)
            return
        if lower.startswith("/instant"):
            self._send_browse(chat_id, "instant", 0)
            return
        if lower.startswith("/series"):
            self._send_browse(chat_id, "series", 0)
            return
        if lower.startswith("/lang"):
            self._toggle_lang(chat_id)
            self._send_welcome(chat_id)
            return
        if lower.startswith("/search"):
            query = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
            if not query:
                self._send_welcome(chat_id)
                return
            self._chat_query[chat_id] = query
            self._send_browse(chat_id, "search", 0)
            return
        if text.startswith("/"):
            # Ignore any unrecognized/admin-style commands silently with welcome menu
            self._send_welcome(chat_id)
            return

        # Plain text = instant movie/series search!
        self._chat_query[chat_id] = text
        self._send_browse(chat_id, "search", 0)

    def _handle_callback(self, cb: dict[str, Any]) -> None:
        cb_id = str(cb.get("id") or "")
        msg = cb.get("message") or {}
        chat_id = int((msg.get("chat") or {}).get("id", 0))
        data = str(cb.get("data") or "").strip()
        if cb_id:
            try:
                self.api.answer_callback_query(cb_id)
            except Exception:  # noqa: BLE001
                pass
        if not chat_id or not data:
            return

        parts = data.split(":")
        action = parts[0]

        if action == "menu":
            self._send_welcome(chat_id)
        elif action == "lang":
            self._toggle_lang(chat_id)
            self._send_welcome(chat_id)
        elif action == "browse" and len(parts) >= 3:
            mode = parts[1]
            page = max(0, int(parts[2])) if parts[2].isdigit() else 0
            self._send_browse(chat_id, mode, page)
        elif action == "item" and len(parts) >= 2:
            self._send_item_detail(chat_id, parts[1])
        elif action == "ep" and len(parts) >= 3:
            self._send_episode_download_options(chat_id, parts[1], parts[2])
        elif action == "dl" and len(parts) >= 3:
            self._start_download(chat_id, media_id=parts[1], episode_id=None, quality=parts[2])
        elif action == "dle" and len(parts) >= 4:
            self._start_download(chat_id, media_id=parts[1], episode_id=parts[2], quality=parts[3])

    def _toggle_lang(self, chat_id: int) -> None:
        self._chat_lang[chat_id] = "km" if self._lang(chat_id) == "en" else "en"

    def _send_welcome(self, chat_id: int) -> None:
        self.api.send_message(
            chat_id,
            self._t(chat_id, "welcome"),
            reply_markup=self._home_keyboard(chat_id),
        )

    def _send_browse(self, chat_id: int, mode: str, page: int) -> None:
        disk_snap = get_on_disk_files_snapshot(self.engine)
        local_by_media: dict[str, str] = disk_snap["by_media"]
        offset = page * PAGE_SIZE

        content_type: ContentType | None = None
        sort = "latest"
        query: str | None = None
        local_only_ids = None
        heading = self._t(chat_id, "btn_latest")

        if mode == "top":
            content_type = ContentType.MOVIE
            sort = "rating"
            heading = self._t(chat_id, "btn_top")
        elif mode == "instant":
            local_only_ids = tuple(local_by_media.keys())
            heading = self._t(chat_id, "btn_instant")
        elif mode == "series":
            content_type = ContentType.TV_SERIES
            heading = self._t(chat_id, "btn_series")
        elif mode == "search":
            query = self._chat_query.get(chat_id, "")
            heading = f"🔎 *{_esc_md(query)}*"
        else:
            content_type = ContentType.MOVIE

        pairs, total = self.engine.media_repo.query_catalog_page(
            content_type=content_type,
            query=query,
            sort=sort,
            local_only_ids=local_only_ids,
            shared_only=True,
            extra_media_ids=tuple(local_by_media.keys()),
            limit=PAGE_SIZE,
            offset=offset,
        )

        if not pairs:
            self.api.send_message(
                chat_id,
                self._t(chat_id, "no_results"),
                reply_markup=self._home_keyboard(chat_id),
            )
            return

        rows: list[list[dict[str, str]]] = []
        for item, _poster in pairs:
            title = _esc_md(item.display_title)[:44]
            badge = "⚡ " if item.id in local_by_media else ("📺 " if item.content_type == ContentType.TV_SERIES else "🎬 ")
            year_part = f" ({item.year})" if item.year else ""
            rating = item.imdb_rating or item.khdiamond_rating or item.tmdb_rating
            rate_part = f" ★{rating:.1f}" if rating else ""
            rows.append([{"text": f"{badge}{title}{year_part}{rate_part}", "callback_data": f"item:{item.id}"}])

        nav_row: list[dict[str, str]] = []
        if page > 0:
            nav_row.append({"text": self._t(chat_id, "btn_prev"), "callback_data": f"browse:{mode}:{page - 1}"})
        nav_row.append({"text": self._t(chat_id, "btn_back"), "callback_data": "menu"})
        if offset + PAGE_SIZE < total:
            nav_row.append({"text": self._t(chat_id, "btn_next"), "callback_data": f"browse:{mode}:{page + 1}"})
        rows.append(nav_row)

        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        caption = f"{heading}\nPage {page + 1}/{total_pages} · {total} titles"
        self.api.send_message(chat_id, caption, reply_markup={"inline_keyboard": rows})

    def _send_item_detail(self, chat_id: int, media_id: str) -> None:
        bundle = self.engine.media.get_detail(media_id)
        if bundle is None:
            self.api.send_message(
                chat_id, self._t(chat_id, "not_found"), reply_markup=self._home_keyboard(chat_id)
            )
            return

        media = bundle.media
        title = _esc_md(media.display_title)
        meta_bits: list[str] = []
        if media.year:
            meta_bits.append(str(media.year))
        if media.age_rating:
            meta_bits.append(media.age_rating)
        if bundle.movie and bundle.movie.runtime_minutes:
            meta_bits.append(f"{bundle.movie.runtime_minutes}m")
        rating = media.imdb_rating or media.khdiamond_rating or media.tmdb_rating
        if rating:
            meta_bits.append(f"★ {rating:.1f}")

        genre_names = [g.name for g in bundle.genres[:4]]
        synopsis = _esc_md((media.synopsis_khmer or media.synopsis_english or "").strip())[:240]

        lines = [f"*{title}*"]
        if meta_bits:
            lines.append(" · ".join(meta_bits))
        if genre_names:
            lines.append("🏷 " + ", ".join(genre_names))
        if synopsis:
            lines.append(f"\n{synopsis}")

        is_series = media.content_type == ContentType.TV_SERIES
        rows: list[list[dict[str, str]]] = []

        if is_series:
            if bundle.episodes:
                lines.append(f"\n{self._t(chat_id, 'episodes_header')}")
                for ep in bundle.episodes[:12]:
                    ep_title = _esc_md(ep.title or ep.episode_label or ep.identity_code)[:34]
                    rows.append([
                        {
                            "text": f"⬇️ {ep.identity_code} · {ep_title}",
                            "callback_data": f"ep:{media.id}:{ep.id}",
                        }
                    ])
            else:
                lines.append(f"\n_{self._t(chat_id, 'no_episodes')}_")
        else:
            ready_file = self._find_ready_file(media.id, None)
            if ready_file is not None:
                _mf, path = ready_file
                sz = _fmt_bytes(path.stat().st_size)
                rows.append([
                    {
                        "text": f"{self._t(chat_id, 'btn_instant_dl')} ({sz})",
                        "callback_data": f"dl:{media.id}:instant",
                    }
                ])
            rows.append([
                {"text": self._t(chat_id, "btn_dl_4k"), "callback_data": f"dl:{media.id}:best"},
                {"text": self._t(chat_id, "btn_dl_1080"), "callback_data": f"dl:{media.id}:1080"},
            ])
            rows.append([
                {"text": self._t(chat_id, "btn_dl_720"), "callback_data": f"dl:{media.id}:720"},
                {"text": self._t(chat_id, "btn_dl_480"), "callback_data": f"dl:{media.id}:480"},
            ])

        rows.append([{"text": self._t(chat_id, "btn_back"), "callback_data": "menu"}])
        caption = "\n".join(lines)
        markup = {"inline_keyboard": rows}

        poster = next((a.remote_url for a in bundle.artwork if a.kind == "poster" and a.remote_url), None)
        if poster:
            try:
                self.api.send_photo(chat_id, poster, caption, reply_markup=markup)
                return
            except Exception:  # noqa: BLE001 — fallback cleanly to text message
                pass
        self.api.send_message(chat_id, caption, reply_markup=markup)

    def _send_episode_download_options(self, chat_id: int, media_id: str, episode_id: str) -> None:
        media = self.engine.media_repo.get_media_item(media_id)
        ep = self.engine.media_repo.get_episode(episode_id)
        if media is None or ep is None:
            self.api.send_message(chat_id, self._t(chat_id, "not_found"))
            return

        title = _esc_md(f"{media.display_title} · {ep.identity_code}")
        rows: list[list[dict[str, str]]] = []
        ready_file = self._find_ready_file(media_id, episode_id)
        if ready_file is not None:
            _mf, path = ready_file
            rows.append([
                {
                    "text": f"{self._t(chat_id, 'btn_instant_dl')} ({_fmt_bytes(path.stat().st_size)})",
                    "callback_data": f"dle:{media_id}:{episode_id}:instant",
                }
            ])
        rows.append([
            {"text": self._t(chat_id, "btn_dl_4k"), "callback_data": f"dle:{media_id}:{episode_id}:best"},
            {"text": self._t(chat_id, "btn_dl_1080"), "callback_data": f"dle:{media_id}:{episode_id}:1080"},
        ])
        rows.append([
            {"text": self._t(chat_id, "btn_dl_720"), "callback_data": f"dle:{media_id}:{episode_id}:720"},
            {"text": self._t(chat_id, "btn_dl_480"), "callback_data": f"dle:{media_id}:{episode_id}:480"},
        ])
        rows.append([{"text": self._t(chat_id, "btn_back"), "callback_data": f"item:{media_id}"}])
        self.api.send_message(
            chat_id,
            f"📺 *{title}*\nChoose download quality:",
            reply_markup={"inline_keyboard": rows},
        )

    def _find_ready_file(self, media_id: str, episode_id: str | None) -> tuple[Any, Path] | None:
        for f in self.engine.library.list_files(media_item_id=media_id):
            if f.episode_id == episode_id:
                resolved = resolve_local_media_file_path(f, self.engine.library_root)
                if resolved is not None and resolved.is_file():
                    return f, resolved
        return None

    def _deliver_ready_file(
        self,
        chat_id: int,
        title: str,
        file_record: Any,
        file_path: Path,
        *,
        status_msg_id: int | None = None,
    ) -> None:
        size = int(file_path.stat().st_size)
        size_str = _fmt_bytes(size)
        safe_title = _esc_md(title)
        safe_filename = f"{safe_title[:60].replace('/', '_')}.mp4"

        if size <= self.config.max_upload_bytes:
            if status_msg_id is not None:
                try:
                    self.api.edit_message_text(
                        chat_id,
                        status_msg_id,
                        self._t(chat_id, "uploading", title=safe_title, size=size_str),
                    )
                except Exception:  # noqa: BLE001
                    pass
            self.api.send_document(
                chat_id,
                file_path,
                filename=safe_filename,
                caption=f"🎬 *{safe_title}*\n📦 `{size_str}` · MP4",
            )
            return

        limit_str = _fmt_bytes(self.config.max_upload_bytes)
        if self.config.public_base_url:
            dl_url = f"{self.config.public_base_url}/api/v1/media-files/{file_record.id}/download"
            text = self._t(chat_id, "ready_link", title=safe_title, size=size_str, limit=limit_str)
            markup = {
                "inline_keyboard": [
                    [{"text": f"{self._t(chat_id, 'dl_button')} ({size_str})", "url": dl_url}],
                    [{"text": self._t(chat_id, "btn_back"), "callback_data": "menu"}],
                ]
            }
        else:
            text = self._t(chat_id, "ready_no_url", title=safe_title, size=size_str, limit=limit_str)
            markup = self._home_keyboard(chat_id)

        if status_msg_id is not None:
            try:
                self.api.edit_message_text(chat_id, status_msg_id, text, reply_markup=markup)
                return
            except Exception:  # noqa: BLE001
                pass
        self.api.send_message(chat_id, text, reply_markup=markup)

    def _start_download(
        self,
        chat_id: int,
        *,
        media_id: str,
        episode_id: str | None,
        quality: str,
    ) -> None:
        media = self.engine.media_repo.get_media_item(media_id)
        if media is None:
            self.api.send_message(chat_id, self._t(chat_id, "not_found"))
            return
        ep = self.engine.media_repo.get_episode(episode_id) if episode_id else None
        title = (
            f"{media.display_title} - {ep.identity_code}" if ep is not None else media.display_title
        )

        # 1. Instant delivery if already cached on disk
        ready = self._find_ready_file(media_id, episode_id)
        if ready is not None:
            mf, path = ready
            self._deliver_ready_file(chat_id, title, mf, path)
            return

        # 2. Enqueue anonymously using the engine's download worker
        req_q = "best" if quality in ("instant", "auto", "best", "4k") else quality
        existing = self.engine.job_repo.find_active_duplicate(
            media_id, episode_id=episode_id, requested_quality=req_q
        )
        if existing is not None:
            job_id = existing.id
        else:
            account = _select_shared_pool_account(self.engine, media_id, episode_id=episode_id)
            source_url = (ep.canonical_url if ep and ep.canonical_url else media.canonical_url) or ""
            if account is None or not source_url:
                self.api.send_message(
                    chat_id,
                    self._t(chat_id, "unavailable"),
                    reply_markup=self._home_keyboard(chat_id),
                )
                return
            target_path = str(self.engine.library.target_path_for(media, ep))
            job, _ = self.engine.queue.enqueue_item(
                media_item_id=media.id,
                episode_id=ep.id if ep else None,
                content_type=media.content_type,
                title=title,
                source_url=source_url,
                requested_quality=req_q,
                assigned_account_id=account.id,
                target_path=target_path,
            )
            job_id = job.id

        if not self.engine.runner.is_running:
            self.engine.runner.start(once=False)

        q_label = "4K / Best" if req_q == "best" else f"{req_q}p"
        status_msg = self.api.send_message(
            chat_id,
            self._t(chat_id, "preparing", title=_esc_md(title), quality=q_label),
        )
        msg_id = int(status_msg.get("message_id", 0)) if isinstance(status_msg, dict) else None

        if self._sync_downloads:
            self._watch_job_and_deliver(chat_id, job_id, title, q_label, msg_id, max_wait_s=5.0)
        else:
            threading.Thread(
                target=self._watch_job_and_deliver,
                args=(chat_id, job_id, title, q_label, msg_id),
                daemon=True,
                name=f"tg-dl-{job_id[:8]}",
            ).start()

    def _watch_job_and_deliver(
        self,
        chat_id: int,
        job_id: str,
        title: str,
        q_label: str,
        msg_id: int | None,
        *,
        max_wait_s: float = 3600.0,
    ) -> None:
        deadline = time.monotonic() + max_wait_s
        last_pct = -10.0
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            job = self.engine.queue.get_job(job_id)
            if job is None:
                return
            st = getattr(job.status, "value", str(job.status))
            if st == JobStatus.COMPLETED.value:
                ready = self._find_ready_file(job.media_item_id, job.episode_id)
                if ready is not None:
                    self._deliver_ready_file(
                        chat_id, title, ready[0], ready[1], status_msg_id=msg_id
                    )
                    return
                break
            if st in (JobStatus.FAILED.value, JobStatus.CANCELLED.value):
                break
            pct = float(job.progress_percent or 0.0)
            if msg_id and pct >= last_pct + 15.0:
                last_pct = pct
                try:
                    self.api.edit_message_text(
                        chat_id,
                        msg_id,
                        self._t(chat_id, "progress", title=_esc_md(title), quality=q_label, pct=pct),
                    )
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(0.05 if self._sync_downloads else 2.5)

        fail_text = self._t(chat_id, "failed")
        if msg_id:
            try:
                self.api.edit_message_text(
                    chat_id, msg_id, fail_text, reply_markup=self._home_keyboard(chat_id)
                )
                return
            except Exception:  # noqa: BLE001
                pass
        self.api.send_message(chat_id, fail_text, reply_markup=self._home_keyboard(chat_id))

    def poll_once(self) -> int:
        updates = self.api.get_updates(offset=self._offset, timeout=self.config.poll_timeout)
        for upd in updates:
            uid = int(upd.get("update_id", 0))
            if uid:
                self._offset = uid + 1
            self.handle_update(upd)
        return len(updates)

    def run_forever(self) -> None:
        me = self.api.get_me()
        username = me.get("username") or "bot"
        logger.info("KhDiamond download bot started as @%s", username)
        print(f"KhDiamond Download Bot running as @{username} (Press Ctrl+C to stop)")
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except KeyboardInterrupt:
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning("polling error (%s); retrying in 3s", type(exc).__name__)
                time.sleep(3)

    def stop(self) -> None:
        self._stop_event.set()
        self.api.close()


def serialize_keyboard(markup: dict[str, Any]) -> str:
    return json.dumps(markup, ensure_ascii=False)
