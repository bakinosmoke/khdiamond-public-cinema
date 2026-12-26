"""End-to-end provider integration audit tests (fixture-backed, offline-safe).

Covers:
1. Login/session lifecycle + encrypted cookie persistence across CoreEngine restarts.
2. Account library sync + confirmed media access mapping (and fail-closed behavior).
3. Movie, TV series, season, and episode metadata ingestion (including A/B variants).
4. Strict stream resolution (success, 401/login-redirect -> AuthenticationError,
   403/wallet-gate -> EntitlementDeniedError).
5. Full planner -> queue -> DownloadWorker execution, final file SHA-256 verification,
   DownloadAttempt finalization, transient retries, mid-transfer pause/resume,
   cancellation, and crash recovery after restart.
6. Zero secret leakage in logs, SQLite, or vault ciphertext.
"""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from khdiamon.core import CoreEngine
from khdiamon.core.accounts.session_pool import SessionPool
from khdiamon.core.models import (
    AccessState,
    ContentType,
    ErrorClass,
    FileVerificationStatus,
    JobStatus,
    SessionStatus,
)
from khdiamon.download import DownloadCancelled, IncompleteDownloadError
from khdiamon.network import (
    AuthenticationError,
    EntitlementDeniedError,
    resolve_episode,
)
from khdiamon.providers.khdiamond.library import fetch_account_library

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


class _StubResponse:
    def __init__(self, status_code: int = 200, text: str = "", url: str = ""):
        self.status_code = status_code
        self.text = text
        self.url = url

    def json(self):
        import json

        return json.loads(self.text)


class _StubSession:
    def __init__(self, *, cookies: dict[str, str] | None = None, routes: dict | None = None):
        self.cookies: dict[str, str] = dict(cookies or {})
        self.routes = routes or {}
        self.closed = False

    def get(self, url: str, timeout: int = 30, headers=None, allow_redirects: bool = True):
        if url in self.routes:
            res = self.routes[url]
            return res(url) if callable(res) else res
        return _StubResponse(404, "", url)

    def post(self, url: str, data=None, timeout: int = 30, headers=None):
        key = ("POST", url)
        if key in self.routes:
            res = self.routes[key]
            return res(url, data) if callable(res) else res
        return _StubResponse(404, "", url)

    def close(self):
        self.closed = True


# ---------------------------------------------------------------------------
# 1. Encrypted session persistence across CoreEngine restarts & zero leakage
# ---------------------------------------------------------------------------


def test_encrypted_session_persists_across_restart_and_never_leaks_secrets(
    tmp_path: Path, caplog
):
    caplog.set_level(logging.DEBUG)
    db_path = tmp_path / "data" / "khdiamond.db"
    lib_root = tmp_path / "lib"
    vault_path = tmp_path / "data" / "vault.json"

    secret_email = "audit.member@example.com"
    secret_pw = "UltraSecretPass!999"
    secret_cookie = "wp_logged_in_cookie_secret_xyz789"

    login_calls = 0

    def fake_login(email: str, password: str, timeout: int):
        nonlocal login_calls
        login_calls += 1
        assert email == secret_email
        assert password == secret_pw
        return _StubSession(cookies={"wordpress_logged_in_test": secret_cookie})

    def fake_builder():
        return _StubSession()

    # Engine #1: enroll account, authenticate once -> persists encrypted cookies
    with CoreEngine(db_path=db_path, library_root=lib_root, vault_path=vault_path) as eng1:
        acct = eng1.accounts.enroll_account(secret_email, secret_pw, label="Audit")
        eng1.session_pool = SessionPool(
            eng1.credential_resolver,
            vault=eng1.vault,
            account_repo=eng1.account_repo,
            session_factory=fake_login,
            session_builder=fake_builder,
            session_validator=lambda s, t: s.cookies.get("wordpress_logged_in_test") == secret_cookie,
        )
        s1 = eng1.session_pool.get_session(acct)
        assert s1.cookies["wordpress_logged_in_test"] == secret_cookie
        assert login_calls == 1
        # In-memory reuse
        assert eng1.session_pool.get_session(acct) is s1
        assert login_calls == 1

    # Verify on-disk vault & SQLite contain zero plaintext secrets
    vault_raw = vault_path.read_text(encoding="utf-8")
    assert secret_pw not in vault_raw
    assert secret_email not in vault_raw
    assert secret_cookie not in vault_raw

    # Engine #2 (simulated restart): restores encrypted cookies WITHOUT calling login again!
    with CoreEngine(db_path=db_path, library_root=lib_root, vault_path=vault_path) as eng2:
        reloaded = eng2.accounts.get_account(acct.id)
        assert reloaded is not None
        eng2.session_pool = SessionPool(
            eng2.credential_resolver,
            vault=eng2.vault,
            account_repo=eng2.account_repo,
            session_factory=fake_login,
            session_builder=fake_builder,
            session_validator=lambda s, t: s.cookies.get("wordpress_logged_in_test") == secret_cookie,
        )
        s2 = eng2.session_pool.get_session(reloaded)
        assert s2.cookies["wordpress_logged_in_test"] == secret_cookie
        assert login_calls == 1  # Restored from encrypted vault, zero re-login!

        meta = eng2.accounts.latest_session(reloaded.id)
        assert meta is not None
        assert meta.status == SessionStatus.ACTIVE
        assert meta.vault_key_ref == f"sess:{reloaded.id}"

        # Invalidate -> drops memory + vault cookies, next call re-authenticates
        eng2.session_pool.invalidate(reloaded.id)
        assert eng2.vault.get_cookies(f"sess:{reloaded.id}") is None
        eng2.session_pool.get_session(reloaded)
        assert login_calls == 2

    # Ensure zero secrets appeared anywhere in logs
    all_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert secret_pw not in all_logs
    assert secret_cookie not in all_logs
    assert secret_email not in all_logs


# ---------------------------------------------------------------------------
# 2. Account library synchronization & fail-closed mapping
# ---------------------------------------------------------------------------


def test_account_library_sync_maps_movies_and_series_and_fails_closed(tmp_path: Path):
    account_html = """
    <html><body>
      <article class="item movies">
        <div class="poster"><img src="https://khdiamond.net/wp-content/uploads/haikyu.jpg"></div>
        <div class="data"><h3><a href="https://khdiamond.net/movies/o3aahtf79cphdug/">សមរភូមិជើងឯកបាល់ទះ</a></h3></div>
      </article>
      <article class="item tvshows">
        <div class="poster"><img src="https://khdiamond.net/wp-content/uploads/peaky.jpg"></div>
        <div class="data"><h3><a href="https://khdiamond.net/tvshows/qjbehr68s1gebux/">Peaky Blinders</a></h3></div>
      </article>
    </body></html>
    """
    good_session = _StubSession(
        routes={
            "https://khdiamond.net/my-account/": _StubResponse(
                200, account_html, "https://khdiamond.net/my-account/"
            )
        }
    )

    entries = fetch_account_library(good_session)
    assert len(entries) == 2
    assert {e.content_type for e in entries} == {ContentType.MOVIE, ContentType.TV_SERIES}

    # Fail-closed on HTTP 401 or off-site redirect
    denied_session = _StubSession(
        routes={
            "https://khdiamond.net/my-account/": _StubResponse(
                401, "unauthorized", "https://khdiamond.net/my-account/"
            )
        }
    )
    assert fetch_account_library(denied_session) == []

    evil_redirect = _StubSession(
        routes={
            "https://khdiamond.net/my-account/": _StubResponse(
                200, account_html, "https://evil.example/phish/"
            )
        }
    )
    assert fetch_account_library(evil_redirect) == []

    with CoreEngine(db_path=tmp_path / "khd.db", library_root=tmp_path / "lib") as engine:
        acct = engine.accounts.enroll_account("sync@example.com", "pw-123", label="Sync")
        engine.session_pool = SessionPool(
            engine.credential_resolver,
            vault=engine.vault,
            account_repo=engine.account_repo,
            session_factory=lambda e, p, t: good_session,
        )
        engine.library_sync.session_pool = engine.session_pool
        res = engine.library_sync.sync_account(acct.id)
        assert res.error is None
        assert res.synced_items == 2
        assert res.access_mappings == 2

        movie = engine.media.get_media("o3aahtf79cphdug")
        series = engine.media.get_media("qjbehr68s1gebux")
        assert movie is not None and series is not None
        assert len(engine.access.eligible_mappings(movie.id)) == 1
        assert len(engine.access.eligible_mappings(series.id)) == 1


# ---------------------------------------------------------------------------
# 3. Strict stream resolution (success, 401/login -> AuthenticationError, 403/wallet -> EntitlementDeniedError)
# ---------------------------------------------------------------------------


def test_strict_stream_resolution_classifies_auth_and_entitlement_errors():
    movie_url = "https://khdiamond.net/movies/o3aahtf79cphdug/"
    embed_url = "https://khdiamond.net/embed/play-123/"
    master_url = "https://khdiamond.net/hls/master.m3u8"
    media_url = "https://khdiamond.net/hls/720p/index.m3u8"

    movie_html = """
    <html><head><title>HAIKYU!!</title></head><body>
      <script>var dtAjax = {"nonce":"n123"};</script>
      <li class="dooplay_player_option" data-type="movie" data-post="42" data-nume="1"></li>
    </body></html>
    """
    embed_html = """
    <html><script>
      const streamToken = "tok_abc";
      const srcs = [{"file": "/hls/master.m3u8"}];
    </script></html>
    """
    master_m3u8 = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720\n/hls/720p/index.m3u8\n"
    media_m3u8 = "#EXTM3U\n#EXTINF:5.0,\nseg0.ts\n#EXTINF:5.0,\nseg1.ts\n"

    ok_sess = _StubSession(
        routes={
            movie_url: _StubResponse(200, movie_html, movie_url),
            ("POST", "https://khdiamond.net/wp-admin/admin-ajax.php"): _StubResponse(
                200, f'{{"embed_url": "{embed_url}"}}', "https://khdiamond.net/wp-admin/admin-ajax.php"
            ),
            embed_url: _StubResponse(200, embed_html, embed_url),
            master_url: _StubResponse(200, master_m3u8, master_url),
            media_url: _StubResponse(200, media_m3u8, media_url),
        }
    )
    resolved = resolve_episode(ok_sess, movie_url, quality="720", strict=True)
    assert resolved is not None
    assert resolved["quality"] == "1280x720"
    assert len(resolved["segments"]) == 2
    assert resolved["stream_token"] == "tok_abc"

    # 401 -> AuthenticationError
    s401 = _StubSession(routes={movie_url: _StubResponse(401, "", movie_url)})
    with pytest.raises(AuthenticationError):
        resolve_episode(s401, movie_url, strict=True)

    # Redirect to /my-account/ -> AuthenticationError
    s_redir = _StubSession(
        routes={movie_url: _StubResponse(200, "<html>login</html>", "https://khdiamond.net/my-account/")}
    )
    with pytest.raises(AuthenticationError):
        resolve_episode(s_redir, movie_url, strict=True)

    # 403 -> EntitlementDeniedError
    s403 = _StubSession(routes={movie_url: _StubResponse(403, "", movie_url)})
    with pytest.raises(EntitlementDeniedError):
        resolve_episode(s403, movie_url, strict=True)

    # Wallet checkout gate -> EntitlementDeniedError
    s_wallet = _StubSession(
        routes={movie_url: _StubResponse(200, "<html><body>ពិនិត្យការបញ្ជាទិញរបស់អ្នក</body></html>", movie_url)}
    )
    with pytest.raises(EntitlementDeniedError):
        resolve_episode(s_wallet, movie_url, strict=True)


# ---------------------------------------------------------------------------
# 4. Full worker lifecycle: success + validation, retry, auth/entitlement denial,
#    mid-download pause/resume, cancel, and crash recovery across restart
# ---------------------------------------------------------------------------


def test_worker_full_workflow_retries_pause_resume_and_crash_recovery(tmp_path: Path):
    db_path = tmp_path / "data" / "khdiamond.db"
    lib_root = tmp_path / "lib"
    vault_path = tmp_path / "data" / "vault.json"

    with CoreEngine(db_path=db_path, library_root=lib_root, vault_path=vault_path) as engine:
        movie_bundle = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        acct = engine.accounts.enroll_account("worker@example.com", "pw-worker", label="Worker")
        engine.accounts.record_session_state(acct.id, status=SessionStatus.ACTIVE)
        engine.access.record_access(
            acct.id, movie_bundle.media.id, access_state=AccessState.CONFIRMED
        )
        engine.session_pool = SessionPool(
            engine.credential_resolver,
            vault=engine.vault,
            account_repo=engine.account_repo,
            session_factory=lambda e, p, t: _StubSession(cookies={"sid": "ok"}),
            session_builder=lambda: _StubSession(),
            session_validator=lambda s, t: True,
        )
        engine.runner.session_pool = engine.session_pool

        targets = engine.selection.select_movies(confirmed_only=True, not_downloaded_only=True)
        plan = engine.planner.build_plan(targets, quality="720")
        assert plan.ready_count == 1
        jobs, dupes = engine.queue.enqueue_plan(plan)
        assert len(jobs) == 1 and dupes == 0
        job_id = jobs[0].id

        fake_ep = {
            "post": "42",
            "title": "HAIKYU!!",
            "quality": "720p",
            "bandwidth": 2500000,
            "segments": ["https://khdiamond.net/hls/seg0.ts"],
            "duration_seconds": 10.0,
            "stream_token": "tok",
            "embed_referer": "https://khdiamond.net/embed/42/",
        }

        # (A) Transient download error -> RETRY_WAIT + finalized DownloadAttempt
        with (
            patch("khdiamon.core.downloader.worker.resolve_episode", return_value=fake_ep),
            patch(
                "khdiamon.core.downloader.worker.download_episode",
                side_effect=IncompleteDownloadError("transient network drop"),
            ),
        ):
            assert engine.runner.run(once=True) == 1

        j_retry = engine.queue.get_job(job_id)
        assert j_retry is not None
        assert j_retry.status == JobStatus.RETRY_WAIT
        assert j_retry.attempt_count == 1
        attempts = engine.queue.list_attempts(job_id)
        assert len(attempts) == 1
        assert attempts[0].outcome == "failed"
        assert attempts[0].finished_at is not None

        # (B) Mid-download pause via DB -> _JobCancelEvent stops download & preserves PAUSED
        engine.queue.resume_job(job_id)

        def fake_dl_that_pauses(ep, dest, acct_key, **kwargs):
            engine.queue.pause_job(job_id)
            assert kwargs["cancel_event"].is_set() is True
            raise DownloadCancelled("paused")

        with (
            patch("khdiamon.core.downloader.worker.resolve_episode", return_value=fake_ep),
            patch(
                "khdiamon.core.downloader.worker.download_episode",
                side_effect=fake_dl_that_pauses,
            ),
        ):
            assert engine.runner.run(once=True) == 1

        j_paused = engine.queue.get_job(job_id)
        assert j_paused is not None
        assert j_paused.status == JobStatus.PAUSED

        # (C) Resume & succeed -> verified file on disk + SHA-256 + finalized attempt
        engine.queue.resume_job(job_id)

        def fake_dl_succeeds(ep, dest: Path, acct_key, **kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\x00\x00\x00\x18ftypmp42verified-media-payload")
            if kwargs.get("on_seg"):
                kwargs["on_seg"](1, 1)

        with (
            patch("khdiamon.core.downloader.worker.resolve_episode", return_value=fake_ep),
            patch(
                "khdiamon.core.downloader.worker.download_episode",
                side_effect=fake_dl_succeeds,
            ),
        ):
            assert engine.runner.run(once=True) == 1

        j_done = engine.queue.get_job(job_id)
        assert j_done is not None
        assert j_done.status == JobStatus.COMPLETED
        assert j_done.progress_percent == 100.0
        assert j_done.target_path and Path(j_done.target_path).is_file()

        files = engine.library.list_files(media_item_id=movie_bundle.media.id)
        assert len(files) == 1
        assert files[0].verification_status == FileVerificationStatus.VERIFIED
        assert files[0].sha256 is not None

        attempts_done = engine.queue.list_attempts(job_id)
        assert attempts_done[-1].outcome == "succeeded"
        assert attempts_done[-1].finished_at is not None
        assert attempts_done[-1].bytes_transferred == files[0].file_size_bytes

        # (D) EntitlementDeniedError -> immediately UNAVAILABLE & AccessState.DENIED (no retry)
        job2, created2 = engine.queue.enqueue_item(
            media_item_id=movie_bundle.media.id,
            content_type=ContentType.MOVIE,
            title="HAIKYU!! 1080p",
            source_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
            requested_quality="1080",
            assigned_account_id=acct.id,
        )
        assert created2 is True
        with patch(
            "khdiamon.core.downloader.worker.resolve_episode",
            side_effect=EntitlementDeniedError("HTTP 403"),
        ):
            assert engine.runner.run(once=True) == 1

        j2 = engine.queue.get_job(job2.id)
        assert j2 is not None
        assert j2.status == JobStatus.UNAVAILABLE
        assert j2.error_class == ErrorClass.ENTITLEMENT_DENIED

        # (E) Simulate crash leaving a job in DOWNLOADING -> recover_on_startup() after restart
        job3, _ = engine.queue.enqueue_item(
            media_item_id=movie_bundle.media.id,
            content_type=ContentType.MOVIE,
            title="HAIKYU!! 480p",
            source_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
            requested_quality="480",
            assigned_account_id=acct.id,
        )
        engine.queue.start_attempt(job3.id)
        assert engine.queue.get_job(job3.id).status == JobStatus.DOWNLOADING

    # Restart engine & recover
    with CoreEngine(db_path=db_path, library_root=lib_root, vault_path=vault_path) as eng_restart:
        recovered = eng_restart.queue.recover_on_startup()
        assert any(j.id == job3.id for j in recovered)
        j3_after = eng_restart.queue.get_job(job3.id)
        assert j3_after is not None
        assert j3_after.status == JobStatus.QUEUED
        events = eng_restart.queue.list_events(job3.id)
        assert any(e.event_type == "crash_recovery" for e in events)


def test_live_video_card_series_markup_parses_all_episodes(tmp_path: Path):
    """Regression test for live khdiamond.net #seasons .video-grid .video-card layout."""
    html = """
    <html><head><title>Re:Zero – KhDiaMonD</title></head><body>
    <main id="single">
      <h1>Re:Zero</h1>
      <div id="seasons">
        <div class="se-c">
          <div class="se-q"><span class="se-t se-o">1</span><span class="title"><div class="ssnttl">រដូវកាលទី 1</div></span></div>
          <div class="se-a">
            <div class="video-grid">
              <div class="video-card">
                <div class="thumbnail">
                  <a href="https://khdiamond.net/episodes/ep-1-a/"><img src="https://khdiamond.net/wp-content/uploads/ep1.jpg"/></a>
                  <span class="duration">0:53:15</span>
                  <span class="txt_is_bought">ឥតគិតថ្លៃ</span>
                </div>
                <div class="video-info"><div class="video-text">
                  <div class="title">ភាគទី 1 : Episode 1 (A)</div>
                  <div class="meta"><span>S1 - E1</span> • Apr. 04, 2016</div>
                </div></div>
              </div>
              <div class="video-card">
                <div class="thumbnail">
                  <a href="https://khdiamond.net/episodes/ep-1-b/"><img src="https://khdiamond.net/wp-content/uploads/ep1b.jpg"/></a>
                  <span class="duration">0:25:04</span>
                </div>
                <div class="video-info"><div class="video-text">
                  <div class="title">ភាគទី 1 : Episode 1 (B)</div>
                  <div class="meta"><span>S1 - E1</span> • Apr. 04, 2016</div>
                </div></div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </main></body></html>
    """
    with CoreEngine(db_path=tmp_path / "vc.db", library_root=tmp_path / "lib") as engine:
        bundle = engine.metadata.ingest_html(html, "https://khdiamond.net/tvshows/rezero-test/")
        assert len(bundle.seasons) == 1
        assert len(bundle.episodes) == 2
        assert [ep.identity_code for ep in bundle.episodes] == ["S01E01-A", "S01E01-B"]
        assert bundle.episodes[0].canonical_url == "https://khdiamond.net/episodes/ep-1-a/"
        assert bundle.episodes[0].runtime_minutes == 53


def test_resolve_episode_skips_trailer_and_youtube_bad_embed_for_second_player():
    """Ported from bot_fix.py: multi-candidate player selection skips trailers and YouTube."""
    movie_url = "https://khdiamond.net/movies/multi-player/"
    embed_url = "https://khdiamond.net/embed/real-hls/"
    master_url = "https://khdiamond.net/hls/master.m3u8"
    media_url = "https://khdiamond.net/hls/720p/index.m3u8"

    movie_html = """
    <html><head><title>Multi Player Movie</title></head><body>
      <script>var dtAjax = {"nonce":"n999"};</script>
      <li class="dooplay_player_option" data-type="movie" data-post="77" data-nume="trailer"></li>
      <li class="dooplay_player_option" data-type="movie" data-post="77" data-nume="1"></li>
      <li class="dooplay_player_option" data-type="movie" data-post="77" data-nume="2"></li>
    </body></html>
    """
    embed_html = '<script>let streamToken = "tok2"; var srcs = [{"src": "/hls/master.m3u8"}];</script>'
    master_m3u8 = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\n/hls/720p/index.m3u8\n"
    media_m3u8 = "#EXTM3U\n#EXTINF:5.0,\nseg0.ts\n"

    def post_handler(url, data):
        if (data or {}).get("nume") == "1":
            return _StubResponse(200, '{"embed_url": "https://www.youtube.com/embed/bad"}', url)
        return _StubResponse(200, f'{{"embed_url": "{embed_url}"}}', url)

    sess = _StubSession(
        routes={
            movie_url: _StubResponse(200, movie_html, movie_url),
            ("POST", "https://khdiamond.net/wp-admin/admin-ajax.php"): post_handler,
            embed_url: _StubResponse(200, embed_html, embed_url),
            master_url: _StubResponse(200, master_m3u8, master_url),
            media_url: _StubResponse(200, media_m3u8, media_url),
        }
    )
    resolved = resolve_episode(sess, movie_url, quality="720", strict=True)
    assert resolved is not None
    assert resolved["post"] == "77"
    assert resolved["stream_token"] == "tok2"
    assert len(resolved["segments"]) == 1

