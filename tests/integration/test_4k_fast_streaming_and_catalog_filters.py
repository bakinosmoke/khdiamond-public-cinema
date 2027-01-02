"""Integration tests for 4K/auto quality selection, fast master-variant switching,
in-memory segment caching, and catalog sort/rating/on-disk filters.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from khdiamon.core import CoreEngine
from khdiamon.core.models import (
    AccessState,
    AccountStatus,
    FileVerificationStatus,
    MediaFile,
)
from khdiamon.interfaces.api.app import create_app
from khdiamon.interfaces.api.routes.streaming import (
    extract_available_tiers,
    normalize_quality_tier,
)
from khdiamon.network import _pick_variant

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def _setup_app(tmp_path: Path):
    db_path = tmp_path / "cinema_4k_test.db"
    lib_root = tmp_path / "KhDiamond_Library"
    vault_path = tmp_path / "vault.json"
    engine = CoreEngine(db_path=db_path, library_root=lib_root, vault_path=vault_path)
    app = create_app(engine=engine, token="test-owner-token")
    return engine, app, lib_root


def test_4k_and_cinemascope_variant_selection():
    variants = [
        (12_000_000, "3840x1606", "https://stream.khdiamond.net/2160/index.m3u8"),
        (5_500_000, "1920x800", "https://stream.khdiamond.net/1080/index.m3u8"),
        (2_500_000, "1280x534", "https://stream.khdiamond.net/720/index.m3u8"),
        (900_000, "854x356", "https://stream.khdiamond.net/480/index.m3u8"),
    ]
    assert _pick_variant(variants, "auto")[1] == "3840x1606"
    assert _pick_variant(variants, "4k")[1] == "3840x1606"
    assert _pick_variant(variants, "2160")[1] == "3840x1606"
    assert _pick_variant(variants, "1080")[1] == "1920x800"
    assert _pick_variant(variants, "720")[1] == "1280x534"
    assert _pick_variant(variants, "480")[1] == "854x356"

    assert normalize_quality_tier("3840x1606") == "2160"
    assert normalize_quality_tier("1920x800") == "1080"
    assert normalize_quality_tier("1280x534") == "720"
    assert extract_available_tiers(["3840x1606", "1920x800", "1280x534", "854x356"]) == [
        "2160",
        "1080",
        "720",
        "480",
    ]


def test_fast_master_variant_switch_and_ram_segment_cache(tmp_path: Path):
    engine, app, _ = _setup_app(tmp_path)
    try:
        movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        acct = engine.accounts.enroll_account("pool4k@example.com", "Pw12345!", label="4KPool")
        engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)
        engine.access.record_access(acct.id, movie.media.id, access_state=AccessState.IN_LIBRARY)

        seg_fetch_calls = 0

        class _FakeResp:
            def __init__(self, text: str = "", content: bytes = b"", url: str = ""):
                self.status_code = 200
                self.text = text
                self.content = content
                self.url = url

        class _FakeSession:
            def get(self, url: str, headers=None, timeout=40):
                nonlocal seg_fetch_calls
                if url.endswith("1080.m3u8"):
                    body = (
                        "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n"
                        "#EXTINF:5.000,\nhttps://stream.khdiamond.net/1080/seg0.ts\n"
                        "#EXT-X-ENDLIST\n"
                    )
                    return _FakeResp(text=body, url=url)
                seg_fetch_calls += 1
                return _FakeResp(content=b"\x47" + (b"\x22" * 187), url=url)

        full_resolve_calls = 0

        def _fake_resolve(*args, **kwargs):
            nonlocal full_resolve_calls
            full_resolve_calls += 1
            return {
                "post": "777",
                "title": "4K Feature",
                "quality": "3840x2160",
                "available_qualities": ["3840x2160", "1920x1080", "1280x720"],
                "master_variants": [
                    (14_000_000, "3840x2160", "https://stream.khdiamond.net/2160.m3u8"),
                    (6_000_000, "1920x1080", "https://stream.khdiamond.net/1080.m3u8"),
                ],
                "bandwidth": 14_000_000,
                "segments": [
                    "https://stream.khdiamond.net/2160/seg0.ts",
                    "https://stream.khdiamond.net/2160/seg1.ts",
                ],
                "segment_durations": [6.0, 6.0],
                "duration_seconds": 12.0,
                "stream_token": "tok-4k",
                "embed_referer": "https://khdiamond.net/embed/777",
            }

        with (
            TestClient(app) as client,
            patch.object(engine.session_pool, "get_session", return_value=_FakeSession()),
            patch(
                "khdiamon.interfaces.api.routes.streaming.resolve_episode",
                side_effect=_fake_resolve,
            ),
            patch("khdiamon.interfaces.api.routes.streaming._CffiAsyncSession", None),
        ):
            # 1. Request auto (resolves 4K / 2160p)
            r_4k = client.get(
                f"/api/v1/stream/media/{movie.media.id}/playlist.m3u8?quality=auto"
            )
            assert r_4k.status_code == 200
            assert r_4k.headers["X-KhDiamond-Resolved-Quality"] == "2160"
            assert r_4k.headers["X-KhDiamond-Available-Qualities"] == "2160,1080,720"
            assert full_resolve_calls == 1

            # 2. Switch quality to 1080p -> uses cached master variants WITHOUT calling resolve_episode!
            r_1080 = client.get(
                f"/api/v1/stream/media/{movie.media.id}/playlist.m3u8?quality=1080"
            )
            assert r_1080.status_code == 200
            assert r_1080.headers["X-KhDiamond-Resolved-Quality"] == "1080"
            assert full_resolve_calls == 1

            # 3. Playback info exposes cached available_qualities
            info = client.get(f"/api/v1/stream/media/{movie.media.id}/info").json()
            assert info["available_qualities"] == ["2160", "1080", "720"]

            # 4. Segment RAM cache: first request is MISS, second request is instant RAM HIT
            seg_url = [
                ln.strip() for ln in r_4k.text.splitlines() if ln.strip().endswith(".ts")
            ][0]
            s1 = client.get(seg_url)
            assert s1.status_code == 200
            assert s1.headers["X-KhDiamond-Segment-Cache"] == "MISS"
            assert seg_fetch_calls == 1

            s2 = client.get(seg_url)
            assert s2.status_code == 200
            assert s2.headers["X-KhDiamond-Segment-Cache"] == "HIT"
            assert seg_fetch_calls == 1
    finally:
        engine.close()


def test_catalog_sort_min_rating_and_on_disk_library_filter(tmp_path: Path):
    engine, app, lib_root = _setup_app(tmp_path)
    try:
        movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        acct = engine.accounts.enroll_account("cat@example.com", "Pw12345!", label="Cat")
        engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)
        engine.access.record_access(acct.id, movie.media.id, access_state=AccessState.IN_LIBRARY)

        # Register 1 real file on disk and 1 missing file record
        real_path = lib_root / "Movies" / "Haikyu.mp4"
        real_path.parent.mkdir(parents=True, exist_ok=True)
        real_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)

        engine.file_repo.upsert(
            MediaFile(
                media_item_id=movie.media.id,
                file_path=str(real_path),
                file_size_bytes=88,
                quality="1080",
                container="mp4",
                verification_status=FileVerificationStatus.VERIFIED,
            )
        )
        engine.file_repo.upsert(
            MediaFile(
                media_item_id=movie.media.id,
                file_path=str(lib_root / "Movies" / "MissingGhost.mp4"),
                file_size_bytes=999,
                quality="720",
                container="mp4",
                verification_status=FileVerificationStatus.MISSING,
            )
        )

        with TestClient(app) as client:
            assert client.get("/api/v1/library").json()["total"] == 2
            only_disk = client.get("/api/v1/library?on_disk_only=true").json()
            assert only_disk["total"] == 1
            assert only_disk["files"][0]["exists_on_disk"] is True

            assert client.get("/api/v1/catalog?sort=rating&local_only=true").json()["total"] == 1
            assert client.get("/api/v1/catalog?min_rating=9.9").json()["total"] == 0
    finally:
        engine.close()
