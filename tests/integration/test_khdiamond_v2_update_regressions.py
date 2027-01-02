"""Offline regression tests for the post-2026 KhDiamond v2 site update:
- New ``a.c`` / ``a.r`` / ``a.khd-cw-card`` catalog & search cards + ``.wd`` pagination + TMDB posters
- ``khdm_lib`` AJAX account library sync + ``khdiamond_rfr_lgck`` cookie-rotation retry + metadata enrichment
- Trailer-only unpurchased movie entitlement detection + DownloadWorker pool fallback rotation
- Local MPEG-TS-in-MP4 virtual HLS transmux endpoints (``local.m3u8`` + ``local-seg/{idx}.ts``)
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from khdiamon.catalog import (
    CatalogError,
    iter_catalog,
    parse_movies,
    parse_pagination,
)
from khdiamon.core import CoreEngine
from khdiamon.core.models import (
    AccountStatus,
    ContentType,
    FileVerificationStatus,
    JobStatus,
    MediaFile,
)
from khdiamon.interfaces.api.app import create_app
from khdiamon.network import EntitlementDeniedError, resolve_episode
from khdiamon.providers.khdiamond.library import fetch_account_library


def test_v2_kg_catalog_search_cards_and_wd_pagination():
    v2_catalog_html = """
    <div class="kg">
      <a class="c" href="https://khdiamond.net/movies/23uqfhyenmofyct/">
        <span class="p poster">
          <img src="https://image.tmdb.org/t/p/w780/clayface.jpg"/>
          <span class="khdm-q">4K</span>
          <span class="bl"><span>109 នាទី</span><b>★ 8.2</b></span>
        </span>
        <h2>មនុស្សដីឥដ្ឋ</h2>
        <span class="m">2026 · ភ័យរន្ធត់</span>
      </a>
      <a class="r" data-k="m" href="https://khdiamond.net/movies/xn6qrr4wyrksihc/">
        <span class="p poster"><img src="https://khdiamond.net/wp-content/uploads/2026/10/spider.jpg"/></span>
        <span class="b">
          <strong class="t"><mark>មនុស្សពីងពាង</mark> : ចាប់ផ្តើមថ្ងៃថ្មី</strong>
          <span class="o">Spider-Man: Brand New Day</span>
          <span class="c"><i>រឿងដុំ</i><i>2026</i></span>
        </span>
      </a>
    </div>
    <div class="wd">
      <span aria-current="page" class="n on">1</span>
      <a class="n" href="https://khdiamond.net/movies/page/2/">2</a>
      <a class="n" href="https://khdiamond.net/movies/page/23/">23</a>
      <a class="n g" href="https://khdiamond.net/movies/page/2/" rel="next">Next</a>
    </div>
    """
    movies = parse_movies(v2_catalog_html)
    assert len(movies) == 2
    assert movies[0].title == "មនុស្សដីឥដ្ឋ"
    assert movies[0].year == "2026"
    assert movies[0].poster == "https://image.tmdb.org/t/p/w780/clayface.jpg"
    assert movies[1].title == "មនុស្សពីងពាង : ចាប់ផ្តើមថ្ងៃថ្មី"
    assert movies[1].year == "2026"

    pag = parse_pagination(v2_catalog_html, "https://khdiamond.net/movies/")
    assert pag.current == 1
    assert pag.total == 23
    assert pag.next_url == "https://khdiamond.net/movies/page/2/"


def test_catalog_login_redirect_raises_explicit_catalog_error():
    class _RedirectResp:
        status_code = 200
        url = "https://khdiamond.net/my-account/?action=log-in"
        text = "<html><form id='dooplay_login_user'></form></html>"

    class _GuestSess:
        def get(self, url, **kw):
            return _RedirectResp()

    with pytest.raises(CatalogError, match="redirected to login"):
        list(iter_catalog(_GuestSess(), "https://khdiamond.net/movies/"))


def test_khdm_lib_ajax_sync_with_cookie_rotation_retry_and_enrichment(tmp_path: Path):
    html_page_1 = """
    <html><body>
      <div id="khdm-lib" data-total="2"></div>
      <script>
      (function($){var C = {"ajax":"https:\\/\\/khdiamond.net\\/wp-admin\\/admin-ajax.php","nonce":"stale11111"};
      var $lib = $('#khdm-lib'); $.post(C.ajax, { action: 'khdm_lib', nonce: C.nonce });})(jQuery);
      </script>
    </body></html>
    """
    html_page_2 = html_page_1.replace("stale11111", "fresh22222")

    class _FakeResp:
        def __init__(self, status_code, text="", payload=None, headers=None, url="https://khdiamond.net/my-account/"):
            self.status_code = status_code
            self.text = text
            self._payload = payload
            self.headers = headers or {}
            self.url = url

        def json(self):
            return self._payload

    class _RotatingLibSession:
        def __init__(self):
            self.gets = 0
            self.posts = []

        def get(self, url, **kw):
            self.gets += 1
            if self.gets == 1:
                return _FakeResp(200, text=html_page_1)
            return _FakeResp(200, text=html_page_2)

        def post(self, url, data=None, **kw):
            self.posts.append(dict(data or {}))
            if (data or {}).get("nonce") == "stale11111":
                return _FakeResp(403, payload={"success": False, "data": "reload"})
            return _FakeResp(
                200,
                payload={
                    "success": True,
                    "data": [
                        {
                            "id": 866778,
                            "k": "m",
                            "t": "មនុស្សពីងពាង : ចាប់ផ្តើមថ្ងៃថ្មី",
                            "u": "/movies/xn6qrr4wyrksihc/",
                            "p": "/wp-content/uploads/2026/10/spider.jpg",
                            "y": 2026,
                            "e": "Spider-Man: Brand New Day",
                        },
                        {
                            "id": 870928,
                            "k": "s",
                            "t": "កំលាំងយក្សបំបែកវេទមន្ត",
                            "u": "/tvshows/lo3ykdj5ymznxyd/",
                            "p": "/wp-content/uploads/2026/10/mashle.jpg",
                            "y": 2023,
                            "e": "MASHLE",
                        },
                    ],
                },
            )

    sess = _RotatingLibSession()
    entries = fetch_account_library(sess)
    assert len(entries) == 2
    assert entries[0].content_type == ContentType.MOVIE
    assert entries[0].english_title == "Spider-Man: Brand New Day"
    assert entries[0].year == 2026
    assert entries[1].content_type == ContentType.TV_SERIES

    with CoreEngine(db_path=tmp_path / "sync.db", library_root=tmp_path / "lib") as engine:
        acct = engine.accounts.enroll_account("sync@example.com", "SyncPw1!", label="Sync")
        with patch.object(engine.session_pool, "get_session", return_value=_RotatingLibSession()):
            res = engine.library_sync.sync_account(acct.id)
        assert res.error is None
        assert res.synced_items == 2
        assert res.access_mappings == 2
        spider = engine.media_repo.get_media_item("https://khdiamond.net/movies/xn6qrr4wyrksihc/")
        assert spider is not None
        assert spider.title_english == "Spider-Man: Brand New Day"
        assert spider.year == 2026
        arts = engine.media_repo.list_artwork(spider.id)
        assert len(arts) == 1 and arts[0].remote_url.endswith("spider.jpg")


def test_trailer_only_unpurchased_page_and_worker_account_pool_rotation(tmp_path: Path):
    movie_url = "https://khdiamond.net/movies/xn6qrr4wyrksihc/"
    trailer_only_html = """
    <html><head><title>Spider-Man</title></head><body>
      <script>var dtAjax = {"nonce":"abc1234567"};</script>
      <li data-type="movie" data-post="866778" data-nume="trailer"></li>
      <div>ទិញម្តង មើលបានរហូត តម្លៃ $0.50 បញ្ចូលទឹកប្រាក់</div>
    </body></html>
    """

    class _Resp:
        status_code = 200
        url = movie_url
        text = trailer_only_html
        headers = {}

    class _Sess:
        def get(self, *a, **k):
            return _Resp()

    with pytest.raises(EntitlementDeniedError):
        resolve_episode(_Sess(), movie_url, strict=True)
    assert resolve_episode(_Sess(), movie_url, strict=False) is None

    # Verify DownloadWorker rotates from Account 1 (unpurchased) to Account 2 (purchased)
    with CoreEngine(db_path=tmp_path / "rot.db", library_root=tmp_path / "lib") as engine:
        a1 = engine.accounts.enroll_account("unpurchased@example.com", "pw1", label="A1")
        a2 = engine.accounts.enroll_account("owner@example.com", "pw2", label="A2")
        engine.accounts.record_auth_outcome(a1.id, status=AccountStatus.VALID)
        engine.accounts.record_auth_outcome(a2.id, status=AccountStatus.VALID)

        from khdiamon.core.models import MediaItem

        media, _ = engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.MOVIE,
                source_site="khdiamond.net",
                source_id="xn6qrr4wyrksihc",
                canonical_url=movie_url,
                title_khmer="មនុស្សពីងពាង",
            )
        )
        job, _ = engine.queue.enqueue_item(
            media_item_id=media.id,
            content_type=ContentType.MOVIE,
            title="មនុស្សពីងពាង",
            source_url=movie_url,
            requested_quality="720",
            assigned_account_id=a1.id,
        )

        fake_ep = {
            "post": "866778",
            "title": "មនុស្សពីងពាង",
            "quality": "1280x720",
            "segments": ["https://khdm-media.tripplestream.online/hls/x/seg0.png"],
            "duration_seconds": 120.5,
            "stream_token": "tok",
            "embed_referer": "https://khdiamond.net/player/1/",
        }

        def fake_get_session(account, account_id=None):
            return account.id

        def fake_resolve(session_tag, url, **kw):
            if session_tag == a1.id:
                raise EntitlementDeniedError("not purchased on A1")
            return fake_ep

        def fake_download(ep, dest: Path, acct_key, **kw):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\x47" + (b"\x00" * 187) + b"\x47" + (b"\x00" * 187))

        with (
            patch.object(engine.session_pool, "get_session", side_effect=fake_get_session),
            patch("khdiamon.core.downloader.worker.resolve_episode", side_effect=fake_resolve),
            patch("khdiamon.core.downloader.worker.download_episode", side_effect=fake_download),
        ):
            assert engine.runner.run(once=True) == 1

        done_job = engine.queue.get_job(job.id)
        assert done_job is not None
        assert done_job.status == JobStatus.COMPLETED
        assert done_job.assigned_account_id == a2.id

        files = engine.library.list_files(media_item_id=media.id)
        assert len(files) == 1
        assert files[0].duration_seconds == 120.5

        # Also test virtual local MPEG-TS HLS endpoints on that downloaded TS-in-MP4 file!
        app = create_app(engine=engine, token="tok")
        with TestClient(app) as client:
            info = client.get(f"/api/v1/stream/media/{media.id}/info").json()
            assert info["local_files"][0]["is_mpegts_in_mp4"] is True
            local_m3u8_path = info["local_files"][0]["local_hls_url"]
            assert local_m3u8_path

            r_m3u8 = client.get(local_m3u8_path)
            assert r_m3u8.status_code == 200
            assert "#EXTM3U" in r_m3u8.text
            seg_url = [ln for ln in r_m3u8.text.splitlines() if ln.endswith(".ts")][0]
            r_seg = client.get(seg_url)
            assert r_seg.status_code == 200
            assert len(r_seg.content) == 376


def test_shared_only_catalog_and_public_summary_exclude_unowned_or_dead_account_media(
    tmp_path: Path,
):
    """Public viewers and shared_only=true queries must ONLY show movies/series
    owned by enabled healthy shared accounts (or cached locally on disk)."""
    from khdiamon.core.models import AccessState, Artwork, MediaItem, MediaState

    with CoreEngine(db_path=tmp_path / "shared.db", library_root=tmp_path / "lib") as engine:
        good_acct = engine.accounts.enroll_account("good@example.com", "pw1", label="Good")
        engine.accounts.record_auth_outcome(good_acct.id, status=AccountStatus.VALID)

        dead_acct = engine.accounts.enroll_account("dead@example.com", "pw2", label="Dead")
        engine.accounts.record_auth_outcome(dead_acct.id, status=AccountStatus.NEEDS_REAUTH)

        disabled_acct = engine.accounts.enroll_account(
            "off@example.com", "pw3", label="Off", enabled=False
        )
        engine.accounts.record_auth_outcome(disabled_acct.id, status=AccountStatus.VALID)

        # 1. Shared active movie (SHOULD show)
        m_shared, _ = engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.MOVIE,
                source_site="khdiamond.net",
                source_id="shared-movie",
                canonical_url="https://khdiamond.net/movies/shared-movie/",
                title_khmer="រឿងរួម",
                title_english="Shared Active Movie",
                year=2026,
                availability_state=MediaState.IN_ACCOUNT_LIBRARY,
            )
        )
        engine.media_repo.upsert_artwork(
            Artwork(
                media_item_id=m_shared.id,
                kind="poster",
                remote_url="https://image.tmdb.org/t/p/w780/shared.jpg",
            )
        )
        engine.access.record_access(
            good_acct.id, m_shared.id, access_state=AccessState.IN_LIBRARY
        )

        # 2. Unpurchased discovered movie (MUST NOT show in public/shared view)
        engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.MOVIE,
                source_site="khdiamond.net",
                source_id="discovered-unowned",
                canonical_url="https://khdiamond.net/movies/discovered-unowned/",
                title_english="Unowned Discovered Movie",
                availability_state=MediaState.DISCOVERED,
            )
        )

        # 3. Movie owned ONLY by needs_reauth account (MUST NOT show)
        m_dead, _ = engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.MOVIE,
                source_site="khdiamond.net",
                source_id="dead-acct-movie",
                canonical_url="https://khdiamond.net/movies/dead-acct-movie/",
                title_english="Expired Account Movie",
                availability_state=MediaState.IN_ACCOUNT_LIBRARY,
            )
        )
        engine.access.record_access(
            dead_acct.id, m_dead.id, access_state=AccessState.IN_LIBRARY
        )

        # 4. Series owned ONLY by disabled account (MUST NOT show)
        s_off, _ = engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.TV_SERIES,
                source_site="khdiamond.net",
                source_id="disabled-series",
                canonical_url="https://khdiamond.net/tvshows/disabled-series/",
                title_english="Disabled Account Series",
                availability_state=MediaState.IN_ACCOUNT_LIBRARY,
            )
        )
        engine.access.record_access(
            disabled_acct.id, s_off.id, access_state=AccessState.IN_LIBRARY
        )

        # 5. Movie with no active account mapping BUT already downloaded on local disk (SHOULD show)
        m_local, _ = engine.media_repo.upsert_media_item(
            MediaItem(
                content_type=ContentType.MOVIE,
                source_site="khdiamond.net",
                source_id="local-disk-movie",
                canonical_url="https://khdiamond.net/movies/local-disk-movie/",
                title_english="Downloaded Local Movie",
                availability_state=MediaState.DOWNLOADED,
            )
        )
        local_mp4 = tmp_path / "lib" / "Movies" / "Local" / "Local.mp4"
        local_mp4.parent.mkdir(parents=True, exist_ok=True)
        local_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 128)
        engine.file_repo.upsert(
            MediaFile(
                media_item_id=m_local.id,
                file_path=str(local_mp4),
                file_size_bytes=local_mp4.stat().st_size,
                quality="720",
                verification_status=FileVerificationStatus.VERIFIED,
            )
        )

        app = create_app(engine=engine, token="admin-secret-tok")
        admin_headers = {"Authorization": "Bearer admin-secret-tok"}
        with TestClient(app) as client:
            # Public summary shows ONLY the 2 playable movies (shared + local disk) and 0 series
            pub_sum = client.get("/api/v1/public/summary").json()
            assert pub_sum["movies"] == 2
            assert pub_sum["series"] == 0
            assert pub_sum["playable_files"] == 1
            assert pub_sum["shared_accounts_valid"] == 1

            # Public unauthenticated catalog strictly filters to shared + local disk
            pub_cat = client.get("/api/v1/catalog").json()
            assert pub_cat["total"] == 2
            returned_ids = {it["source_id"] for it in pub_cat["items"]}
            assert returned_ids == {"shared-movie", "local-disk-movie"}
            shared_card = next(
                it for it in pub_cat["items"] if it["source_id"] == "shared-movie"
            )
            assert shared_card["poster_url"] == "https://image.tmdb.org/t/p/w780/shared.jpg"

            # Public catalog stats also match shared-only counts
            pub_stats = client.get("/api/v1/catalog/stats").json()
            assert pub_stats["MOVIE"] == 2
            assert pub_stats["TV_SERIES"] == 0

            # Admin with shared_only=true gets the exact same clean shared pool list
            adm_shared = client.get(
                "/api/v1/catalog?shared_only=true", headers=admin_headers
            ).json()
            assert adm_shared["total"] == 2

            # Admin with shared_only=false can still audit all 5 items in DB
            adm_all = client.get(
                "/api/v1/catalog?shared_only=false", headers=admin_headers
            ).json()
            assert adm_all["total"] == 5


def test_account_add_import_and_reauth_auto_sync_and_hls_playlist_memo_cache(
    tmp_path: Path,
):
    """Adding, bulk-importing, or re-authenticating an account with auto_sync=True
    immediately syncs its library, and HLS playlist resolution is memoized."""
    from khdiamon.network import AuthenticationError
    from khdiamon.providers.khdiamond.library import LibraryEntry

    def fake_fetcher(sess, pages=None, timeout=30):
        if sess == "BAD_AUTH":
            raise AuthenticationError("wrong password")
        return [
            LibraryEntry(
                url=f"https://khdiamond.net/movies/auto-{sess}/",
                content_type=ContentType.MOVIE,
                title=f"Auto Movie {sess}",
                english_title=f"Auto Movie {sess}",
                year=2026,
                poster=f"https://image.tmdb.org/t/p/w780/{sess}.jpg",
            )
        ]

    with CoreEngine(db_path=tmp_path / "autosync.db", library_root=tmp_path / "lib") as engine:
        engine.library_sync._library_fetcher = fake_fetcher

        def fake_get_session(account, account_id=None):
            if "bad" in (account.label or "").lower():
                return "BAD_AUTH"
            return account.id[:8]

        app = create_app(engine=engine, token="admin-tok")
        headers = {"Authorization": "Bearer admin-tok"}

        with (
            patch.object(engine.session_pool, "get_session", side_effect=fake_get_session),
            TestClient(app) as client,
        ):
            # 1. Single account add with auto_sync=True immediately populates shared catalog
            r_add = client.post(
                "/api/v1/accounts",
                headers=headers,
                json={
                    "email": "auto1@example.com",
                    "password": "Pw1!",
                    "label": "AutoOne",
                    "auto_sync": True,
                },
            )
            assert r_add.status_code == 200
            add_data = r_add.json()
            assert add_data["status"] == "valid"
            assert add_data["sync"]["synced"] is True
            assert add_data["sync"]["synced_items"] == 1

            # Public catalog immediately shows the new account's movie without manual sync click
            cat1 = client.get("/api/v1/catalog").json()
            assert cat1["total"] == 1
            media_id = cat1["items"][0]["id"]

            # 2. Bulk import with auto_sync=True syncs valid accounts & flags bad auth as needs_reauth
            r_imp = client.post(
                "/api/v1/accounts/import",
                headers=headers,
                json={
                    "accounts": [
                        {"email": "auto2@example.com", "password": "Pw2!", "label": "AutoTwo"},
                        {"email": "bad@example.com", "password": "Wrong", "label": "BadAcct"},
                    ],
                    "auto_sync": True,
                },
            )
            assert r_imp.status_code == 200
            imp_data = r_imp.json()
            assert imp_data["imported"] == 2
            assert imp_data["synced_accounts"] == 1
            assert imp_data["synced_items"] == 1
            statuses = {a["label"]: a["status"] for a in imp_data["accounts"]}
            assert statuses["AutoTwo"] == "valid"
            assert statuses["BadAcct"] == "needs_reauth"

            # Public catalog now has 2 movies (AutoOne + AutoTwo)
            assert client.get("/api/v1/catalog").json()["total"] == 2

            # 3. Re-auth BadAcct -> relabel or fix session -> auto_sync=True brings it online
            bad_id = next(a["id"] for a in imp_data["accounts"] if a["label"] == "BadAcct")

            def fixed_get_session(account, account_id=None):
                return account.id[:8]

            with patch.object(engine.session_pool, "get_session", side_effect=fixed_get_session):
                r_cred = client.post(
                    f"/api/v1/accounts/{bad_id}/credentials",
                    headers=headers,
                    json={"password": "FixedPassword123!", "auto_sync": True},
                )
                assert r_cred.status_code == 200
                cred_data = r_cred.json()
                assert cred_data["status"] == "valid"
                assert cred_data["sync"]["synced"] is True
                assert cred_data["sync"]["synced_items"] == 1

            assert client.get("/api/v1/catalog").json()["total"] == 3

            # 4. HLS playlist memoization cache: second request hits cache without re-resolving
            resolve_calls = 0

            def counting_resolve(sess, url, **kw):
                nonlocal resolve_calls
                resolve_calls += 1
                return {
                    "post": "101",
                    "title": "Auto Movie",
                    "quality": "1280x720",
                    "segments": [
                        "https://khdm-media.tripplestream.online/hls/a/seg0.ts",
                        "https://khdm-media.tripplestream.online/hls/a/seg1.ts",
                    ],
                    "segment_durations": [6.0, 5.5],
                    "duration_seconds": 11.5,
                    "stream_token": "tok1",
                    "embed_referer": "https://khdiamond.net/player/1/",
                }

            with patch(
                "khdiamon.interfaces.api.routes.streaming.resolve_episode",
                side_effect=counting_resolve,
            ):
                p1 = client.get(f"/api/v1/stream/media/{media_id}/playlist.m3u8?quality=720")
                assert p1.status_code == 200
                assert p1.headers.get("X-KhDiamond-Stream-Cache") == "MISS"
                assert resolve_calls == 1

                p2 = client.get(f"/api/v1/stream/media/{media_id}/playlist.m3u8?quality=720")
                assert p2.status_code == 200
                assert p2.headers.get("X-KhDiamond-Stream-Cache") == "HIT"
                assert resolve_calls == 1
