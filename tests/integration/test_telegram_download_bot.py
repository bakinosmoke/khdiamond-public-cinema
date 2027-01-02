"""Integration tests for the anonymous download-only Telegram cinema bot."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from khdiamon.cli.main import main as cli_main
from khdiamon.core import CoreEngine
from khdiamon.core.models import (
    AccessState,
    AccountStatus,
    FileVerificationStatus,
    MediaFile,
)
from khdiamon.interfaces.telegram import BotConfig, KhDiamondDownloadBot

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


class _FakeTelegramApi:
    """In-memory Telegram Bot API mock recording all outbound messages, photos, and uploads."""

    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.edits: list[dict] = []
        self.photos: list[dict] = []
        self.documents: list[dict] = []
        self.callbacks: list[str] = []
        self._msg_seq = 100

    def get_me(self) -> dict:
        return {"id": 1, "username": "khdiamond_test_bot"}

    def get_updates(self, offset=None, timeout=25) -> list[dict]:
        return []

    def send_message(self, chat_id: int, text: str, *, reply_markup=None, parse_mode="Markdown") -> dict:
        self._msg_seq += 1
        rec = {"message_id": self._msg_seq, "chat_id": chat_id, "text": text, "reply_markup": reply_markup}
        self.messages.append(rec)
        return rec

    def edit_message_text(self, chat_id: int, message_id: int, text: str, *, reply_markup=None, parse_mode="Markdown") -> dict:
        rec = {"message_id": message_id, "chat_id": chat_id, "text": text, "reply_markup": reply_markup}
        self.edits.append(rec)
        return rec

    def send_photo(self, chat_id: int, photo_url: str, caption: str, *, reply_markup=None, parse_mode="Markdown") -> dict:
        self._msg_seq += 1
        rec = {
            "message_id": self._msg_seq,
            "chat_id": chat_id,
            "photo_url": photo_url,
            "caption": caption,
            "reply_markup": reply_markup,
        }
        self.photos.append(rec)
        return rec

    def answer_callback_query(self, callback_id: str, text: str = "") -> bool:
        self.callbacks.append(callback_id)
        return True

    def send_document(self, chat_id: int, file_path: Path, *, filename: str, caption: str = "", parse_mode="Markdown") -> dict:
        self._msg_seq += 1
        rec = {
            "message_id": self._msg_seq,
            "chat_id": chat_id,
            "file_path": str(file_path),
            "filename": filename,
            "caption": caption,
            "size": file_path.stat().st_size,
        }
        self.documents.append(rec)
        return rec

    def close(self) -> None:
        pass


def _setup_engine(tmp_path: Path):
    engine = CoreEngine(
        db_path=tmp_path / "bot_test.db",
        library_root=tmp_path / "KhDiamond_Library",
        vault_path=tmp_path / "vault.json",
    )
    movie = engine.metadata.ingest_html_file(
        FIXTURES_DIR / "dooplay_movie_haikyu.html",
        page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
    )
    acct = engine.accounts.enroll_account("secret-pool@example.com", "UltraSecret99!", label="Pool")
    engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)
    engine.access.record_access(acct.id, movie.media.id, access_state=AccessState.IN_LIBRARY)
    return engine, movie


def test_bot_start_bilingual_search_detail_and_zero_exposure(tmp_path: Path):
    engine, movie = _setup_engine(tmp_path)
    api = _FakeTelegramApi()
    bot = KhDiamondDownloadBot(
        engine,
        BotConfig(token="123:TEST", public_base_url="https://cinema.example.com"),
        api=api,
        sync_downloads=True,
    )
    try:
        # 1. /start shows English welcome & menu
        bot.handle_update({"message": {"chat": {"id": 42}, "text": "/start"}})
        assert len(api.messages) == 1
        assert "KhDiamond Free Cinema Bot" in api.messages[-1]["text"]

        # 2. Toggle language to Khmer
        bot.handle_update(
            {"callback_query": {"id": "cb1", "message": {"chat": {"id": 42}}, "data": "lang:toggle"}}
        )
        assert "ទាញយកភាពយន្តខ្មែរ" in api.messages[-1]["text"]

        # 3. Plain-text search finds the movie
        bot.handle_update({"message": {"chat": {"id": 42}, "text": "Haikyu"}})
        kb = api.messages[-1]["reply_markup"]["inline_keyboard"]
        assert any(btn.get("callback_data") == f"item:{movie.media.id}" for row in kb for btn in row)

        # 4. Opening item detail offers 4K/Best, 1080p, 720p, 480p buttons
        bot.handle_update(
            {"callback_query": {"id": "cb2", "message": {"chat": {"id": 42}}, "data": f"item:{movie.media.id}"}}
        )
        detail_out = api.photos[-1] if api.photos else api.messages[-1]
        all_cbs = [
            btn.get("callback_data", "")
            for row in detail_out["reply_markup"]["inline_keyboard"]
            for btn in row
        ]
        assert f"dl:{movie.media.id}:best" in all_cbs
        assert f"dl:{movie.media.id}:1080" in all_cbs
        assert f"dl:{movie.media.id}:720" in all_cbs

        # 5. Strict zero-exposure check across all outbound bot text
        combined_text = "\n".join(
            [m["text"] for m in api.messages] + [p["caption"] for p in api.photos]
        )
        for forbidden in (
            "secret-pool@example.com",
            "UltraSecret99!",
            "khdiamond.net",
            "shared account",
            "Admin",
            "KhDiamond_Library",
        ):
            assert forbidden.lower() not in combined_text.lower()
    finally:
        bot.stop()
        engine.close()


def test_bot_instant_upload_small_file_and_direct_link_for_large_file(tmp_path: Path):
    engine, movie = _setup_engine(tmp_path)
    mp4 = engine.library_root / "Movies" / "Haikyu.mp4"
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"X" * 2048)

    mf = engine.file_repo.upsert(
        MediaFile(
            media_item_id=movie.media.id,
            file_path=str(mp4),
            file_size_bytes=mp4.stat().st_size,
            quality="1080",
            container="mp4",
            verification_status=FileVerificationStatus.VERIFIED,
        )
    )

    try:
        # Case A: File fits under max_upload_bytes -> uploaded directly via sendDocument
        api_small = _FakeTelegramApi()
        bot_small = KhDiamondDownloadBot(
            engine,
            BotConfig(token="123:TEST", max_upload_bytes=10 * 1024 * 1024),
            api=api_small,
            sync_downloads=True,
        )
        bot_small.handle_update(
            {"callback_query": {"id": "cb3", "message": {"chat": {"id": 7}}, "data": f"dl:{movie.media.id}:instant"}}
        )
        assert len(api_small.documents) == 1
        assert api_small.documents[0]["filename"].endswith(".mp4")
        assert api_small.documents[0]["size"] == mp4.stat().st_size

        # Case B: File exceeds max_upload_bytes -> sends high-speed direct MP4 download link
        api_large = _FakeTelegramApi()
        bot_large = KhDiamondDownloadBot(
            engine,
            BotConfig(
                token="123:TEST",
                public_base_url="https://cinema.example.com",
                max_upload_bytes=512,
            ),
            api=api_large,
            sync_downloads=True,
        )
        bot_large.handle_update(
            {"callback_query": {"id": "cb4", "message": {"chat": {"id": 8}}, "data": f"dl:{movie.media.id}:instant"}}
        )
        assert len(api_large.documents) == 0
        assert len(api_large.messages) == 1
        kb = api_large.messages[-1]["reply_markup"]["inline_keyboard"]
        assert kb[0][0]["url"] == f"https://cinema.example.com/api/v1/media-files/{mf.id}/download"
    finally:
        engine.close()


def test_bot_enqueues_uncached_movie_anonymously(tmp_path: Path):
    engine, movie = _setup_engine(tmp_path)
    api = _FakeTelegramApi()
    bot = KhDiamondDownloadBot(
        engine,
        BotConfig(token="123:TEST"),
        api=api,
        sync_downloads=False,
    )
    try:
        with (
            patch.object(engine.runner, "start", return_value=True) as mock_start,
            patch.object(bot, "_watch_job_and_deliver", return_value=None),
        ):
            bot.handle_update(
                {
                    "callback_query": {
                        "id": "cb5",
                        "message": {"chat": {"id": 9}},
                        "data": f"dl:{movie.media.id}:best",
                    }
                }
            )
            mock_start.assert_called_once()
            jobs = engine.queue.list_jobs()
            assert len(jobs) == 1
            assert jobs[0].requested_quality == "best"
            assert "4K / Best" in api.messages[-1]["text"]
    finally:
        bot.stop()
        engine.close()


def test_cli_bot_run_missing_token_returns_error(monkeypatch, capsys):
    monkeypatch.delenv("KHDIAMOND_TELEGRAM_BOT_TOKEN", raising=False)
    rc = cli_main(["bot", "run", "--once"])
    assert rc == 1
    assert "KHDIAMOND_TELEGRAM_BOT_TOKEN" in capsys.readouterr().out
