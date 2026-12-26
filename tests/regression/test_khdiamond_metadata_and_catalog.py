"""Regression tests for KhDiamond metadata provider, synopsis extraction, and catalog intelligence."""

from __future__ import annotations

from pathlib import Path

from khdiamon.catalog import (
    canonical_episode_url,
    canonical_media_url,
    canonical_movie_url,
    canonical_series_url,
    parse_series_catalog,
)
from khdiamon.core import CoreEngine
from khdiamon.core.models import ContentType, EpisodeGrouping, ScanStatus
from khdiamon.providers.khdiamond import (
    KhDiamondMetadataClient,
    parse_page,
    run_self_test,
)
from khdiamon.providers.khdiamond.selectors import redact_html_for_debug

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


class _FakeResponse:
    def __init__(self, text: str, url: str, status_code: int = 200):
        self.text = text
        self.url = url
        self.status_code = status_code


class _FakeSession:
    def __init__(self, pages: dict[str, _FakeResponse]):
        self.pages = pages

    def get(self, url: str, timeout: int = 30, headers=None):
        return self.pages[url]


def test_khdiamond_provider_self_test_passes():
    assert run_self_test() == 0


def test_dooplay_movie_fixture_synopsis_ratings_genres_and_people(tmp_path: Path):
    fixture = FIXTURES_DIR / "dooplay_movie_haikyu.html"
    client = KhDiamondMetadataClient()
    payload = client.parse_from_html_file(
        fixture,
        page_url="https://khdiamond.net/movies/o3aahtf79cphdug/",
        debug=True,
    )

    assert payload["debug"]["synopsis_found"] is True
    content = payload["content"]
    assert content["type"] == "MOVIE"
    assert content["titles"]["khmer"] == "សមរភូមិជើងឯកបាល់ទះ"
    assert content["titles"]["english"] == "HAIKYU!! The Dumpster Battle"
    assert content["titles"]["original"] == "劇場版ハイキュー!! ゴミ捨て場の決戦"
    assert content["tagline"] == "Let's play a game that can't be repeated."
    assert content["year"] == "2024"
    assert content["runtime_minutes"] == 84
    assert content["age_rating"] == "PG-13"

    # Synopsis must include both short sentence (<25 chars) and multi-line paragraph,
    # and exclude "Loading..", "កំពុងផ្ទុក..", "[HAIKYU!!...]", "ចំណងជើងដើម", and comments.
    synopsis_kh = content["synopsis"]["khmer_or_page"]
    assert synopsis_kh is not None
    assert "សង្ខេបជាភាសាខ្មែរ។" in synopsis_kh
    assert "ក្រុមបាល់ទះវិទ្យាល័យ Karasuno" in synopsis_kh
    assert "ការប្រកួតដែលមិនអាចត្រឡប់ក្រោយបាន។" in synopsis_kh
    assert "\n\n" in synopsis_kh
    assert "Loading" not in synopsis_kh
    assert "កំពុងផ្ទុក" not in synopsis_kh
    assert "ចំណងជើងដើម" not in synopsis_kh
    assert "មតិអ្នកទស្សនា" not in synopsis_kh
    assert "user comment" not in synopsis_kh

    # Header mega-menu genres (Horror, Crime, Western, Romance) must NOT pollute movie genres
    assert content["genres"] == ["Animation - គំនូរជីវចល", "Sport - កីឡា"]
    assert content["countries_or_categories"] == ["ជប៉ុន"]

    # Separate ratings
    rating = content["rating"]
    assert rating["site_rating"] == 9.5
    assert rating["site_vote_count"] == 10
    assert rating["imdb_rating"] == 7.8
    assert rating["imdb_vote_count"] == 1200
    assert rating["tmdb_rating"] == 7.314
    assert rating["tmdb_vote_count"] == 420

    # Artwork skips ssss2.png placeholder and uses data-lazy-src
    art = content["artwork"]
    assert art["poster_url"] == "https://khdiamond.net/wp-content/uploads/2024/05/haikyu-poster.jpg"
    assert art["backdrop_url"] == "https://khdiamond.net/wp-content/uploads/2024/05/haikyu-backdrop.jpg"
    assert all("ssss2.png" not in img["url"] for img in art["gallery"])

    # Director & Cast strictly separated
    assert [d["name"] for d in content["director"]] == ["Susumu Mitsunaka"]
    assert [c["name"] for c in content["cast"]] == ["Ayumu Murase", "Kaito Ishikawa"]
    assert content["cast"][0]["role"] == "Shoyo Hinata"

    # Full SQLite ingestion check
    with CoreEngine(db_path=tmp_path / "khd.db", library_root=tmp_path / "lib") as engine:
        bundle = engine.metadata.ingest_html_file(
            fixture, page_url="https://khdiamond.net/movies/o3aahtf79cphdug/"
        )
        assert bundle.media.title_khmer == "សមរភូមិជើងឯកបាល់ទះ"
        assert bundle.media.title_english == "HAIKYU!! The Dumpster Battle"
        assert bundle.media.title_original == "劇場版ハイキュー!! ゴミ捨て場の決戦"
        assert bundle.media.year == 2024
        assert bundle.media.khdiamond_rating == 9.5
        assert bundle.media.imdb_rating == 7.8
        assert bundle.media.tmdb_rating == 7.314
        assert "សង្ខេបជាភាសាខ្មែរ។" in (bundle.media.synopsis_khmer or "")
        assert [d.name for d in bundle.directors] == ["Susumu Mitsunaka"]
        assert [c.name for c in bundle.cast] == ["Ayumu Murase", "Kaito Ishikawa"]


def test_dooplay_series_fixture_variants_specials_and_ova(tmp_path: Path):
    fixture = FIXTURES_DIR / "dooplay_series_variants.html"
    with CoreEngine(db_path=tmp_path / "khd.db", library_root=tmp_path / "lib") as engine:
        bundle = engine.metadata.ingest_html_file(
            fixture, page_url="https://khdiamond.net/tvshows/qjbehr68s1gebux/"
        )
        assert bundle.media.content_type == ContentType.TV_SERIES
        assert bundle.media.title_khmer == "ក្រុមអ្នកលេង ភីកគី ព’ឡាញដឺ"
        assert bundle.media.title_english == "Peaky Blinders"
        assert bundle.media.year == 2013
        assert bundle.media.age_rating == "TV-MA"
        assert bundle.media.imdb_rating == 8.8
        assert bundle.media.tmdb_rating == 8.542
        # Even though [Peaky Blinders] appeared at the top of .wp-content before the Khmer paragraphs,
        # both Khmer paragraphs must be extracted!
        assert "គ្រួសារ Shelby" in (bundle.media.synopsis_khmer or "")
        assert "Thomas Shelby" in (bundle.media.synopsis_khmer or "")

        assert len(bundle.seasons) == 4
        assert len(bundle.episodes) == 6
        identities = [ep.identity_code for ep in bundle.episodes]
        assert "S01E01-A" in identities
        assert "S01E01-B" in identities
        assert "S01E02" in identities
        assert "S02E01" in identities

        specials = [ep for ep in bundle.episodes if ep.grouping == EpisodeGrouping.SPECIAL]
        ovas = [ep for ep in bundle.episodes if ep.grouping == EpisodeGrouping.OVA]
        assert len(specials) == 1
        assert len(ovas) == 1
        assert specials[0].canonical_url == "https://khdiamond.net/episodes/peaky-special-1/"
        assert ovas[0].canonical_url == "https://khdiamond.net/episodes/peaky-ova-1/"


def test_standalone_episode_page_parsing_and_ingestion(tmp_path: Path):
    ep_html = """
    <html><head><title>ភាគទី 1 : Episode 1 (A) – KhDiaMonD</title></head>
    <body><main id="single">
      <h1>ភាគទី 1 : Episode 1 (A)</h1>
      <a href="https://khdiamond.net/tvshows/qjbehr68s1gebux/">ក្រុមអ្នកលេង ភីកគី ព’ឡាញដឺ</a>
      <p>S1 - E1 • Sep. 12, 2013 • 26 Min.</p>
      <span>ឥតគិតថ្លៃ</span>
      <h2>សង្ខេប</h2>
      <div class="wp-content">ការចាប់ផ្តើមនៃគ្រួសារ Shelby នៅក្នុងភាគទី 1 (A)។</div>
    </main></body></html>
    """
    ep_url = "https://khdiamond.net/episodes/peaky-s1e1a/"
    parsed = parse_page(ep_html, ep_url)
    assert parsed["content"]["type"] == "EPISODE"
    assert parsed["episode"]["identity"] == "S01E01-A"
    assert parsed["episode"]["is_free"] is True
    assert "ការចាប់ផ្តើម" in (parsed["content"]["synopsis"]["khmer_or_page"] or "")

    with CoreEngine(db_path=tmp_path / "khd.db", library_root=tmp_path / "lib") as engine:
        bundle = engine.metadata.ingest_html(ep_html, ep_url)
        assert bundle.media.content_type == ContentType.TV_SERIES
        assert len(bundle.episodes) == 1
        assert bundle.episodes[0].identity_code == "S01E01-A"


def test_canonical_urls_and_tvshows_catalog_scan_with_resume(tmp_path: Path):
    assert canonical_movie_url("https://khdiamond.net/movies/abc-123/") == "https://khdiamond.net/movies/abc-123/"
    assert canonical_movie_url("https://khdiamond.net/movies/abc__trashed/") is None
    assert (
        canonical_movie_url("https://khdiamond.net/movies/abc__trashed/", allow_trashed=True)
        == "https://khdiamond.net/movies/abc__trashed/"
    )
    assert canonical_series_url("/tvshows/qjbehr68s1gebux") == "https://khdiamond.net/tvshows/qjbehr68s1gebux/"
    assert canonical_episode_url("/episodes/peaky-s1e1a") == "https://khdiamond.net/episodes/peaky-s1e1a/"
    assert canonical_media_url("https://khdiamond.net/tvshows/qjbehr68s1gebux/") == "https://khdiamond.net/tvshows/qjbehr68s1gebux/"

    page1_html = """
    <html><body>
      <article class="item tvshows">
        <div class="poster"><img src="https://khdiamond.net/wp-content/uploads/s1.jpg"></div>
        <div class="data"><h3><a href="https://khdiamond.net/tvshows/series-one/">Series One</a></h3><span class="year">2023</span></div>
      </article>
      <div class="pagination"><span>Page 1 of 2</span><a href="https://khdiamond.net/tvshows/page/2/">2</a></div>
    </body></html>
    """
    page2_html = """
    <html><body>
      <article class="item tvshows">
        <div class="poster"><img src="https://khdiamond.net/wp-content/uploads/s2.jpg"></div>
        <div class="data"><h3><a href="https://khdiamond.net/tvshows/series-two/">Series Two</a></h3><span class="year">2024</span></div>
      </article>
      <div class="pagination"><span>Page 2 of 2</span></div>
    </body></html>
    """
    entries = parse_series_catalog(page1_html)
    assert len(entries) == 1
    assert entries[0].slug == "series-one"

    fake_session = _FakeSession(
        {
            "https://khdiamond.net/tvshows/": _FakeResponse(page1_html, "https://khdiamond.net/tvshows/"),
            "https://khdiamond.net/tvshows/page/2/": _FakeResponse(page2_html, "https://khdiamond.net/tvshows/page/2/"),
        }
    )

    with CoreEngine(db_path=tmp_path / "khd.db", library_root=tmp_path / "lib") as engine:
        # First scan capped at 1 page -> ScanStatus.CAPPED with next_cursor_url
        capped_scan = engine.catalog.scan_public_tvshows(fake_session, max_pages=1)
        assert capped_scan.status == ScanStatus.CAPPED
        assert capped_scan.next_cursor_url == "https://khdiamond.net/tvshows/page/2/"
        assert engine.media.counts()["TV_SERIES"] == 1

        # Resume scan from checkpoint -> ScanStatus.COMPLETE with 2 series persisted
        completed_scan = engine.catalog.resume_scan(
            fake_session, capped_scan.id, scan_scope="public_tvshows"
        )
        assert completed_scan.status == ScanStatus.COMPLETE
        assert completed_scan.items_discovered == 2
        assert engine.media.counts()["TV_SERIES"] == 2


def test_debug_html_redaction_strips_nonces_tokens_and_emails():
    raw_html = """
    <html><body>
      <script>var dtAjax = {"url":"/wp-admin/admin-ajax.php","nonce":"secretNonce999","token":"eyJhbGciOi"};</script>
      <input type="hidden" name="_wpnonce" value="abc123secret">
      <p>Logged in as member.user@example.com</p>
    </body></html>
    """
    redacted = redact_html_for_debug(raw_html)
    assert "secretNonce999" not in redacted
    assert "eyJhbGciOi" not in redacted
    assert "abc123secret" not in redacted
    assert "member.user@example.com" not in redacted
    assert "[REDACTED]" in redacted
    assert "[REDACTED_EMAIL]" in redacted

