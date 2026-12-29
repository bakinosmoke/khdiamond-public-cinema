"""Offline regression tests for the post-2026 KhDiamond v2 site update:
- New ``a.c`` / ``a.r`` / ``a.khd-cw-card`` catalog & search cards + ``.wd`` pagination + TMDB posters
- ``khdm_lib`` AJAX account library sync + ``khdiamond_rfr_lgck`` cookie-rotation retry + metadata enrichment
- Trailer-only unpurchased movie entitlement detection + DownloadWorker pool fallback rotation
- Local MPEG-TS-in-MP4 virtual HLS transmux endpoints (``local.m3u8`` + ``local-seg/{idx}.ts``)
"""

from __future__ import annotations

import json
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
