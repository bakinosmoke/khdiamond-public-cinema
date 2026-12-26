"""API-independent Core Engine services and unified CLI integration tests."""

from __future__ import annotations

import json

import pytest

from khdiamon.cli.main import main as cli_main
from khdiamon.core import CoreEngine, parse_episode_range
from khdiamon.core.models import (
    AccessState,
    ContentType,
    EpisodeGrouping,
    ErrorClass,
    FileVerificationStatus,
    JobStatus,
    MediaState,
    ScanStatus,
    SessionStatus,
)


def _sample_movie_payload() -> dict:
    return {
        "schema_version": "1.0",
        "source": {
            "site": "khdiamond.net",
            "page_url": "https://khdiamond.net/movies/haikyu-dumpster-battle/",
            "content_type": "MOVIE",
        },
        "content": {
            "type": "MOVIE",
            "titles": {
                "khmer": "សមរភូមិជើងឯកបាល់ទះ",
                "english": "HAIKYU!! The Dumpster Battle",
                "original": "劇場版ハイキュー!! ゴミ捨て場の決戦",
            },
            "synopsis": {
                "khmer_or_page": "កថាខណ្ឌទី១។\n\nកថាខណ្ឌទី២។",
                "structured_description": None,
            },
            "release_date": "2024-02-16",
            "year": "2024",
            "runtime_minutes": 84,
            "age_rating": "PG-13",
            "genres": ["Animation", "Comedy"],
            "countries_or_categories": ["Japan"],
            "rating": {
                "site_rating": 9.5,
                "site_vote_count": 10,
                "imdb_rating": 7.8,
                "imdb_vote_count": 12000,
                "tmdb_rating": 7.9,
                "tmdb_vote_count": 350,
            },
            "director": [{"name": "Susumu Mitsunaka", "url": "https://khdiamond.net/p/sm"}],
            "cast": [
                {"name": "Ayumu Murase", "role": "Shoyo Hinata"},
                {"name": "Kaito Ishikawa", "role": "Tobio Kageyama"},
            ],
            "artwork": {
                "poster_url": "https://khdiamond.net/wp-content/uploads/haikyu.jpg",
                "backdrop_url": None,
                "gallery": [],
            },
        },
    }


def _sample_series_payload() -> dict:
    return {
        "schema_version": "1.0",
        "source": {
            "site": "khdiamond.net",
            "page_url": "https://khdiamond.net/tvshows/peaky-example/",
            "content_type": "TV_SERIES",
        },
        "content": {
            "type": "TV_SERIES",
            "titles": {
                "khmer": "ក្រុមអ្នកលេង",
                "english": "Peaky Example",
                "original": None,
            },
            "synopsis": {"khmer_or_page": "សង្ខេបរឿងភាគ។"},
            "release_date": "2013-09-12",
            "genres": ["Crime", "Drama"],
            "artwork": {
                "poster_url": "https://khdiamond.net/wp-content/uploads/peaky.jpg",
                "backdrop_url": None,
                "gallery": [],
            },
        },
        "series": {
            "seasons": [
                {"season_number": 1, "title": "រដូវកាលទី 1", "episode_count": 3},
                {"season_number": 2, "title": "រដូវកាលទី 2", "episode_count": 1},
            ],
            "episodes": [
                {
                    "season_number": 1,
                    "episode_number": 1,
                    "variant": "A",
                    "title": "ភាគទី 1 : Episode 1 (A)",
                    "runtime": "0:25:43",
                    "release_date_text": "Sep. 12, 2013",
                    "detail_url": "https://khdiamond.net/episodes/peaky-s1e1-a/",
                    "identity": "S01E01-A",
                },
                {
                    "season_number": 1,
                    "episode_number": 1,
                    "variant": "B",
                    "title": "ភាគទី 1 : Episode 1 (B)",
                    "runtime": "0:31:27",
                    "release_date_text": "Sep. 12, 2013",
                    "detail_url": "https://khdiamond.net/episodes/peaky-s1e1-b/",
                    "identity": "S01E01-B",
                },
                {
                    "season_number": 1,
                    "episode_number": 2,
                    "variant": None,
                    "title": "ភាគទី 2 : Episode 2",
                    "runtime": "0:55:00",
                    "release_date_text": "Sep. 19, 2013",
                    "detail_url": "https://khdiamond.net/episodes/peaky-s1e2/",
                    "identity": "S01E02",
                },
                {
                    "season_number": 2,
                    "episode_number": 1,
                    "variant": None,
                    "title": "ភាគទី 1 : Season 2 Ep 1",
                    "runtime": "0:58:00",
                    "release_date_text": "Oct. 02, 2014",
                    "detail_url": "https://khdiamond.net/episodes/peaky-s2e1/",
                    "identity": "S02E01",
                },
                {
                    "season_number": 0,
                    "episode_number": 1,
                    "variant": None,
                    "grouping": "SPECIAL",
                    "title": "Behind the Scenes Special",
                    "detail_url": "https://khdiamond.net/episodes/peaky-sp1/",
                    "identity": "SP01",
                },
            ],
        },
    }


class _StubResp:
    def __init__(self, text: str, status_code: int = 200, url: str | None = None):
        self.text = text
        self.status_code = status_code
        self.url = url


class _StubCatalogSession:
    def __init__(self, pages: dict[str, _StubResp]):
        self.pages = pages

    def get(self, url: str, *args, **kwargs):
        return self.pages.get(url, _StubResp("", status_code=404, url=url))


class TestCoreEngineServicesEndToEnd:
    def test_public_catalog_scan_checkpoints_complete_and_capped(self, tmp_path):
        page1 = (
            '<div class="pagination"><span>Page 1 of 2</span>'
            '<a href="https://khdiamond.net/movies/page/2/">2</a></div>'
            '<article class="item movies"><div class="data"><h3>'
            '<a href="https://khdiamond.net/movies/mov-a/">Movie A</a></h3><span>2024</span></div></article>'
        )
        page2 = (
            '<div class="pagination"><span>Page 2 of 2</span></div>'
            '<article class="item movies"><div class="data"><h3>'
            '<a href="https://khdiamond.net/movies/mov-b/">Movie B</a></h3><span>2025</span></div></article>'
        )
        sess = _StubCatalogSession({
            "https://khdiamond.net/movies/": _StubResp(page1, 200, "https://khdiamond.net/movies/"),
            "https://khdiamond.net/movies/page/2/": _StubResp(page2, 200, "https://khdiamond.net/movies/page/2/"),
        })

        with CoreEngine(db_path=tmp_path / "app.db", library_root=tmp_path / "lib") as engine:
            # Capped scan must NOT report COMPLETE
            capped = engine.catalog.scan_public_movies(sess, max_pages=1)
            assert capped.status == ScanStatus.CAPPED
            assert capped.current_page == 1
            assert capped.items_discovered == 1

            # Complete scan deduplicates mov-a and adds mov-b
            full = engine.catalog.scan_public_movies(sess, max_pages=10)
            assert full.status == ScanStatus.COMPLETE
            assert full.current_page == 2
            assert full.items_new == 1
            assert full.items_updated == 1

            # Guest discovered items are DISCOVERED, not downloadable
            mov_a = engine.media.get_movie("mov-a")
            assert mov_a is not None
            assert mov_a.media.availability_state == MediaState.DISCOVERED
            acc, reason = engine.access.select_eligible_account(mov_a.id)
            assert acc is None
            assert reason == "no_confirmed_mapping"

    def test_metadata_ingestion_selection_planning_queue_and_library_reconciliation(self, tmp_path):
        with CoreEngine(db_path=tmp_path / "app.db", library_root=tmp_path / "lib") as engine:
            mov_bundle = engine.metadata.ingest_payload(_sample_movie_payload())
            ser_bundle = engine.metadata.ingest_payload(_sample_series_payload())

            # Verify rich multilingual metadata & separate ratings
            assert mov_bundle.media.title_khmer == "សមរភូមិជើងឯកបាល់ទះ"
            assert mov_bundle.media.title_english == "HAIKYU!! The Dumpster Battle"
            assert mov_bundle.media.title_original == "劇場版ハイキュー!! ゴミ捨て場の決戦"
            assert "\n\n" in (mov_bundle.media.synopsis_khmer or "")
            assert mov_bundle.media.synopsis_english is None  # never fabricated
            assert mov_bundle.media.khdiamond_rating == 9.5
            assert mov_bundle.media.imdb_rating == 7.8
            assert mov_bundle.media.tmdb_rating == 7.9
            assert [d.name for d in mov_bundle.directors] == ["Susumu Mitsunaka"]
            assert len(mov_bundle.cast) == 2

            # Verify series episodes & A/B variants & Special separation
            assert len(ser_bundle.episodes) == 5
            s1_eps = engine.selection.select_series_episodes(
                ser_bundle.media.id, episode_range="S01E01-S01E02"
            )
            assert [t.episode.identity_code for t in s1_eps] == ["S01E01-A", "S01E01-B", "S01E02"]
            sp_eps = engine.selection.select_series_episodes(
                ser_bundle.media.id, grouping=EpisodeGrouping.SPECIAL
            )
            assert [t.episode.identity_code for t in sp_eps] == ["SP01"]

            # Register two accounts & sessions (zero passwords in SQLite)
            acc1 = engine.accounts.register_account("acc1@example.test", max_concurrency=1)
            acc2 = engine.accounts.register_account("acc2@example.test", max_concurrency=2)
            engine.accounts.record_session_state(
                acc1.id, status=SessionStatus.ACTIVE, vault_key_ref="vault://s1"
            )
            engine.accounts.record_session_state(
                acc2.id, status=SessionStatus.EXPIRED, failure_reason="401 expired"
            )

            # Map movie to acc1 (active) & acc2 (expired); map S01E01-A to acc1 only; leave S01E01-B unmapped
            engine.access.record_access(acc1.id, mov_bundle.media.id, access_state=AccessState.CONFIRMED)
            engine.access.record_access(acc2.id, mov_bundle.media.id, access_state=AccessState.CONFIRMED)
            ep_a = s1_eps[0].episode
            ep_b = s1_eps[1].episode
            engine.access.record_access(
                acc1.id, ser_bundle.media.id, episode_id=ep_a.id, access_state=AccessState.CONFIRMED
            )

            # Automatic assignment picks acc1 (healthy active session), never expired acc2
            chosen, reason = engine.access.select_eligible_account(mov_bundle.media.id)
            assert reason == "ok" and chosen is not None and chosen.id == acc1.id

            # Build DownloadPlan across movie + ep_a + ep_b
            targets = engine.selection.select_movies() + [s1_eps[0], s1_eps[1]]
            plan = engine.planner.build_plan(targets, quality="1080")
            assert plan.selected_count == 3
            assert plan.ready_count == 2  # movie + ep_a
            assert plan.unavailable_count == 1  # ep_b has no confirmed mapping

            # Enqueue plan and verify duplicate prevention
            jobs, dupes = engine.queue.enqueue_plan(plan)
            assert len(jobs) == 2 and dupes == 0
            plan2 = engine.planner.build_plan(targets, quality="1080")
            assert plan2.duplicate_job_count == 2

            # Verify completed requires a real non-empty file
            mov_job = next(j for j in jobs if j.media_item_id == mov_bundle.media.id)
            with pytest.raises(FileNotFoundError):
                engine.queue.mark_completed(mov_job.id, file_path=tmp_path / "missing.mp4")

            real_file = engine.library.target_path_for(mov_bundle.media)
            real_file.parent.mkdir(parents=True, exist_ok=True)
            real_file.write_bytes(b"\x00\x00\x00\x18ftypmp42fake_verified_payload")
            completed_job, media_file = engine.queue.mark_completed(
                mov_job.id, file_path=real_file, resolved_quality="1080"
            )
            assert completed_job.status == JobStatus.COMPLETED
            assert media_file.verification_status == FileVerificationStatus.VERIFIED
            assert len(media_file.sha256 or "") == 64

            # Error-class handling on ep_a job: transient -> RETRY_WAIT; 403 -> UNAVAILABLE + access DENIED
            ep_job = next(j for j in jobs if j.episode_id == ep_a.id)
            engine.queue.start_attempt(ep_job.id, account_id=acc1.id)
            retried = engine.queue.record_failure(
                ep_job.id, error_class=ErrorClass.TIMEOUT, message="gateway timeout"
            )
            assert retried.status == JobStatus.RETRY_WAIT
            assert retried.next_retry_at is not None

            denied = engine.queue.record_failure(
                ep_job.id, error_class=ErrorClass.ENTITLEMENT_DENIED, message="HTTP 403 denied"
            )
            assert denied.status == JobStatus.UNAVAILABLE
            # Confirmed mapping was revoked to DENIED so account won't be reassigned
            assert engine.access.confirmed_mappings(ser_bundle.media.id, episode_id=ep_a.id) == []

            # Simulate crash recovery on restart
            ep_job2, _ = engine.queue.enqueue_item(
                media_item_id=ser_bundle.media.id,
                episode_id=ep_b.id,
                content_type=ContentType.TV_SERIES,
                title="In Flight Test",
                source_url=ep_b.canonical_url or ser_bundle.media.canonical_url,
            )
            engine.queue.start_attempt(ep_job2.id)

            # Simulate manual deletion of completed file and reconcile
            real_file.unlink()

        # Reopen fresh CoreEngine (restart persistence + recovery + reconciliation)
        with CoreEngine(db_path=tmp_path / "app.db", library_root=tmp_path / "lib") as engine2:
            recovered = engine2.queue.recover_on_startup()
            assert [j.id for j in recovered] == [ep_job2.id]
            assert recovered[0].status == JobStatus.QUEUED

            rec = engine2.library.reconcile_disk()
            assert rec.checked == 1 and rec.missing == 1

            diag = engine2.diagnostics.collect()
            assert diag.db_integrity_ok is True
            assert diag.secret_column_violations == []
            assert diag.media_counts["MOVIE"] == 1
            assert diag.media_counts["TV_SERIES"] == 1
            assert diag.media_counts["EPISODES"] == 5
            assert diag.account_total == 2
            assert diag.account_enabled == 2

    def test_parse_episode_range_validation(self):
        assert parse_episode_range("S01E01-S01E12") == ((1, 1), (1, 12))
        assert parse_episode_range("s02e05") == ((2, 5), (2, 5))
        with pytest.raises(ValueError):
            parse_episode_range("S02E05-S01E01")
        with pytest.raises(ValueError):
            parse_episode_range("bad-range")


class TestUnifiedCliCoreCommands:
    def test_cli_db_metadata_catalog_plan_queue_library_flow(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr("khdiamon.cli.main.BASE_DIR", tmp_path)
        meta_file = tmp_path / "movie_meta.json"
        meta_file.write_text(json.dumps(_sample_movie_payload()), encoding="utf-8")

        assert cli_main(["db", "status"]) == 0
        out = capsys.readouterr().out
        assert "Integrity      : OK" in out
        assert "Secret cols    : 0 violation(s)" in out

        assert cli_main(["metadata", "import-json", str(meta_file)]) == 0
        assert "សមរភូមិជើងឯកបាល់ទះ" in capsys.readouterr().out

        assert cli_main(["catalog", "stats"]) == 0
        assert "MOVIE" in capsys.readouterr().out

        assert cli_main(["catalog", "list", "--type", "MOVIE"]) == 0
        assert "សមរភូមិជើងឯកបាល់ទះ" in capsys.readouterr().out

        assert cli_main(["metadata", "show", "haikyu-dumpster-battle"]) == 0
        detail_out = capsys.readouterr().out
        assert "HAIKYU!! The Dumpster Battle" in detail_out
        assert "Animation, Comedy" in detail_out

        assert cli_main(["plan", "--all-movies", "--quality", "720"]) == 0
        assert "unavailable=1" in capsys.readouterr().out

        assert cli_main(["queue", "list"]) == 0
        assert "(queue is empty)" in capsys.readouterr().out

        assert cli_main(["library", "reconcile"]) == 0
        assert "Reconciled 0 file(s)" in capsys.readouterr().out

        backup_file = tmp_path / "cli_backup.db"
        assert cli_main(["db", "backup", "-o", str(backup_file)]) == 0
        assert backup_file.is_file() and backup_file.stat().st_size > 0
