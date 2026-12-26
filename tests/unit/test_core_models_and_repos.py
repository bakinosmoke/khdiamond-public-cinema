"""Unit tests for domain models, identity rules, episode variants, and repository invariants."""

from __future__ import annotations

import pytest

from khdiamon.catalog import Movie as LegacyCatalogMovie
from khdiamon.core.models import (
    OVA,
    AccessState,
    Account,
    AccountMediaAccess,
    AccountSessionMetadata,
    Artwork,
    ContentType,
    DownloadAttempt,
    DownloadEvent,
    DownloadJob,
    Episode,
    EpisodeGrouping,
    ErrorClass,
    Genre,
    JobStatus,
    MediaItem,
    Movie,
    Person,
    SessionStatus,
    SourceRecord,
    Special,
    TVSeries,
)
from khdiamon.storage import (
    AccountRepository,
    Database,
    DownloadJobRepository,
    MediaRepository,
    run_migrations,
)


@pytest.fixture()
def migrated_db(tmp_path):
    db = Database(tmp_path / "core_models.db")
    run_migrations(db)
    yield db
    db.close()


class TestMediaIdentityRules:
    def test_never_merges_different_source_ids_with_same_title(self, migrated_db):
        repo = MediaRepository(migrated_db)
        m1, c1 = repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="slug-version-1",
                    canonical_url="https://khdiamond.net/movies/slug-version-1/",
                    title_english="Duplicate Title",
                    year=2024,
                )
            )
        )
        m2, c2 = repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="slug-version-2",
                    canonical_url="https://khdiamond.net/movies/slug-version-2/",
                    title_english="Duplicate Title",
                    year=2024,
                )
            )
        )
        assert c1 is True and c2 is True
        assert m1.id != m2.id
        assert repo.count_by_type()["MOVIE"] == 2

    def test_movies_and_series_are_separate_content_types(self, migrated_db):
        repo = MediaRepository(migrated_db)
        movie, _ = repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="shared-slug",
                    canonical_url="https://khdiamond.net/movies/shared-slug/",
                    title_english="Shared Name",
                )
            )
        )
        series, _ = repo.upsert_series(
            TVSeries(
                media=MediaItem(
                    content_type=ContentType.TV_SERIES,
                    source_id="shared-slug",
                    canonical_url="https://khdiamond.net/tvshows/shared-slug/",
                    title_english="Shared Name",
                )
            )
        )
        assert movie.id != series.id
        counts = repo.count_by_type()
        assert counts["MOVIE"] == 1
        assert counts["TV_SERIES"] == 1
        assert counts["SEASONS"] == 0

    def test_episode_a_and_b_variants_remain_separate_identities(self, migrated_db):
        repo = MediaRepository(migrated_db)
        series, _ = repo.upsert_series(
            TVSeries(
                media=MediaItem(
                    content_type=ContentType.TV_SERIES,
                    source_id="peaky-show",
                    canonical_url="https://khdiamond.net/tvshows/peaky-show/",
                    title_khmer="ក្រុមអ្នកលេង",
                )
            )
        )
        ep_a, ca = repo.upsert_episode(
            Episode(
                series_id=series.id,
                season_number=1,
                episode_number=1,
                variant="A",
                source_id="peaky-s1e1-a",
                canonical_url="https://khdiamond.net/episodes/peaky-s1e1-a/",
                title="ភាគទី 1 : Episode 1 (A)",
            )
        )
        ep_b, cb = repo.upsert_episode(
            Episode(
                series_id=series.id,
                season_number=1,
                episode_number=1,
                variant="B",
                source_id="peaky-s1e1-b",
                canonical_url="https://khdiamond.net/episodes/peaky-s1e1-b/",
                title="ភាគទី 1 : Episode 1 (B)",
            )
        )
        # Re-upserting variant A updates A without creating a third record or clobbering B
        ep_a2, ca2 = repo.upsert_episode(
            Episode(
                series_id=series.id,
                season_number=1,
                episode_number=1,
                variant="a",
                runtime_minutes=26,
            )
        )
        assert ca is True and cb is True and ca2 is False
        assert ep_a.id != ep_b.id
        assert ep_a2.id == ep_a.id
        assert ep_a2.runtime_minutes == 26
        assert ep_a.identity_code == "S01E01-A"
        assert ep_b.identity_code == "S01E01-B"

        eps = repo.list_episodes(series.id, season_number=1)
        assert [e.variant for e in eps] == ["A", "B"]
        # Season count stays 1, episode count is 2
        reloaded = repo.get_series(series.id)
        assert reloaded is not None
        assert reloaded.season_count == 1
        assert reloaded.episode_count == 2

    def test_special_and_ova_separate_from_regular_seasons(self, migrated_db):
        repo = MediaRepository(migrated_db)
        series, _ = repo.upsert_series(
            TVSeries(
                media=MediaItem(
                    content_type=ContentType.TV_SERIES,
                    source_id="anime-x",
                    canonical_url="https://khdiamond.net/tvshows/anime-x/",
                    title_english="Anime X",
                )
            )
        )
        repo.upsert_episode(
            Episode(series_id=series.id, season_number=1, episode_number=1, title="Ep 1")
        )
        sp_ep, _ = repo.upsert_special(
            Special(series_id=series.id, episode_number=1, title="New Year Special")
        )
        ova_ep, _ = repo.upsert_ova(
            OVA(series_id=series.id, episode_number=1, title="OVA 1")
        )
        assert isinstance(sp_ep, Episode) and sp_ep.grouping == EpisodeGrouping.SPECIAL
        assert isinstance(ova_ep, Episode) and ova_ep.grouping == EpisodeGrouping.OVA
        assert sp_ep.identity_code == "SP01"
        assert ova_ep.identity_code == "OVA01"
        assert len(repo.list_episodes(series.id, grouping=EpisodeGrouping.SEASON)) == 1
        assert len(repo.list_episodes(series.id, grouping=EpisodeGrouping.SPECIAL)) == 1
        assert len(repo.list_episodes(series.id, grouping=EpisodeGrouping.OVA)) == 1

        # Standalone Special and OVA are also supported as separate MediaItems
        standalone_ova, _ = repo.upsert_ova(
            OVA(
                title="Standalone OVA",
                source_id="ova-standalone",
                canonical_url="https://khdiamond.net/movies/ova-standalone/",
            )
        )
        assert isinstance(standalone_ova, MediaItem)
        assert standalone_ova.content_type == ContentType.OVA

    def test_reconciles_legacy_catalog_movie(self, migrated_db):
        legacy = LegacyCatalogMovie(
            title="បងធំក្នុងដែនដីមាស",
            url="https://khdiamond.net/movies/kgf-2/",
            slug="kgf-2",
            year="2022",
            poster="https://khdiamond.net/poster.jpg",
        )
        domain = Movie.from_catalog_movie(legacy)
        saved, created = MediaRepository(migrated_db).upsert_movie(domain)
        assert created is True
        assert saved.media.title_khmer == "បងធំក្នុងដែនដីមាស"
        assert saved.media.year == 2022

    def test_artwork_people_genres_and_source_records(self, migrated_db):
        repo = MediaRepository(migrated_db)
        movie, _ = repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="haikyu",
                    canonical_url="https://khdiamond.net/movies/haikyu/",
                    title_english="HAIKYU!!",
                )
            )
        )
        repo.upsert_artwork(
            Artwork(
                media_item_id=movie.id,
                kind="poster",
                remote_url="https://khdiamond.net/wp-content/uploads/p.jpg",
            )
        )
        repo.replace_people(
            movie.id,
            [
                Person(name="Susumu Mitsunaka", role="director"),
                Person(name="Ayumu Murase", role="cast"),
            ],
        )
        repo.set_genres(movie.id, [Genre(name="Animation"), Genre(name="Sports")])
        repo.upsert_source_record(
            SourceRecord(
                media_item_id=movie.id,
                provider="khdiamond",
                source_id="haikyu",
                slug="haikyu",
                page_url="https://khdiamond.net/movies/haikyu/",
                content_type=ContentType.MOVIE,
            )
        )
        assert len(repo.list_artwork(movie.id)) == 1
        assert [p.name for p in repo.list_people(movie.id, role="director")] == ["Susumu Mitsunaka"]
        assert [p.name for p in repo.list_people(movie.id, role="cast")] == ["Ayumu Murase"]
        assert [g.name for g in repo.list_genres(movie.id)] == ["Animation", "Sports"]
        assert len(repo.list_source_records(movie.id)) == 1


class TestAccountAccessAndQueueSecurity:
    def test_one_movie_mapped_to_multiple_accounts_without_duplicating_movie(self, migrated_db):
        media_repo = MediaRepository(migrated_db)
        acct_repo = AccountRepository(migrated_db)
        movie, _ = media_repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="shared-mov",
                    canonical_url="https://khdiamond.net/movies/shared-mov/",
                    title_english="Shared Movie",
                )
            )
        )
        acc_a = acct_repo.upsert_account(Account.from_identifier("alice@example.test"))
        acc_b = acct_repo.upsert_account(Account.from_identifier("bob@example.test"))
        assert "alice@example.test" not in acc_a.email_masked

        acct_repo.upsert_access(
            AccountMediaAccess(
                account_id=acc_a.id,
                media_item_id=movie.id,
                access_state=AccessState.CONFIRMED,
                evidence_source="library_sync",
                observed_qualities=("720", "1080"),
            )
        )
        acct_repo.upsert_access(
            AccountMediaAccess(
                account_id=acc_b.id,
                media_item_id=movie.id,
                access_state=AccessState.CONFIRMED,
                evidence_source="library_sync",
            )
        )
        assert media_repo.count_by_type()["MOVIE"] == 1
        mappings = acct_repo.list_access_for_target(movie.id, only_confirmed=True)
        assert {m.account_id for m in mappings} == {acc_a.id, acc_b.id}

        # Non-secret session metadata persisted
        sess = acct_repo.upsert_session(
            AccountSessionMetadata(
                account_id=acc_a.id,
                status=SessionStatus.ACTIVE,
                vault_key_ref="vault://sessions/a",
            )
        )
        assert acct_repo.latest_session(acc_a.id).id == sess.id

    def test_download_attempts_and_events_redact_secrets(self, migrated_db):
        media_repo = MediaRepository(migrated_db)
        job_repo = DownloadJobRepository(migrated_db)
        movie, _ = media_repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="sec-mov",
                    canonical_url="https://khdiamond.net/movies/sec-mov/",
                    title_english="Sec Movie",
                )
            )
        )
        job = job_repo.create(
            DownloadJob(
                media_item_id=movie.id,
                content_type=ContentType.MOVIE,
                title="Sec Movie",
                source_url=movie.canonical_url,
                status=JobStatus.QUEUED,
                last_error="https://cdn.example/m.m3u8?token=SUPERSECRET999",
            )
        )
        att = job_repo.record_attempt(
            DownloadAttempt(
                job_id=job.id,
                attempt_number=1,
                outcome="failed",
                error_class=ErrorClass.NETWORK,
                error_message="password=MyPlaintextPass123 failed",
            )
        )
        evt = job_repo.record_event(
            DownloadEvent(
                job_id=job.id,
                event_type="error",
                message="x-stream-token=LEAKED_TOKEN_XYZ",
            )
        )
        assert "SUPERSECRET999" not in (job.last_error or "")
        assert "MyPlaintextPass123" not in (att.error_message or "")
        assert "LEAKED_TOKEN_XYZ" not in (evt.message or "")
