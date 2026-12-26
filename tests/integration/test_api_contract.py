"""End-to-end FastAPI contract & regression tests matching frontend/src/api.ts."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from khdiamon.core import CoreEngine
from khdiamon.core.models import AccessState, SessionStatus
from khdiamon.interfaces.api.app import create_app

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
TEST_TOKEN = "test-contract-bearer-token"
AUTH_HEADERS = {"Authorization": f"Bearer {TEST_TOKEN}"}


def _make_client(tmp_path: Path):
    db_path = tmp_path / "api_test.db"
    lib_root = tmp_path / "lib"
    vault_path = tmp_path / "vault.json"
    engine = CoreEngine(
        db_path=db_path,
        library_root=lib_root,
        vault_path=vault_path,
    )
    app = create_app(engine=engine, token=TEST_TOKEN)
    return engine, app


def test_health_and_auth_boundary(tmp_path: Path):
    engine, app = _make_client(tmp_path)
    try:
        with TestClient(app) as client:
            r_root_health = client.get("/health")
            assert r_root_health.status_code == 200
            body = r_root_health.json()
            assert body["status"] == "ok"
            assert "version" in body

            r_v1_health = client.get("/api/v1/health")
            assert r_v1_health.status_code == 200
            assert r_v1_health.json()["status"] == "ok"

            # Protected routes reject missing/wrong bearer token
            assert client.get("/api/v1/diagnostics").status_code == 401
            assert (
                client.get(
                    "/api/v1/diagnostics",
                    headers={"Authorization": "Bearer wrong-token"},
                ).status_code
                == 401
            )

            r_diag = client.get("/api/v1/diagnostics", headers=AUTH_HEADERS)
            assert r_diag.status_code == 200
            diag = r_diag.json()
            assert diag["db_integrity_ok"] is True
            assert diag["secret_column_violations"] == []
    finally:
        engine.close()


def test_catalog_media_detail_genres_and_stats_contract(tmp_path: Path):
    engine, app = _make_client(tmp_path)
    try:
        movie_bundle = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )
        series_bundle = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_series_variants.html",
            page_url="https://khdiamond.net/tvshows/qjbehr68s1gebux/",
        )

        with TestClient(app) as client:
            r_stats = client.get("/api/v1/catalog/stats", headers=AUTH_HEADERS)
            assert r_stats.status_code == 200
            stats = r_stats.json()
            assert stats["MOVIE"] == 1
            assert stats["TV_SERIES"] == 1
            assert stats["EPISODES"] == 6

            r_genres = client.get("/api/v1/genres", headers=AUTH_HEADERS)
            assert r_genres.status_code == 200
            genres = r_genres.json()["genres"]
            assert len(genres) >= 2
            assert all({"id", "slug", "name"} <= set(g.keys()) for g in genres)

            r_scans = client.get("/api/v1/catalog/scans", headers=AUTH_HEADERS)
            assert r_scans.status_code == 200
            assert "scans" in r_scans.json()

            r_cat = client.get("/api/v1/catalog?type=MOVIE&limit=10&offset=0", headers=AUTH_HEADERS)
            assert r_cat.status_code == 200
            cat = r_cat.json()
            assert cat["total"] == 1
            assert len(cat["items"]) == 1
            item = cat["items"][0]
            assert item["id"] == movie_bundle.media.id
            assert item["content_type"] == "MOVIE"
            assert item["title_english"] == "HAIKYU!! The Dumpster Battle"
            assert item["poster_url"].endswith("haikyu-poster.jpg")

            # Movie detail bundle
            r_movie = client.get(
                f"/api/v1/media/{movie_bundle.media.id}", headers=AUTH_HEADERS
            )
            assert r_movie.status_code == 200
            detail = r_movie.json()
            assert detail["media"]["id"] == movie_bundle.media.id
            assert detail["movie"]["runtime_minutes"] == 84
            assert len(detail["directors"]) == 1
            assert len(detail["cast"]) == 2
            assert "files" in detail

            # Series detail bundle with A/B variants
            r_series = client.get(
                f"/api/v1/media/{series_bundle.media.id}", headers=AUTH_HEADERS
            )
            assert r_series.status_code == 200
            s_detail = r_series.json()
            assert s_detail["series"]["episode_count"] == 6
            ep_codes = [ep["identity_code"] for ep in s_detail["episodes"]]
            assert "S01E01-A" in ep_codes
            assert "S01E01-B" in ep_codes

            # Unknown media -> 404
            assert (
                client.get("/api/v1/media/nonexistent-id", headers=AUTH_HEADERS).status_code
                == 404
            )
    finally:
        engine.close()


def test_accounts_plan_queue_and_library_contract(tmp_path: Path):
    engine, app = _make_client(tmp_path)
    try:
        movie_bundle = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        )

        with TestClient(app) as client:
            # 1. Create account (no secret echoed back)
            r_create = client.post(
                "/api/v1/accounts",
                headers=AUTH_HEADERS,
                json={
                    "email": "member@example.com",
                    "password": "super-secret-password",
                    "label": "Main",
                },
            )
            assert r_create.status_code == 200
            acct = r_create.json()
            assert "super-secret-password" not in r_create.text
            assert acct["label"] == "Main"
            assert acct["enabled"] is True
            acct_id = acct["id"]

            # List accounts returns {accounts: [...]}
            r_list = client.get("/api/v1/accounts", headers=AUTH_HEADERS)
            assert r_list.status_code == 200
            assert len(r_list.json()["accounts"]) == 1

            # Disable & re-enable
            assert (
                client.post(f"/api/v1/accounts/{acct_id}/disable", headers=AUTH_HEADERS).json()[
                    "enabled"
                ]
                is False
            )
            assert (
                client.post(f"/api/v1/accounts/{acct_id}/enable", headers=AUTH_HEADERS).json()[
                    "enabled"
                ]
                is True
            )

            # Record active session + confirmed media access
            r_sess = client.post(
                f"/api/v1/accounts/{acct_id}/sessions",
                headers=AUTH_HEADERS,
                json={"status": SessionStatus.ACTIVE.value},
            )
            assert r_sess.status_code == 200
            assert r_sess.json()["status"] == "active"

            engine.access.record_access(
                acct_id,
                movie_bundle.media.id,
                access_state=AccessState.CONFIRMED,
            )

            # 2. Build download plan
            r_plan = client.post(
                "/api/v1/plan",
                headers=AUTH_HEADERS,
                json={"mode": "movies", "quality": "720", "missing_only": True},
            )
            assert r_plan.status_code == 200
            plan = r_plan.json()
            assert plan["selected_count"] == 1
            assert plan["ready_count"] == 1
            assert plan["items"][0]["disposition"] == "ready"
            assert plan["items"][0]["assigned_account_id"] == acct_id

            # 3. Enqueue plan
            r_enq = client.post(
                "/api/v1/plan/enqueue",
                headers=AUTH_HEADERS,
                json={"plan": plan, "confirm_bulk": True},
            )
            assert r_enq.status_code == 200
            assert r_enq.json() == {"created": 1, "skipped_duplicates": 0}

            # Duplicate enqueue skips duplicate
            r_enq2 = client.post(
                "/api/v1/plan/enqueue",
                headers=AUTH_HEADERS,
                json={"plan": plan, "confirm_bulk": True},
            )
            assert r_enq2.status_code == 200
            assert r_enq2.json() == {"created": 0, "skipped_duplicates": 1}

            # 4. Queue list, detail, pause, resume, cancel, run status
            r_q = client.get("/api/v1/queue", headers=AUTH_HEADERS)
            assert r_q.status_code == 200
            q_body = r_q.json()
            assert len(q_body["jobs"]) == 1
            job = q_body["jobs"][0]
            job_id = job["id"]
            assert job["status"] == "queued"
            assert job["media_item_id"] == movie_bundle.media.id

            r_jd = client.get(f"/api/v1/queue/{job_id}", headers=AUTH_HEADERS)
            assert r_jd.status_code == 200
            assert r_jd.json()["job"]["id"] == job_id
            assert len(r_jd.json()["events"]) >= 1

            r_pause = client.post(f"/api/v1/queue/{job_id}/pause", headers=AUTH_HEADERS)
            assert r_pause.status_code == 200
            assert r_pause.json()["status"] == "paused"

            r_res = client.post(f"/api/v1/queue/{job_id}/resume", headers=AUTH_HEADERS)
            assert r_res.status_code == 200
            assert r_res.json()["status"] == "queued"

            r_can = client.post(f"/api/v1/queue/{job_id}/cancel", headers=AUTH_HEADERS)
            assert r_can.status_code == 200
            assert r_can.json()["status"] == "cancelled"

            r_rs = client.get("/api/v1/queue/run/status", headers=AUTH_HEADERS)
            assert r_rs.status_code == 200
            assert r_rs.json()["running"] is False

            # 5. Library list + reconcile
            sample_file = tmp_path / "lib" / "sample.mp4"
            sample_file.parent.mkdir(parents=True, exist_ok=True)
            sample_file.write_bytes(b"real-video-bytes-for-test")
            engine.library.verify_and_register(
                media_item_id=movie_bundle.media.id,
                file_path=sample_file,
                quality="720",
            )

            r_lib = client.get("/api/v1/library", headers=AUTH_HEADERS)
            assert r_lib.status_code == 200
            lib_body = r_lib.json()
            assert len(lib_body["files"]) == 1
            assert lib_body["files"][0]["file_path"] == str(sample_file.resolve())
            assert lib_body["stats"]["verified"] == 1

            sample_file.unlink()
            r_rec = client.post(
                "/api/v1/library/reconcile",
                headers=AUTH_HEADERS,
                json={"checksums": False},
            )
            assert r_rec.status_code == 200
            assert r_rec.json()["missing"] == 1

            # 6. Delete account
            r_del = client.delete(f"/api/v1/accounts/{acct_id}", headers=AUTH_HEADERS)
            assert r_del.status_code == 204
            assert len(client.get("/api/v1/accounts", headers=AUTH_HEADERS).json()["accounts"]) == 0
    finally:
        engine.close()


def test_sse_events_backup_and_spa_fallback(tmp_path: Path):
    engine, _ = _make_client(tmp_path)
    fake_dist = tmp_path / "dist"
    (fake_dist / "assets").mkdir(parents=True, exist_ok=True)
    (fake_dist / "index.html").write_text("<!doctype html><div id='root'>SPA</div>", encoding="utf-8")
    (fake_dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    app = create_app(engine=engine, token=TEST_TOKEN, frontend_dist=fake_dist)
    try:
        with TestClient(app) as client:
            # SSE endpoint requires auth
            assert client.get("/api/v1/events?once=true").status_code == 401
            r_sse = client.get("/api/v1/events?once=true", headers=AUTH_HEADERS)
            assert r_sse.status_code == 200
            assert "text/event-stream" in r_sse.headers.get("content-type", "")
            assert "event: queue_snapshot" in r_sse.text

            # Online SQLite backup endpoint
            r_bak = client.post("/api/v1/diagnostics/backup", headers=AUTH_HEADERS)
            assert r_bak.status_code == 200
            bak = r_bak.json()
            assert Path(bak["backup_path"]).is_file()
            assert bak["size_bytes"] > 0

            # SPA root, client route fallback, static asset, and API 404 separation
            assert client.get("/").status_code == 200
            assert "SPA" in client.get("/catalog").text
            assert client.get("/assets/app.js").status_code == 200
            assert client.get("/api/v1/does-not-exist", headers=AUTH_HEADERS).status_code == 404
    finally:
        engine.close()


def test_bulk_account_import_and_single_movie_plan_scoping(tmp_path: Path):
    engine, app = _make_client(tmp_path)
    try:
        m1 = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/movie-one/",
        )
        m2 = engine.metadata.ingest_html_file(
            FIXTURES_DIR / "dooplay_movie_haikyu.html",
            page_url="https://khdiamond.net/movies/movie-two/",
        )

        with TestClient(app) as client:
            # Bulk import 3 valid accounts + 1 comment + 1 malformed line in one batched vault write
            lines = (
                "# comment line\n"
                "acct1@example.com:PassOne1!\n"
                "acct2@example.com:PassTwo2!\n"
                "acct3@example.com:PassThree3!\n"
                "bad-line-no-colon\n"
            )
            r_imp = client.post(
                "/api/v1/accounts/import",
                headers=AUTH_HEADERS,
                json={"lines": lines},
            )
            assert r_imp.status_code == 200
            imp = r_imp.json()
            assert imp["imported"] == 3
            assert len(imp["errors"]) == 1
            assert "PassOne1!" not in r_imp.text
            assert "PassTwo2!" not in r_imp.text
            assert "PassThree3!" not in r_imp.text

            # Verify vault decrypted all 3 entries properly
            all_accts = engine.accounts.list_accounts()
            assert len(all_accts) == 3
            decrypted = {engine.vault.get_credentials(a.vault_ref) for a in all_accts}
            assert decrypted == {
                ("acct1@example.com", "PassOne1!"),
                ("acct2@example.com", "PassTwo2!"),
                ("acct3@example.com", "PassThree3!"),
            }

            # Single-movie plan scoping must plan ONLY movie-one (selected_count=1), not both movies!
            r_single = client.post(
                "/api/v1/plan",
                headers=AUTH_HEADERS,
                json={"mode": "movies", "media_id": m1.media.id, "quality": "720"},
            )
            assert r_single.status_code == 200
            assert r_single.json()["selected_count"] == 1
            assert r_single.json()["items"][0]["media_id"] == m1.media.id

            # Global movies plan without media_id still selects both movies (selected_count=2)
            r_all = client.post(
                "/api/v1/plan",
                headers=AUTH_HEADERS,
                json={"mode": "movies", "quality": "720"},
            )
            assert r_all.status_code == 200
            assert r_all.json()["selected_count"] == 2
            assert {it["media_id"] for it in r_all.json()["items"]} == {
                m1.media.id,
                m2.media.id,
            }
    finally:
        engine.close()
