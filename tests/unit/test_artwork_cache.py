"""Tests for artwork_cache and /api/v1/artwork/proxy WebP resize, RAM/disk cache, and ETag 304."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from khdiamon.core import CoreEngine
from khdiamon.core.models import Artwork
from khdiamon.interfaces.api import artwork_cache
from khdiamon.interfaces.api.app import create_app


def _make_sample_jpeg(width: int = 1200, height: int = 1800) -> bytes:
    from PIL import Image

    im = Image.new("RGB", (width, height), color=(210, 120, 60))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def test_artwork_cache_helpers_and_tmdb_rewrite():
    assert artwork_cache.bucket_artwork_width(None) == 0
    assert artwork_cache.bucket_artwork_width(0) == 0
    assert artwork_cache.bucket_artwork_width(120) == 160
    assert artwork_cache.bucket_artwork_width(360) == 360
    assert artwork_cache.bucket_artwork_width(500) == 600
    assert artwork_cache.bucket_artwork_width(2400) == 1280

    assert (
        artwork_cache.rewrite_upstream_url(
            "https://image.tmdb.org/t/p/original/abc.jpg", 1280
        )
        == "https://image.tmdb.org/t/p/w1280/abc.jpg"
    )
    assert (
        artwork_cache.rewrite_upstream_url(
            "https://image.tmdb.org/t/p/original/abc.jpg", 480
        )
        == "https://image.tmdb.org/t/p/w780/abc.jpg"
    )
    assert (
        artwork_cache.rewrite_upstream_url(
            "https://image.tmdb.org/t/p/w300/lowres.jpg", 480
        )
        == "https://image.tmdb.org/t/p/w780/lowres.jpg"
    )

    arts = [
        Artwork(media_item_id="m1", kind="poster", remote_url="https://khdiamond.net/full.jpg"),
        Artwork(
            media_item_id="m1",
            kind="poster",
            remote_url="https://khdiamond.net/resized_w480_full.jpg",
        ),
    ]
    assert artwork_cache.pick_best_poster_url(arts) == "https://khdiamond.net/resized_w480_full.jpg"


def test_artwork_proxy_ram_disk_etag_and_resize(tmp_path: Path):
    engine = CoreEngine(
        db_path=tmp_path / "art.db",
        library_root=tmp_path / "lib",
        vault_path=tmp_path / "vault.json",
    )
    app = create_app(engine=engine, token="tok")
    sample_url = "https://khdiamond.net/wp-content/uploads/2026/12/test_poster_cache.jpg"
    big_jpeg = _make_sample_jpeg(1200, 1800)

    try:
        with artwork_cache._ram_lock:
            artwork_cache._ram_cache.clear()
            artwork_cache._ram_cache_bytes = 0

        with (
            TestClient(app) as client,
            patch(
                "khdiamon.interfaces.api.artwork_cache._fetch_upstream",
                return_value=(big_jpeg, "image/jpeg"),
            ) as mock_fetch,
        ):
            # Disallowed host rejected
            assert (
                client.get("/api/v1/artwork/proxy?url=https://evil.example.com/x.jpg").status_code
                == 400
            )

            # 1. Cold fetch -> resized WebP + MISS + persisted to disk
            r1 = client.get(f"/api/v1/artwork/proxy?url={sample_url}&w=360")
            assert r1.status_code == 200
            assert r1.headers.get("X-Artwork-Cache") == "MISS"
            assert "immutable" in (r1.headers.get("Cache-Control") or "")
            assert r1.headers.get("Content-Type") == "image/webp"
            assert len(r1.content) < len(big_jpeg)
            etag = r1.headers.get("ETag")
            assert etag
            assert mock_fetch.call_count == 1

            # 2. Warm RAM hit -> 200 RAM, zero upstream calls
            r2 = client.get(f"/api/v1/artwork/proxy?url={sample_url}&w=360")
            assert r2.status_code == 200
            assert r2.headers.get("X-Artwork-Cache") == "RAM"
            assert mock_fetch.call_count == 1

            # 3. ETag conditional GET -> 304 Not Modified
            r3 = client.get(
                f"/api/v1/artwork/proxy?url={sample_url}&w=360",
                headers={"If-None-Match": etag},
            )
            assert r3.status_code == 304
            assert r3.content == b""

            # 4. Evict RAM cache (simulate server restart) -> served from DISK cache, 0 upstream calls
            with artwork_cache._ram_lock:
                artwork_cache._ram_cache.clear()
                artwork_cache._ram_cache_bytes = 0
            r4 = client.get(f"/api/v1/artwork/proxy?url={sample_url}&w=360")
            assert r4.status_code == 200
            assert r4.headers.get("X-Artwork-Cache") == "DISK"
            assert r4.headers.get("ETag") == etag
            assert mock_fetch.call_count == 1

            # 5. HEAD request returns 200 with headers and empty body
            r5 = client.head(f"/api/v1/artwork/proxy?url={sample_url}&w=360")
            assert r5.status_code == 200
            assert r5.content == b""
            assert r5.headers.get("Content-Length") == str(len(r1.content))
    finally:
        engine.close()


def test_spa_index_html_never_stales_in_browser_cache(tmp_path: Path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    engine = CoreEngine(
        db_path=tmp_path / "spa.db",
        library_root=tmp_path / "lib",
        vault_path=tmp_path / "vault.json",
    )
    app = create_app(engine=engine, token="tok", frontend_dist=dist)
    try:
        with TestClient(app) as client:
            r_root = client.get("/")
            assert r_root.status_code == 200
            assert r_root.headers.get("Cache-Control") == "no-cache, must-revalidate"
            r_route = client.get("/catalog")
            assert r_route.status_code == 200
            assert r_route.headers.get("Cache-Control") == "no-cache, must-revalidate"
    finally:
        engine.close()


def test_api_security_anonymity_hidden_docs_opaque_artwork_and_rate_limit(tmp_path: Path):
    from khdiamon.core.models import AccessState, AccountStatus, ContentType, MediaItem, MediaState
    from khdiamon.interfaces.api.routes import auth as auth_routes

    engine = CoreEngine(
        db_path=tmp_path / "sec.db",
        library_root=tmp_path / "lib",
        vault_path=tmp_path / "vault.json",
    )
    app = create_app(engine=engine, token="owner-secret-token")
    big_jpeg = _make_sample_jpeg(1000, 1500)
    try:
        acct = engine.accounts.enroll_account("secret_user@example.com", "Pass123!")
        engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)
        saved, _ = engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.MOVIE,
                source_site="khdiamond.net",
                source_id="secret-slug-1",
                canonical_url="https://khdiamond.net/movies/secret-slug-1/",
                title_english="Hidden Source Movie",
                availability_state=MediaState.IN_ACCOUNT_LIBRARY,
            )
        )
        engine.media_repo.upsert_artwork(
            Artwork(
                media_item_id=saved.id,
                kind="poster",
                remote_url="https://khdiamond.net/wp-content/uploads/2026/12/secret.jpg",
            )
        )
        engine.access.record_access(acct.id, saved.id, access_state=AccessState.IN_LIBRARY)
        sample_file = tmp_path / "lib" / "movie.mp4"
        sample_file.parent.mkdir(parents=True, exist_ok=True)
        sample_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        engine.library.verify_and_register(
            media_item_id=saved.id, file_path=sample_file, quality="1080"
        )

        with auth_routes._unlock_lock:
            auth_routes._unlock_failures.clear()

        with (
            TestClient(app) as client,
            patch(
                "khdiamon.interfaces.api.artwork_cache._fetch_upstream",
                return_value=(big_jpeg, "image/jpeg"),
            ),
        ):
            # 1. Swagger / ReDoc / OpenAPI schema are hidden by default
            assert client.get("/docs").status_code == 404
            assert client.get("/redoc").status_code == 404
            assert client.get("/openapi.json").status_code == 404

            # 2. Security & anonymity headers present on every response
            r_cat = client.get("/api/v1/catalog")
            assert r_cat.status_code == 200
            assert r_cat.headers.get("X-Content-Type-Options") == "nosniff"
            assert r_cat.headers.get("X-Frame-Options") == "SAMEORIGIN"
            assert r_cat.headers.get("Referrer-Policy") == "no-referrer"
            assert r_cat.headers.get("X-Robots-Tag") == "noindex, nofollow"

            # 3. Unauthenticated public JSON redacts canonical_url and raw server file_path
            cat_item = r_cat.json()["items"][0]
            assert cat_item["canonical_url"] == ""

            r_det = client.get(f"/api/v1/media/{saved.id}")
            assert r_det.status_code == 200
            det = r_det.json()
            assert det["media"]["canonical_url"] == ""
            assert det["files"][0]["file_path"] == ""
            assert det["artwork"][0]["remote_url"] == ""

            r_lib = client.get("/api/v1/library")
            assert r_lib.status_code == 200
            assert r_lib.json()["files"][0]["file_path"] == ""

            # 4. Scan history requires admin auth
            assert client.get("/api/v1/catalog/scans").status_code == 401

            # 5. Opaque anonymous artwork endpoint serves crisp WebP without upstream URL in query
            r_art = client.get(f"/api/v1/artwork/media/{saved.id}/poster?w=480")
            assert r_art.status_code == 200
            assert r_art.headers.get("Content-Type") == "image/webp"

            # 6. Admin unlock rate-limits brute force after 5 failed attempts
            for _ in range(5):
                r_bad = client.post("/api/v1/auth/admin/unlock", json={"password": "wrong"})
                assert r_bad.status_code == 401
            r_limited = client.post("/api/v1/auth/admin/unlock", json={"password": "wrong"})
            assert r_limited.status_code == 429
            assert r_limited.headers.get("Retry-After")
    finally:
        with auth_routes._unlock_lock:
            auth_routes._unlock_failures.clear()
        engine.close()
