"""Integration tests for SabayFlix multi-platform account enrollment, sync, and catalog filtering."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from khdiamon.core import CoreEngine
from khdiamon.core.models import AccessState, AccountStatus
from khdiamon.interfaces.api.app import create_app
from khdiamon.providers.sabayflix import SabayFlixClient, normalize_sabayflix_film

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
TEST_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyMSIsImV4cCI6MTk5OTk5OTk5OX0.sig1234567890"


def _setup_app(tmp_path: Path):
    engine = CoreEngine(
        db_path=tmp_path / "multi_platform.db",
        library_root=tmp_path / "KhDiamond_Library",
        vault_path=tmp_path / "vault.json",
    )
    app = create_app(engine=engine, token="test-owner-token")
    return engine, app


def test_normalize_sabayflix_film():
    raw = {
        "hash": "sf-abc123",
        "title": "ស្នេហាឆ្លងភព",
        "english_title": "Across The Stars",
        "release_year": 2026,
        "duration": "118 min",
        "imdb_rating": 8.4,
        "poster_url": "/uploads/posters/across.jpg",
        "cover_url": "https://cdn-sg.sf-api.net/images/across-cover.jpg",
        "inCategory": {"id": 17, "name": "Action||វ៉ៃគ្នាបាញ់ប្រហារ"},
        "movie_genre": ["Sci-Fi"],
        "haveFilmActors": [{"hasActor": {"name": "Francis Ng", "image_url": "images/actor1.jpg"}}],
        "description": "A Khmer sci-fi cinema feature.",
    }
    norm = normalize_sabayflix_film(raw)
    assert norm is not None
    assert norm["source_site"] == "sabayflix"
    assert norm["source_id"] == "sf-abc123"
    assert norm["title_khmer"] == "ស្នេហាឆ្លងភព"
    assert norm["title_english"] == "Across The Stars"
    assert norm["year"] == 2026
    assert norm["runtime_minutes"] == 118
    assert norm["imdb_rating"] == 8.4
    assert norm["poster_url"] == "https://www.sabayflix.net/uploads/posters/across.jpg"
    assert norm["backdrop_url"] == "https://cdn-sg.sf-api.net/images/across-cover.jpg"
    assert norm["genres"] == ["វ៉ៃគ្នាបាញ់ប្រហារ · Action", "Sci-Fi"]
    assert norm["cast"][0]["name"] == "Francis Ng"
    assert norm["cast"][0]["profile_url"] == "https://cdn-sg.sf-api.net/images/actor1.jpg"


def test_multi_platform_accounts_sabayflix_sync_and_catalog_filter(tmp_path: Path):
    engine, app = _setup_app(tmp_path)
    try:
        # 1. Seed 1 KhDiamond movie + 1 KhDiamond account
        kh_movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        kh_acct = engine.accounts.enroll_account(
            "owner@example.com", "KhPass123!", provider="khdiamond", label="KH-1"
        )
        engine.accounts.record_auth_outcome(kh_acct.id, status=AccountStatus.VALID)
        engine.access.record_access(
            kh_acct.id, kh_movie.media.id, access_state=AccessState.IN_LIBRARY
        )

        fake_sf_films = [
            {
                "hash": "sf-film-01",
                "title": "រឿងសប្បាយហ្វ្លិក",
                "english_title": "SabayFlix Premiere",
                "release_year": 2026,
                "duration": 105,
                "imdb_rating": 8.7,
                "poster_url": "https://cdn.sabayflix.net/p1.jpg",
                "movie_genre": "Action, Thriller",
                "description": "Synced from authorized SabayFlix account.",
            }
        ]

        with (
            TestClient(app) as client,
            patch.object(SabayFlixClient, "login", return_value=TEST_JWT),
            patch.object(SabayFlixClient, "sync_all_films", return_value=fake_sf_films),
        ):
            adm_tok = client.post(
                "/api/v1/auth/admin/unlock", json={"password": "1122"}
            ).json()["token"]
            adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

            # 2. Enroll a SabayFlix account using the SAME email (no hash collision!) with auto_sync=True
            r_create = client.post(
                "/api/v1/accounts",
                headers=adm_hdr,
                json={
                    "email": "owner@example.com",
                    "password": "SfPassword99!",
                    "provider": "sabayflix",
                    "label": "SF-Main",
                    "auto_sync": True,
                },
            )
            assert r_create.status_code == 200
            created = r_create.json()
            assert created["provider"] == "sabayflix"
            assert created["sync"]["synced"] is True
            assert created["sync"]["synced_items"] == 1

            # 3. Admin can filter accounts by provider
            kh_list = client.get("/api/v1/accounts?provider=khdiamond", headers=adm_hdr).json()["accounts"]
            sf_list = client.get("/api/v1/accounts?provider=sabayflix", headers=adm_hdr).json()["accounts"]
            assert len(kh_list) == 1
            assert len(sf_list) == 1
            assert sf_list[0]["provider"] == "sabayflix"

            # 4. Public catalog shows BOTH platforms and supports provider=khdiamond / provider=sabayflix
            all_cat = client.get("/api/v1/catalog").json()
            assert all_cat["total"] == 2
            sites = {item["source_site"] for item in all_cat["items"]}
            assert sites == {"khdiamond", "sabayflix"}

            sf_only = client.get("/api/v1/catalog?provider=sabayflix").json()
            assert sf_only["total"] == 1
            assert sf_only["items"][0]["source_site"] == "sabayflix"
            assert sf_only["items"][0]["poster_url"] == "https://cdn.sabayflix.net/p1.jpg"

            kh_only = client.get("/api/v1/catalog?provider=khdiamond").json()
            assert kh_only["total"] == 1
            assert kh_only["items"][0]["source_site"] == "khdiamond"

            # 5. Public summary reports per-platform counts
            summary = client.get("/api/v1/public/summary").json()
            assert summary["by_provider"]["khdiamond"] == 1
            assert summary["by_provider"]["sabayflix"] == 1

            # 6. SabayFlix title supports filtered genres, live HLS playlist + segment proxy, and MP4 download queue
            sf_genres = client.get("/api/v1/genres?provider=sabayflix&active_only=true").json()["genres"]
            assert any(g["name"] == "Action" for g in sf_genres)

            sf_id = sf_only["items"][0]["id"]
            sf_info = client.get(f"/api/v1/stream/media/{sf_id}/info")
            assert sf_info.status_code == 200
            assert sf_info.json()["can_live_stream"] is True

            fake_sf_ep = {
                "post": "sf-film-01",
                "quality": "1920x1080",
                "available_qualities": ["1920x1080", "1280x720"],
                "master_variants": [
                    (8000000, "1920x1080", "https://cdn-sg.sf-api.net/hls/1080.m3u8"),
                    (4000000, "1280x720", "https://cdn-sg.sf-api.net/hls/720.m3u8"),
                ],
                "bandwidth": 8000000,
                "segments": ["https://cdn-sg.sf-api.net/hls/seg_0000.png"],
                "segment_durations": [6.0],
                "discontinuities": [],
                "duration_seconds": 6.0,
                "embed_referer": "https://www.sabayflix.net/",
                "origin": "https://www.sabayflix.net",
            }
            with (
                patch(
                    "khdiamon.providers.sabayflix.resolve_sabayflix_episode",
                    return_value=fake_sf_ep,
                ),
                patch(
                    "khdiamon.core.downloader.worker.download_episode",
                    side_effect=lambda ep, dest, *_a, **_kw: (
                        dest.parent.mkdir(parents=True, exist_ok=True),
                        dest.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512),
                        520.0,
                    )[-1],
                ),
            ):
                sf_pl = client.get(f"/api/v1/stream/media/{sf_id}/playlist.m3u8?quality=1080")
                assert sf_pl.status_code == 200
                assert "#EXTM3U" in sf_pl.text
                assert sf_pl.headers.get("X-KhDiamond-Resolved-Quality") == "1080"
                assert "1080,720" in (sf_pl.headers.get("X-KhDiamond-Available-Qualities") or "")

                # Prepare & execute background MP4 download for SabayFlix title via DownloadWorker
                engine.runner.config.min_free_mb = 0
                job, _ = engine.queue.enqueue_item(
                    media_item_id=sf_id,
                    episode_id=None,
                    content_type=engine.media_repo.get_media_item(sf_id).content_type,
                    title="SabayFlix Premiere",
                    source_url="https://www.sabayflix.net/film/sf-film-01",
                    requested_quality="1080",
                    assigned_account_id=sf_list[0]["id"],
                    target_path=str(tmp_path / "KhDiamond_Library" / "Movies" / "sf.mp4"),
                )
                processed = engine.runner.run(once=True)
                assert processed == 1
                done_job = engine.queue.get_job(job.id)
                assert done_job is not None and done_job.status.value == "completed"
                refreshed_sf = engine.accounts.get_account(sf_list[0]["id"])
                assert refreshed_sf is not None and refreshed_sf.status == AccountStatus.VALID

            # Artwork proxy rejects non-allowlisted hosts and proxies allowlisted images cleanly
            bad_art = client.get("/api/v1/artwork/proxy?url=https://evil.example.com/p.jpg")
            assert bad_art.status_code == 400
    finally:
        engine.close()


def test_sabayflix_drama_movie_type_and_lazy_series_episode_enrichment(tmp_path: Path):
    from khdiamon.core.models import ContentType, MediaItem, MediaState, TVSeries

    # 1. A standalone movie in a "Drama" category must stay ContentType.MOVIE (not misclassified as TV_SERIES)
    drama_movie = normalize_sabayflix_film(
        {
            "hash": "sf-drama-movie",
            "title": "ស្នេហ៍ក្នុងភ្លៀង",
            "category": "Drama",
            "inCategory": {"name": "Drama||រឿងមនោសញ្ចេតនា"},
        }
    )
    assert drama_movie is not None
    assert drama_movie["content_type"] == ContentType.MOVIE

    # 2. A SabayFlix TV_SERIES initially stored with 0 episodes lazily hydrates seasons/episodes on GET /media/{id}
    engine, app = _setup_app(tmp_path)
    try:
        sf_acct = engine.accounts.enroll_account(
            "sf_viewer", "SfPass123!", provider="sabayflix", label="SF-Series"
        )
        engine.accounts.record_auth_outcome(sf_acct.id, status=AccountStatus.VALID)
        series_saved, _ = engine.media_repo.upsert_series(
            TVSeries(
                media=MediaItem(
                    content_type=ContentType.TV_SERIES,
                    source_site="sabayflix",
                    source_id="LhT2kFAdEWcG",
                    canonical_url="https://www.sabayflix.net/series/LhT2kFAdEWcG",
                    title_khmer="ល្បែងមរណៈ វគ្គ1",
                    availability_state=MediaState.IN_ACCOUNT_LIBRARY,
                )
            )
        )
        engine.access.record_access(
            sf_acct.id, series_saved.media.id, access_state=AccessState.IN_LIBRARY
        )

        fake_detail = {
            "hash": "LhT2kFAdEWcG",
            "title": "ល្បែងមរណៈ វគ្គ1",
            "inCategory": {"name": "TV Series||រឿងភាគ"},
            "movie_genre": ["Thriller||រន្ធត់"],
            "haveSeasons": [
                {
                    "number": 1,
                    "haveEpisodes": [
                        {"number": 1, "hash": "ep-1", "title": "Red Light, Green Light", "duration": 60},
                        {"number": 2, "hash": "ep-2", "title": "Hell", "duration": 63},
                    ],
                }
            ],
        }
        with (
            TestClient(app) as client,
            patch.object(SabayFlixClient, "login", return_value=TEST_JWT),
            patch.object(SabayFlixClient, "get_film_detail", return_value=fake_detail),
        ):
            res = client.get(f"/api/v1/media/{series_saved.media.id}")
            assert res.status_code == 200
            body = res.json()
            assert len(body["seasons"]) == 1
            assert len(body["episodes"]) == 2
            assert body["episodes"][0]["identity_code"] == "S01E01"
            assert any("Thriller" in g["name"] for g in body["genres"])
    finally:
        engine.close()
