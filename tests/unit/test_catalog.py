"""Offline tests for global KhDiamond catalog discovery.

The HTML snippets mirror the two markup families observed on the live site:
the paginated ``/movies/`` catalog and WordPress search results.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon.catalog import (
    CatalogError,
    Movie,
    UntrustedUrlError,
    canonical_movie_url,
    fetch_catalog,
    filter_movies,
    is_authorized_page_url,
    iter_catalog,
    movie_from_url,
    parse_movies,
    parse_pagination,
    parse_search_results,
    search_catalog,
    validate_response_url,
)

CATALOG_ARTICLE = """
<article id="post-875755" class="item movies">
  <div class="poster">
    <img class="img-quality" src="https://khdiamond.net/wp-content/themes/dooplay/assets/img/ssss2.png">
    <img src="https://khdiamond.net/wp-content/uploads/2026/11/resized_w480_PS2-scaled.jpg" alt="បងធំក្នុងដែនដីមាស វគ្គ២">
    <div class="rating">8.2</div>
    <a href="https://khdiamond.net/movies/k-g-f-chapter-2/"><div class="see play4"></div></a>
  </div>
  <div class="data">
    <h3><a href="https://khdiamond.net/movies/k-g-f-chapter-2/">បងធំក្នុងដែនដីមាស វគ្គ២</a></h3>
    <span>2022</span>
  </div>
</article>
<article id="post-875537" class="item movies">
  <div class="poster">
    <img class="img-quality" src="https://khdiamond.net/wp-content/themes/dooplay/assets/img/ssss2.png">
    <img src="https://khdiamond.net/wp-content/uploads/2026/11/resized_w480_ps1-scaled.jpg" alt="កោះភ្លេចអនុស្សា">
    <a href="https://khdiamond.net/movies/dgmovlkmxtrw1ki/"><div class="see play4"></div></a>
  </div>
  <div class="data">
    <h3><a href="https://khdiamond.net/movies/dgmovlkmxtrw1ki/">កោះភ្លេចអនុស្សា</a></h3>
    <span>2026</span>
  </div>
</article>
"""

SEARCH_ARTICLE = """
<article>
  <div class="image"><div class="thumbnail animation-2">
    <a href="https://khdiamond.net/movies/bb3zisfansb6u0s/">
      <img src="https://khdiamond.net/wp-content/uploads/2025/11/Poster-1-7.jpg" alt="មុខងារកោសិការ" />
      <span class="movies">Movie</span>
    </a>
  </div></div>
  <div class="details">
    <div class="title"><a href="https://khdiamond.net/movies/bb3zisfansb6u0s/">មុខងារកោសិការ</a></div>
    <div class="meta"><span class="rating">IMDb 6.7</span><span class="year">2024</span></div>
  </div>
</article>
"""

PAGINATION_1 = """
<div class="pagination">
  <span>Page 1 of 22</span><span class="current">1</span>
  <a href='https://khdiamond.net/movies/page/2/' class="inactive">2</a>
  <a class='arrow_pag' href="https://khdiamond.net/movies/page/2/"><i id='nextpagination'></i></a>
</div>
"""

PAGINATION_LAST = """
<div class="pagination"><span>Page 22 of 22</span>
  <a class='arrow_pag' href='https://khdiamond.net/movies/page/21/'><i id='prevpagination'></i></a>
  <span class="current">22</span>
</div>
"""


class TestUrlValidation:
    @pytest.mark.parametrize(
        "url",
        [
            "/movies/k-g-f-chapter-2/",
            "http://khdiamond.net/movies/k-g-f-chapter-2",
            "https://www.khdiamond.net/movies/k-g-f-chapter-2/?utm=1#x",
        ],
    )
    def test_accepts_and_canonicalizes(self, url):
        assert canonical_movie_url(url) == "https://khdiamond.net/movies/k-g-f-chapter-2/"

    @pytest.mark.parametrize(
        "url",
        [
            "https://evil.example/movies/x/",
            "https://khdiamond.net.evil.example/movies/x/",
            "https://evil.example/?u=https://khdiamond.net/movies/x/",
            "https://khdiamond.net/tvshows/x/",
            "https://khdiamond.net/movies/",
            "https://khdiamond.net/movies/x/../y/",
            "https://khdiamond.net/movies/x__trashed/",
            "https://khdiamond.net/movies/feed/",
            "javascript:alert(1)",
            "https://user:pw@khdiamond.net/movies/x/",
        ],
    )
    def test_rejects_untrusted_or_malformed(self, url):
        assert canonical_movie_url(url) is None

    def test_page_url_host_restriction(self):
        assert is_authorized_page_url("https://khdiamond.net/movies/page/2/")
        assert is_authorized_page_url("https://stream.khdiamond.net/x")
        assert not is_authorized_page_url("https://khdiamond.net.evil.example/x")
        assert not is_authorized_page_url("ftp://khdiamond.net/x")
        assert not is_authorized_page_url("https://khdiamond.net:8443/x")

    def test_response_redirect_is_validated(self):
        class Resp:
            url = "https://evil.example/movies/x/"

        with pytest.raises(UntrustedUrlError):
            validate_response_url(Resp(), "https://khdiamond.net/movies/x/")

    def test_missing_response_url_falls_back_to_request(self):
        class Resp:
            pass

        assert (
            validate_response_url(Resp(), "https://khdiamond.net/movies/x/")
            == "https://khdiamond.net/movies/x/"
        )

    def test_movie_from_url_uses_slug_as_title(self):
        movie = movie_from_url("https://khdiamond.net/movies/k-g-f-chapter-2/")
        assert movie is not None
        assert movie.title == "k-g-f-chapter-2"
        assert movie.slug == "k-g-f-chapter-2"


class TestCatalogParsing:
    def test_parses_catalog_articles(self):
        movies = parse_movies(CATALOG_ARTICLE)
        assert [m.title for m in movies] == [
            "បងធំក្នុងដែនដីមាស វគ្គ២",
            "កោះភ្លេចអនុស្សា",
        ]
        assert [m.year for m in movies] == ["2022", "2026"]
        assert movies[0].url == "https://khdiamond.net/movies/k-g-f-chapter-2/"
        assert movies[0].poster.endswith("resized_w480_PS2-scaled.jpg")
        assert all("ssss2.png" not in (m.poster or "") for m in movies)

    def test_parses_search_articles(self):
        movies = parse_movies(SEARCH_ARTICLE)
        assert len(movies) == 1
        assert movies[0].title == "មុខងារកោសិការ"
        assert movies[0].year == "2024"

    def test_deduplicates_same_movie_and_prefers_title_anchor(self):
        html = """
        <article>
          <a href="/movies/up/"><span class="movies">Movie</span></a>
          <div class="title"><a href="/movies/up/">Up</a></div>
        </article>
        <article><h3><a href="/movies/up/">Up (duplicate)</a></h3></article>
        """
        movies = parse_movies(html)
        assert len(movies) == 1
        assert movies[0].title == "Up (duplicate)"

    def test_skips_malformed_and_untrusted_entries(self):
        html = """
        <article><a href="/movies/no-title/"><img alt=""></a></article>
        <article><h3><a href="https://evil.example/movies/offsite/">Offsite</a></h3></article>
        <article><h3><a href="/movies/gone__trashed/">Gone</a></h3></article>
        <article><h3><a href="/movies/valid/">Valid</a></h3></article>
        """
        assert [m.url for m in parse_movies(html)] == [
            "https://khdiamond.net/movies/valid/"
        ]

    def test_entities_are_unescaped(self):
        html = '<article><h3><a href="/movies/a-b/">A &amp; B</a></h3></article>'
        assert parse_movies(html)[0].title == "A & B"

    def test_filter_movies(self):
        movies = parse_movies(CATALOG_ARTICLE)
        assert [m.slug for m in filter_movies(movies, "កោះ")] == ["dgmovlkmxtrw1ki"]
        assert [m.slug for m in filter_movies(movies, "K-G-F")] == ["k-g-f-chapter-2"]
        assert filter_movies(movies, "missing") == []


class TestPagination:
    def test_first_page_next(self):
        page = parse_pagination(PAGINATION_1, "https://khdiamond.net/movies/")
        assert page.current == 1
        assert page.total == 22
        assert page.next_url == "https://khdiamond.net/movies/page/2/"

    def test_last_page_has_no_next(self):
        page = parse_pagination(PAGINATION_LAST, "https://khdiamond.net/movies/page/22/")
        assert page.current == 22
        assert page.total == 22
        assert page.next_url is None

    def test_untrusted_next_link_is_rejected(self):
        html = (
            '<div class="pagination"><span>Page 1 of 2</span>'
            '<a href="https://evil.example/movies/page/2/">2</a></div>'
        )
        with pytest.raises(UntrustedUrlError):
            parse_pagination(html, "https://khdiamond.net/movies/")

    def test_missing_pagination(self):
        page = parse_pagination("<html></html>", "https://khdiamond.net/movies/")
        assert page.current is None
        assert page.total is None
        assert page.next_url is None


class _Resp:
    def __init__(self, text, status=200, url=None):
        self.text = text
        self.status_code = status
        self.url = url


class _Session:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url, *a, **k):
        self.calls.append(url)
        if url not in self.pages:
            return _Resp("", 404)
        value = self.pages[url]
        return value if isinstance(value, _Resp) else _Resp(value)


def _page(n, total, movies_html):
    nxt = f'<span>Page {n} of {total}</span>'
    if n < total:
        nxt += f'<a href="https://khdiamond.net/movies/page/{n + 1}/">{n + 1}</a>'
    return f'<div class="pagination">{nxt}</div>{movies_html}'


def _movie(slug, title):
    return (
        f'<article class="item movies"><div class="data"><h3>'
        f'<a href="https://khdiamond.net/movies/{slug}/">{title}</a>'
        f"</h3><span>2020</span></div></article>"
    )


class TestIterCatalog:
    def test_follows_dynamic_pagination(self):
        session = _Session({
            "https://khdiamond.net/movies/": _page(1, 3, _movie("a", "A")),
            "https://khdiamond.net/movies/page/2/": _page(2, 3, _movie("b", "B")),
            "https://khdiamond.net/movies/page/3/": _page(3, 3, _movie("c", "C")),
        })
        pages = list(iter_catalog(session, delay=0))
        assert [[m.slug for m in page] for page in pages] == [["a"], ["b"], ["c"]]
        assert session.calls == [
            "https://khdiamond.net/movies/",
            "https://khdiamond.net/movies/page/2/",
            "https://khdiamond.net/movies/page/3/",
        ]

    def test_cycle_guard_prevents_repeat(self):
        session = _Session({
            "https://khdiamond.net/movies/": _page(1, 2, _movie("a", "A")),
            "https://khdiamond.net/movies/page/2/": (
                '<div class="pagination"><span>Page 2 of 2</span>'
                '<a href="https://khdiamond.net/movies/">1</a></div>'
            ),
        })
        pages = list(iter_catalog(session, delay=0))
        assert len(pages) == 2
        assert len(session.calls) == 2

    def test_http_error_raises(self):
        session = _Session({})
        with pytest.raises(CatalogError):
            list(iter_catalog(session, delay=0))

    def test_offsite_redirect_raises(self):
        session = _Session({
            "https://khdiamond.net/movies/": _Resp(
                _page(1, 1, _movie("a", "A")),
                url="https://evil.example/movies/",
            )
        })
        with pytest.raises(UntrustedUrlError):
            list(iter_catalog(session, delay=0))

    def test_fetch_deduplicates_across_pages(self):
        session = _Session({
            "https://khdiamond.net/movies/": _page(1, 2, _movie("a", "A")),
            "https://khdiamond.net/movies/page/2/": _page(2, 2, _movie("a", "A")),
        })
        movies = fetch_catalog(session, delay=0)
        assert [m.slug for m in movies] == ["a"]


class TestSearch:
    def test_search_catalog(self):
        session = _Session({
            "https://khdiamond.net/?s=cells+at+work": _Resp(SEARCH_ARTICLE),
        })
        movies = search_catalog(session, "cells at work")
        assert [m.slug for m in movies] == ["bb3zisfansb6u0s"]
        assert session.calls == ["https://khdiamond.net/?s=cells+at+work"]

    def test_parse_search_results_compatibility(self):
        assert parse_search_results(SEARCH_ARTICLE) == [
            {
                "title": "មុខងារកោសិការ",
                "url": "https://khdiamond.net/movies/bb3zisfansb6u0s/",
            }
        ]

    def test_movie_dict_roundtrip(self):
        movie = Movie(
            title="A",
            url="https://khdiamond.net/movies/a/",
            slug="a",
            year="2020",
            poster="https://khdiamond.net/p.jpg",
        )
        assert Movie.from_dict(movie.to_dict()) == movie
