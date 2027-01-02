"""Integration tests for public movie watching/downloading, admin 1122 lock,
bulk remove-invalid accounts, and HTTP 206 Range streaming/downloading.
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
from khdiamon.download import download_episode
from khdiamon.interfaces.api.app import create_app

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
TEST_API_TOKEN = "test-owner-bearer-token"


def _setup_app(tmp_path: Path):
    db_path = tmp_path / "cinema_test.db"
    lib_root = tmp_path / "KhDiamond_Library"
    vault_path = tmp_path / "vault.json"
    engine = CoreEngine(
        db_path=db_path,
        library_root=lib_root,
        vault_path=vault_path,
    )
    app = create_app(engine=engine, token=TEST_API_TOKEN)
    return engine, app, lib_root


def test_public_read_access_and_admin_1122_password_lock(tmp_path: Path):
    engine, app, _ = _setup_app(tmp_path)
    try:
        movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        # Enroll a shared pool account
        acct = engine.accounts.enroll_account(
            "pool1@example.com", "PoolSecret123!", label="Shared-1"
        )
        engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)

        with TestClient(app) as client:
            # Before mapping to the shared account, unowned discovered movie is hidden from public summary
            assert client.get("/api/v1/public/summary").json()["movies"] == 0

            # Record ownership in shared account library -> now visible to public viewers
            engine.access.record_access(
                acct.id, movie.media.id, access_state=AccessState.IN_LIBRARY
            )

            # 1. Public viewers can browse summary, catalog, media detail, library without auth
            r_sum = client.get("/api/v1/public/summary")
            assert r_sum.status_code == 200
            summary = r_sum.json()
            assert summary["movies"] == 1
            assert summary["shared_accounts_valid"] == 1
            assert "pool1@example.com" not in r_sum.text
            assert "PoolSecret123!" not in r_sum.text

            assert client.get("/api/v1/catalog").status_code == 200
            assert client.get(f"/api/v1/media/{movie.media.id}").status_code == 200
            assert client.get("/api/v1/library").status_code == 200

            r_status = client.get("/api/v1/auth/admin/status")
            assert r_status.status_code == 200
            assert r_status.json()["unlocked"] is False

            # 2. Public viewers CANNOT access or edit accounts, scans, metadata fetch, or reconcile
            assert client.get("/api/v1/accounts").status_code == 401
            assert (
                client.post(
                    "/api/v1/accounts",
                    json={"email": "x@example.com", "password": "pw"},
                ).status_code
                == 401
            )
            assert client.post("/api/v1/accounts/remove-invalid").status_code == 401
            assert client.post("/api/v1/scan", json={"scope": "movies"}).status_code == 401
            assert (
                client.post(
                    "/api/v1/metadata/fetch",
                    json={"url": "https://khdiamond.net/movies/test/"},
                ).status_code
                == 401
            )
            assert client.post("/api/v1/library/reconcile").status_code == 401

            # 3. Wrong admin password fails with 401
            r_bad = client.post("/api/v1/auth/admin/unlock", json={"password": "9999"})
            assert r_bad.status_code == 401

            # 4. Correct admin password (1122) issues a signed admin token that unlocks admin routes
            r_unlock = client.post("/api/v1/auth/admin/unlock", json={"password": "1122"})
            assert r_unlock.status_code == 200
            admin_token = r_unlock.json()["token"]
            assert admin_token.startswith("adm_")
            admin_headers = {"Authorization": f"Bearer {admin_token}"}

            r_status_ok = client.get("/api/v1/auth/admin/status", headers=admin_headers)
            assert r_status_ok.status_code == 200
            assert r_status_ok.json()["unlocked"] is True

            r_accts = client.get("/api/v1/accounts", headers=admin_headers)
            assert r_accts.status_code == 200
            assert len(r_accts.json()["accounts"]) == 1
    finally:
        engine.close()


def test_bulk_remove_invalid_and_needs_reauth_accounts(tmp_path: Path):
    engine, app, _ = _setup_app(tmp_path)
    try:
        good = engine.accounts.enroll_account("good@example.com", "pw1", label="Good")
        reauth = engine.accounts.enroll_account("reauth@example.com", "pw2", label="NeedsReauth")
        invalid = engine.accounts.enroll_account("bad@example.com", "pw3", label="Invalid")
        disabled = engine.accounts.enroll_account("off@example.com", "pw4", label="Disabled", enabled=False)

        engine.accounts.record_auth_outcome(good.id, status=AccountStatus.VALID)
        engine.accounts.record_auth_outcome(reauth.id, status=AccountStatus.NEEDS_REAUTH, error="expired")
        engine.accounts.record_auth_outcome(invalid.id, status=AccountStatus.INVALID, error="bad login")
        engine.accounts.record_auth_outcome(disabled.id, status=AccountStatus.DISABLED)

        with TestClient(app) as client:
            token = client.post("/api/v1/auth/admin/unlock", json={"password": "1122"}).json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            # Default remove-invalid removes needs_reauth + invalid (2 accounts), keeping good + disabled
            r_rm = client.post(
                "/api/v1/accounts/remove-invalid",
                headers=headers,
                json={"include_disabled": False},
            )
            assert r_rm.status_code == 200
            body = r_rm.json()
            assert body["removed"] == 2
            assert set(body["removed_ids"]) == {reauth.id, invalid.id}
            assert body["remaining"] == 2

            # With include_disabled=True, also removes disabled while preserving valid account
            r_rm2 = client.post(
                "/api/v1/accounts/remove-invalid",
                headers=headers,
                json={"include_disabled": True},
            )
            assert r_rm2.status_code == 200
            assert r_rm2.json()["removed"] == 1
            assert r_rm2.json()["remaining"] == 1

            remaining = client.get("/api/v1/accounts", headers=headers).json()["accounts"]
            assert [a["id"] for a in remaining] == [good.id]
    finally:
        engine.close()


def test_public_range_stream_fast_download_and_relocated_termux_path(tmp_path: Path):
    engine, app, lib_root = _setup_app(tmp_path)
    try:
        movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )

        # Create a real MP4-header file under the current library_root,
        # while recording an old Termux absolute path in SQLite to verify smart path relocation!
        rel_subpath = Path("Movies") / "អាផាតមិនខ្មោចកាន់" / "អាផាតមិនខ្មោចកាន់.mp4"
        actual_file = lib_root / rel_subpath
        actual_file.parent.mkdir(parents=True, exist_ok=True)
        payload = b"\x00\x00\x00\x18ftypmp42" + (b"ABCDEFGHIJ" * 200)
        actual_file.write_bytes(payload)

        old_termux_path = (
            f"/data/data/com.termux/files/home/projects/khdiamon-project-full/"
            f"KhDiamond_Library/{rel_subpath.as_posix()}"
        )
        saved_file = engine.file_repo.upsert(
            MediaFile(
                media_item_id=movie.media.id,
                file_path=old_termux_path,
                file_size_bytes=len(payload),
                quality="720",
                container="mp4",
                verification_status=FileVerificationStatus.VERIFIED,
            )
        )

        with TestClient(app) as client:
            # 1. Playback info detects the relocated local file cleanly without auth
            r_info = client.get(f"/api/v1/stream/media/{movie.media.id}/info")
            assert r_info.status_code == 200
            info = r_info.json()
            assert len(info["local_files"]) == 1
            assert info["local_files"][0]["file_id"] == saved_file.id
            assert info["local_files"][0]["is_mpegts_in_mp4"] is False

            # 2. HTTP Range (206 Partial Content) stream request
            r_range = client.get(
                f"/api/v1/media-files/{saved_file.id}/stream",
                headers={"Range": "bytes=16-25"},
            )
            assert r_range.status_code == 206
            assert r_range.headers["accept-ranges"] == "bytes"
            assert r_range.headers["content-range"] == f"bytes 16-25/{len(payload)}"
            assert r_range.content == payload[16:26]

            # Invalid range -> 416
            r_416 = client.get(
                f"/api/v1/media-files/{saved_file.id}/stream",
                headers={"Range": f"bytes={len(payload) + 100}-{len(payload) + 200}"},
            )
            assert r_416.status_code == 416

            # 3. Fast public download supports full body, Range resume, and UTF-8 attachment header
            r_dl = client.get(f"/api/v1/media-files/{saved_file.id}/download")
            assert r_dl.status_code == 200
            assert "attachment;" in r_dl.headers["content-disposition"]
            assert "filename*=UTF-8''" in r_dl.headers["content-disposition"]
            assert r_dl.content == payload

            r_dl_range = client.get(
                f"/api/v1/media-files/{saved_file.id}/download",
                headers={"Range": "bytes=0-15"},
            )
            assert r_dl_range.status_code == 206
            assert r_dl_range.content == payload[:16]

            # 4. Public prepare-download returns ready immediately when file exists on disk
            r_prep = client.post(
                "/api/v1/public/prepare-download",
                json={"media_id": movie.media.id, "quality": "720"},
            )
            assert r_prep.status_code == 200
            assert r_prep.json()["status"] == "ready"
            assert r_prep.json()["file_id"] == saved_file.id
    finally:
        engine.close()


def test_public_prepare_download_uses_default_shared_account_pool(tmp_path: Path):
    engine, app, _ = _setup_app(tmp_path)
    try:
        movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        acct = engine.accounts.enroll_account("sharedpool@example.com", "SecretPw1!", label="Pool")
        engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)
        engine.access.record_access(
            acct.id, movie.media.id, access_state=AccessState.IN_LIBRARY
        )

        with TestClient(app) as client, patch.object(engine.runner, "start", return_value=True) as mock_start:
            r_prep = client.post(
                "/api/v1/public/prepare-download",
                json={"media_id": movie.media.id, "quality": "720"},
            )
            assert r_prep.status_code == 200
            data = r_prep.json()
            assert data["status"] == "downloading"
            job_id = data["job_id"]
            mock_start.assert_called_once()

            # Redacted public job progress never leaks account IDs, emails, or filesystem paths
            r_prog = client.get(f"/api/v1/public/jobs/{job_id}")
            assert r_prog.status_code == 200
            prog_text = r_prog.text
            assert "sharedpool@example.com" not in prog_text
            assert acct.id not in prog_text
            assert "KhDiamond_Library" not in prog_text
    finally:
        engine.close()


def test_ffmpeg_concat_passes_explicit_mp4_faststart_flags(tmp_path: Path):
    dest = tmp_path / "movie.mp4"
    episode = {
        "post": "123",
        "quality": "720",
        "bandwidth": 1500000,
        "segments": ["https://stream.khdiamond.net/seg0.ts"],
    }

    async def _fake_download_segments(segments, headers, state_dir, **kwargs):
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "seg_00000.ts").write_bytes(b"\x47" + b"\x00" * 187)
        return {"ok": 1, "fail": 0, "bytes": 188, "resumed": 0, "cancelled": False}

    captured_cmds: list[list[str]] = []

    def _fake_run(cmd, check=True, timeout=3600):
        captured_cmds.append(list(cmd))
        out_path = Path(cmd[-1])
        out_path.write_bytes(b"\x00\x00\x00\x18ftypmp42fake-mp4-output")

    with (
        patch("khdiamon.download._download_segments", side_effect=_fake_download_segments),
        patch("khdiamon.download.shutil.which", return_value="/usr/bin/ffmpeg"),
        patch("khdiamon.download.subprocess.run", side_effect=_fake_run),
    ):
        size = download_episode(episode, dest, "acct-1", keep_segments=False)

    assert size > 0
    assert dest.is_file()
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "-f" in cmd and "mp4" in cmd
    assert "-movflags" in cmd and "+faststart" in cmd
    assert cmd[-1].endswith(".mp4.part")


def test_reauth_credential_update_and_no_dev_token_backdoor(tmp_path: Path):
    db_path = tmp_path / "no_tok.db"
    lib_root = tmp_path / "KhDiamond_Library"
    vault_path = tmp_path / "vault.json"
    engine = CoreEngine(db_path=db_path, library_root=lib_root, vault_path=vault_path)
    # App created WITHOUT explicit API token: khdiamond-dev-token must NOT bypass 1122 admin lock!
    app = create_app(engine=engine, token=None)
    try:
        with TestClient(app) as client:
            assert (
                client.get(
                    "/api/v1/accounts",
                    headers={"Authorization": "Bearer khdiamond-dev-token"},
                ).status_code
                == 401
            )
            r_status = client.get(
                "/api/v1/auth/admin/status",
                headers={"Authorization": "Bearer khdiamond-dev-token"},
            )
            assert r_status.json()["unlocked"] is False

            adm_tok = client.post(
                "/api/v1/auth/admin/unlock", json={"password": "1122"}
            ).json()["token"]
            adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

            created = client.post(
                "/api/v1/accounts",
                headers=adm_hdr,
                json={"email": "reauth-me@example.com", "password": "old-pw", "label": "ReauthMe"},
            ).json()

            # Re-auth password update succeeds with HTTP 200, updates vault, and flags needs_reauth
            r_upd = client.post(
                f"/api/v1/accounts/{created['id']}/credentials",
                headers=adm_hdr,
                json={"password": "brand-new-password"},
            )
            assert r_upd.status_code == 200
            assert r_upd.json()["updated"] is True
            assert r_upd.json()["status"] == "needs_reauth"

            acct_after = client.get(
                f"/api/v1/accounts/{created['id']}", headers=adm_hdr
            ).json()
            assert acct_after["status"] == "needs_reauth"
            acct_domain = engine.accounts.get_account(created["id"])
            assert engine.vault.get_credentials(acct_domain.vault_ref) == (
                "reauth-me@example.com",
                "brand-new-password",
            )
    finally:
        engine.close()


def test_live_hls_playlist_exact_extinf_durations_and_segment_proxy(tmp_path: Path):
    engine, app, _ = _setup_app(tmp_path)
    try:
        movie = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        acct = engine.accounts.enroll_account("stream@example.com", "StreamPw1!", label="Streamer")
        engine.accounts.record_auth_outcome(acct.id, status=AccountStatus.VALID)
        engine.access.record_access(acct.id, movie.media.id, access_state=AccessState.IN_LIBRARY)

        class _FakeSegResp:
            status_code = 200
            content = b"\x47" + (b"\x11" * 187)

        class _FakeSession:
            def get(self, url, headers=None, timeout=45):
                return _FakeSegResp()

        fake_resolved = {
            "post": "999",
            "title": "Haikyu",
            "quality": "1280x720",
            "bandwidth": 2000000,
            "segments": [
                "https://stream.khdiamond.net/seg0.ts",
                "https://stream.khdiamond.net/seg1.ts",
                "https://stream.khdiamond.net/seg2.ts",
            ],
            "segment_durations": [4.004, 6.208, 3.125],
            "discontinuities": [2],
            "duration_seconds": 13.337,
            "stream_token": "secret-tok-xyz",
            "embed_referer": "https://khdiamond.net/embed/999",
        }

        with (
            TestClient(app) as client,
            patch.object(engine.session_pool, "get_session", return_value=_FakeSession()),
            patch("khdiamon.interfaces.api.routes.streaming.resolve_episode", return_value=fake_resolved),
            patch("khdiamon.interfaces.api.routes.streaming._CffiAsyncSession", None),
        ):
            r_pl = client.get(f"/api/v1/stream/media/{movie.media.id}/playlist.m3u8?quality=720")
            assert r_pl.status_code == 200
            m3u8 = r_pl.text
            assert "#EXTM3U" in m3u8
            assert "#EXTINF:4.004000," in m3u8
            assert "#EXTINF:6.208000," in m3u8
            assert "#EXTINF:3.125000," in m3u8
            assert "#EXT-X-DISCONTINUITY" in m3u8
            assert "secret-tok-xyz" not in m3u8
            assert "stream.khdiamond.net" not in m3u8

            seg_lines = [ln.strip() for ln in m3u8.splitlines() if ln.strip().endswith(".ts")]
            assert len(seg_lines) == 3

            r_seg = client.get(seg_lines[1])
            assert r_seg.status_code == 200
            assert r_seg.headers["content-type"].startswith("video/mp2t")
            assert len(r_seg.content) == 188
            assert client.get(seg_lines[1].replace("/1.ts", "/99.ts")).status_code == 404
    finally:
        engine.close()
