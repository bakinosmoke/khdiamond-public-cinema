"""Global KhDiamond movie-catalog discovery and search.

The public ``/movies/`` catalog is paginated by the site (currently 22 pages)
and is **not** an account-entitlement list.  Discovery here is intentionally
global; account selection happens later at download time, and only configured,
enabled accounts are ever tried.

All URLs are validated against the authorized KhDiamond host before use, and
redirect destinations are checked before parsing.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit

logger = logging.getLogger("khdiamon.catalog")

BASE_URL = "https://khdiamond.net"
AUTHORIZED_ROOT = "khdiamond.net"
MOVIE_HOSTS = frozenset({AUTHORIZED_ROOT, "www." + AUTHORIZED_ROOT})
TRUSTED_IMAGE_HOSTS = frozenset({"image.tmdb.org"})
CATALOG_URL = BASE_URL + "/movies/"
TVSHOWS_CATALOG_URL = BASE_URL + "/tvshows/"
RESERVED_SLUGS = frozenset({"feed"})
_PAGE_TEXT_RE = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE)
_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_YEAR_RE = re.compile(r"^(19|20)\d{2}$")


class CatalogError(RuntimeError):
    """A catalog page could not be fetched or understood."""


class UntrustedUrlError(CatalogError):
    """A URL or redirect pointed outside the authorized website."""


# --------------------------------------------------------------------------- #
# URL validation
# --------------------------------------------------------------------------- #


def is_authorized_page_url(url: str) -> bool:
    """True for http(s) URLs on khdiamond.net or its subdomains."""
    if not url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    if not parts.hostname or parts.username or parts.password:
        return False
    if port not in (None, 80, 443):
        return False
    host = parts.hostname.lower().rstrip(".")
    return host == AUTHORIZED_ROOT or host.endswith("." + AUTHORIZED_ROOT)


def is_authorized_poster_url(url: str) -> bool:
    """True for safe poster image URLs on khdiamond.net or image.tmdb.org."""
    if is_authorized_page_url(url):
        return True
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return host in TRUSTED_IMAGE_HOSTS


def _canonical_route_url(
    url: str,
    route_prefix: str,
    base_url: str = BASE_URL,
    *,
    allow_trashed: bool = False,
) -> str | None:
    if not url or not isinstance(url, str):
        return None
    absolute = urljoin(base_url, url.strip())
    if not is_authorized_page_url(absolute):
        return None
    parts = urlsplit(absolute)
    host = (parts.hostname or "").lower().rstrip(".")
    if host not in MOVIE_HOSTS:
        return None
    path = re.sub(r"/{2,}", "/", parts.path)
    match = re.fullmatch(rf"/{route_prefix}/([A-Za-z0-9_-]+)/?", path)
    if not match:
        return None
    slug = match.group(1)
    if slug.lower() in RESERVED_SLUGS:
        return None
    if not allow_trashed and slug.endswith("__trashed"):
        return None
    if not _SLUG_RE.fullmatch(slug):
        return None
    return f"{BASE_URL}/{route_prefix}/{slug}/"


def canonical_movie_url(
    url: str, base_url: str = BASE_URL, *, allow_trashed: bool = False
) -> str | None:
    """Return a canonical ``https://khdiamond.net/movies/<slug>/`` URL.

    Rejects off-site hosts, userinfo, query tricks, trashed posts (unless
    ``allow_trashed=True`` for read-only metadata inspection), feeds, and
    anything that is not a single movie path.
    """
    return _canonical_route_url(
        url, "movies", base_url, allow_trashed=allow_trashed
    )


def canonical_series_url(
    url: str, base_url: str = BASE_URL, *, allow_trashed: bool = False
) -> str | None:
    """Return a canonical ``https://khdiamond.net/tvshows/<slug>/`` URL."""
    return _canonical_route_url(
        url, "tvshows", base_url, allow_trashed=allow_trashed
    )


def canonical_episode_url(
    url: str, base_url: str = BASE_URL, *, allow_trashed: bool = False
) -> str | None:
    """Return a canonical ``https://khdiamond.net/episodes/<slug>/`` URL."""
    return _canonical_route_url(
        url, "episodes", base_url, allow_trashed=allow_trashed
    )


def canonical_media_url(
    url: str, base_url: str = BASE_URL, *, allow_trashed: bool = False
) -> str | None:
    """Return a canonical movie, TV series, or episode URL on khdiamond.net."""
    for fn in (canonical_movie_url, canonical_series_url, canonical_episode_url):
        res = fn(url, base_url, allow_trashed=allow_trashed)
        if res is not None:
            return res
    return None


def validate_response_url(response, requested_url: str) -> str:
    """Validate the final URL after redirects; return it when authorized."""
    final = getattr(response, "url", None) or requested_url
    if not is_authorized_page_url(final):
        raise UntrustedUrlError(f"redirect left the authorized site: {final}")
    return final


def movie_from_url(url: str) -> Movie | None:
    canonical = canonical_movie_url(url)
    if not canonical:
        return None
    slug = canonical.rstrip("/").rsplit("/", 1)[-1]
    return Movie(title=slug, url=canonical, slug=slug)


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Movie:
    title: str
    url: str
    slug: str = ""
    year: str | None = None
    poster: str | None = None

    def __post_init__(self) -> None:
        if not self.slug:
            slug = self.url.rstrip("/").rsplit("/", 1)[-1]
            object.__setattr__(self, "slug", slug)

    def to_dict(self) -> dict[str, str | None]:
        return {
            "title": self.title,
            "url": self.url,
            "slug": self.slug,
            "year": self.year,
            "poster": self.poster,
        }

    @classmethod
    def from_dict(cls, data: dict[str, str | None]) -> Movie:
        return cls(
            title=str(data.get("title") or ""),
            url=str(data.get("url") or ""),
            slug=str(data.get("slug") or ""),
            year=data.get("year"),
            poster=data.get("poster"),
        )


@dataclass(frozen=True)
class Pagination:
    current: int | None
    total: int | None
    next_url: str | None


# --------------------------------------------------------------------------- #
# HTML parsing
# --------------------------------------------------------------------------- #


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


class _MovieHTMLParser(HTMLParser):
    def __init__(
        self,
        base_url: str,
        url_normalizer: Callable[[str, str], str | None] = canonical_movie_url,
    ):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.url_normalizer = url_normalizer
        self._articles: list[dict] = []
        self._anchors: list[dict] = []
        self._title_containers: list[bool] = []
        self._heading_depth = 0
        self._year_spans: list[bool] = []
        self.found: list[dict] = []

    def handle_starttag(self, tag, attrs):
        attrs = {k.lower(): (v or "") for k, v in attrs}
        tag = tag.lower()
        if tag == "article":
            self._articles.append({
                "links": {},
                "title": "",
                "title_priority": 0,
                "year": "",
                "poster": "",
                "img_alt": "",
            })
            return
        if not self._articles:
            return
        article = self._articles[-1]
        if tag == "div":
            classes = attrs.get("class", "").split()
            self._title_containers.append("title" in classes)
        elif tag in ("h1", "h2", "h3", "h4"):
            self._heading_depth += 1
        elif tag == "span":
            self._year_spans.append("year" in attrs.get("class", "").split())
        elif tag == "a":
            href = attrs.get("href", "")
            self._anchors.append({
                "canonical": self.url_normalizer(href, self.base_url) if href else None,
                "text": "",
                "is_title": self._heading_depth > 0 or any(self._title_containers),
            })
        elif tag == "img":
            alt = _normalize(attrs.get("alt", ""))
            if alt and not article["img_alt"]:
                article["img_alt"] = alt
            src = attrs.get("src") or attrs.get("data-src") or ""
            if src:
                absolute = urljoin(self.base_url, src)
                if (
                    is_authorized_poster_url(absolute)
                    and "themes/dooplay/assets" not in absolute
                    and "ssss2.png" not in absolute
                    and not article["poster"]
                ):
                    article["poster"] = absolute

    def handle_data(self, data):
        if not self._articles:
            return
        article = self._articles[-1]
        if self._anchors:
            self._anchors[-1]["text"] += data
        if self._year_spans and data.strip() and _YEAR_RE.match(data.strip()):
            article["year"] = data.strip()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if not self._articles:
            return
        article = self._articles[-1]
        if tag == "a" and self._anchors:
            anchor = self._anchors.pop()
            canonical = anchor["canonical"]
            if canonical:
                text = _normalize(anchor["text"])
                if text and len(text) > len(article["links"].get(canonical, "")):
                    article["links"][canonical] = text
                priority = 2 if anchor["is_title"] else 1
                if text and (
                    priority > article["title_priority"]
                    or (priority == article["title_priority"] and len(text) > len(article["title"]))
                ):
                    article["title"] = text
                    article["title_priority"] = priority
        elif tag == "div" and self._title_containers:
            self._title_containers.pop()
        elif tag in ("h1", "h2", "h3", "h4") and self._heading_depth:
            self._heading_depth -= 1
        elif tag == "span" and self._year_spans:
            self._year_spans.pop()
        elif tag == "article":
            self._articles.pop()
            # FIX: reset all per-article parser state when an article closes so
            # that unclosed tags inside a malformed article (e.g., a heading or
            # an anchor that is never closed by the site's HTML) don't bleed
            # into the next article and corrupt its title-priority detection.
            self._anchors.clear()
            self._title_containers.clear()
            self._year_spans.clear()
            self._heading_depth = 0

            if not article["links"]:
                return
            first_url = next(iter(article["links"]))
            title = article["title"] or article["img_alt"] or article["links"][first_url]
            if not title:
                return
            self.found.append({
                "title": title,
                "url": first_url,
                "year": article["year"] or None,
                "poster": article["poster"] or None,
            })


def _parse_modern_kg_cards(
    html: str,
    base_url: str,
    url_normalizer: Callable[[str, str], str | None],
) -> list[dict]:
    """Parse post-2026 KhDiamond v2 anchor cards (``a.c``, ``a.r``, ``a.khd-cw-card``, ``a.kl-c``)."""
    try:
        from bs4 import BeautifulSoup
    except Exception:
        return []

    soup = BeautifulSoup(html or "", "html.parser")
    results: list[dict] = []
    for anchor in soup.select("a.c[href], a.r[href], a.khd-cw-card[href], a.kl-c[href]"):
        href = str(anchor.get("href") or "").strip()
        canonical = url_normalizer(href, base_url) if href else None
        if not canonical:
            continue

        title = ""
        for sel in ("h2", "h3", "strong.t", ".kl-t", ".khd-cw-title", ".title"):
            el = anchor.select_one(sel)
            if el:
                title = _normalize(el.get_text(" ", strip=True))
                if title:
                    break
        if not title:
            img_for_alt = anchor.find("img")
            if img_for_alt and img_for_alt.get("alt"):
                title = _normalize(str(img_for_alt.get("alt")))
        if not title:
            continue

        year: str | None = None
        for meta_sel in ("span.m", "span.c", ".kl-m", ".meta"):
            m_el = anchor.select_one(meta_sel)
            if m_el:
                ym = re.search(r"\b((?:19|20)\d{2})\b", m_el.get_text(" ", strip=True))
                if ym:
                    year = ym.group(1)
                    break

        poster: str | None = None
        img = anchor.find("img")
        if img:
            raw_src = (
                img.get("data-src")
                or img.get("data-lazy-src")
                or img.get("src")
                or ""
            )
            if raw_src:
                abs_poster = urljoin(base_url, str(raw_src).strip())
                if (
                    is_authorized_poster_url(abs_poster)
                    and "themes/dooplay/assets" not in abs_poster
                    and "ssss2.png" not in abs_poster
                ):
                    poster = abs_poster

        results.append(
            {
                "title": title,
                "url": canonical,
                "year": year,
                "poster": poster,
            }
        )
    return results


def _parse_catalog_entries(
    html: str,
    base_url: str = BASE_URL,
    url_normalizer: Callable[[str, str], str | None] = canonical_movie_url,
) -> list[Movie]:
    parser = _MovieHTMLParser(base_url, url_normalizer=url_normalizer)
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:  # malformed HTML must not abort discovery
        logger.warning("catalog HTML parse warning: %s", exc)

    combined_raw = list(parser.found)
    combined_raw.extend(_parse_modern_kg_cards(html, base_url, url_normalizer))

    movies: dict[str, Movie] = {}
    for raw in combined_raw:
        url = raw["url"]
        current = movies.get(url)
        if current is None:
            movies[url] = Movie(
                title=raw["title"],
                url=url,
                year=raw["year"],
                poster=raw["poster"],
            )
            continue
        # Keep the richest metadata when the same entry repeats.
        movies[url] = Movie(
            title=raw["title"] if len(raw["title"]) > len(current.title) else current.title,
            url=url,
            year=current.year or raw["year"],
            poster=current.poster or raw["poster"],
        )
    return list(movies.values())


def parse_movies(html: str, base_url: str = BASE_URL) -> list[Movie]:
    """Parse catalog and search HTML, skipping malformed entries."""
    return _parse_catalog_entries(html, base_url, url_normalizer=canonical_movie_url)


def parse_series_catalog(html: str, base_url: str = BASE_URL) -> list[Movie]:
    """Parse ``/tvshows/`` catalog HTML into catalog entries."""
    return _parse_catalog_entries(html, base_url, url_normalizer=canonical_series_url)


def parse_search_results(html: str) -> list[dict]:
    """Backward-compatible dict form used by the original network module."""
    return [{"title": m.title, "url": m.url} for m in parse_movies(html)]


# --------------------------------------------------------------------------- #
# Pagination
# --------------------------------------------------------------------------- #


class _PaginationHTMLParser(HTMLParser):
    """Collect anchor destinations and visible text without regex parsing HTML.

    The previous implementation used a hand-written attribute regex.  Its
    escaped whitespace tokens did not match ordinary HTML, which meant an
    off-site ``next`` link could be ignored and the pagination fallback used
    instead.  HTMLParser also handles reordered, single-quoted and unquoted
    attributes more predictably.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)

    def handle_data(self, data: str) -> None:
        if data:
            self.text.append(data)


def _page_number(url: str) -> int | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    match = re.search(r"/page/(\d+)/?", parts.path)
    if match:
        return int(match.group(1))
    query = parse_qs(parts.query)
    for key in ("paged", "page"):
        values = query.get(key) or []
        if values and values[0].isdigit():
            return int(values[0])
    return None


def _catalog_page_url(page_url: str, page: int) -> str | None:
    try:
        parts = urlsplit(page_url)
    except ValueError:
        return None
    path = re.sub(r"/page/\d+/?$", "", parts.path).rstrip("/")
    if path in ("", "/movies"):
        return f"{BASE_URL}/movies/page/{page}/"
    if path == "/tvshows":
        return f"{BASE_URL}/tvshows/page/{page}/"
    return None


def parse_pagination(html: str, page_url: str = CATALOG_URL) -> Pagination:
    parser = _PaginationHTMLParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception as exc:  # malformed pagination must not crash discovery
        logger.debug("pagination HTML parse warning: %s", exc)
    match = _PAGE_TEXT_RE.search(_normalize(" ".join(parser.text)))
    current = int(match.group(1)) if match else None
    total = int(match.group(2)) if match else None

    # Support post-2026 KhDiamond `.wd` pagination (`<span aria-current="page">1</span>` + `/page/N/`)
    if current is None and html:
        m_cur = re.search(
            r'<span[^>]*aria-current=["\']page["\'][^>]*>\s*(\d+)\s*</span>',
            html,
            re.IGNORECASE,
        )
        if m_cur:
            current = int(m_cur.group(1))
        elif _page_number(page_url) is not None and parser.hrefs:
            if any(_page_number(urljoin(page_url, h)) is not None for h in parser.hrefs):
                current = _page_number(page_url)

    page_numbers_seen: list[int] = []
    for href in parser.hrefs:
        absolute = urljoin(page_url, href)
        num = _page_number(absolute)
        if num is not None:
            if not is_authorized_page_url(absolute):
                raise UntrustedUrlError(f"pagination link left the authorized site: {absolute}")
            page_numbers_seen.append(num)

    if total is None and current is not None and page_numbers_seen:
        total = max([current, *page_numbers_seen])

    next_url: str | None = None
    for href in parser.hrefs:
        absolute = urljoin(page_url, href)
        number = _page_number(absolute)
        if number is None or current is None or number != current + 1:
            continue
        if not is_authorized_page_url(absolute):
            raise UntrustedUrlError(f"pagination link left the authorized site: {absolute}")
        next_url = absolute
        break
    if next_url is None and current is not None and total is not None and current < total:
        next_url = _catalog_page_url(page_url, current + 1)
    return Pagination(current=current, total=total, next_url=next_url)


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #


PageHook = Callable[[int, list[Movie], Pagination], None]


def iter_catalog(
    session,
    start_url: str = CATALOG_URL,
    max_pages: int = 500,
    timeout: int = 30,
    delay: float = 0.0,
    on_page: PageHook | None = None,
) -> Iterator[list[Movie]]:
    """Yield one movie list per catalog page, following links dynamically."""
    if not is_authorized_page_url(start_url):
        raise UntrustedUrlError(f"catalog start URL is not authorized: {start_url}")
    url: str | None = start_url
    seen = set()
    pages = 0
    while url:
        if url in seen:
            logger.warning("catalog pagination cycle at %s; stopping", url)
            break
        seen.add(url)
        pages += 1
        try:
            response = session.get(
                url, timeout=timeout, headers={"Referer": BASE_URL + "/"}
            )
        except Exception as exc:
            raise CatalogError(f"catalog request failed on page {pages}: {exc}") from exc
        if getattr(response, "status_code", 0) != 200:
            raise CatalogError(
                f"catalog page {pages} returned HTTP {getattr(response, 'status_code', '?')}"
            )
        final_url = validate_response_url(response, url)
        final_path = urlsplit(final_url).path.lower()
        if "/my-account" in final_path or "wp-login" in final_path:
            raise CatalogError(
                "catalog endpoint redirected to login; enroll an active account to scan /movies/"
            )
        is_tvshows = "/tvshows" in final_path
        movies = (
            parse_series_catalog(response.text, final_url)
            if is_tvshows
            else parse_movies(response.text, final_url)
        )
        pagination = parse_pagination(response.text, final_url)
        if on_page is not None:
            on_page(pages, movies, pagination)
        yield movies
        if pages >= max_pages:
            if pagination.next_url:
                raise CatalogError(f"catalog exceeded the {max_pages}-page safety limit")
            break
        url = pagination.next_url
        if url and delay > 0:
            time.sleep(delay)


def fetch_catalog(
    session,
    start_url: str = CATALOG_URL,
    max_pages: int = 500,
    timeout: int = 30,
    delay: float = 0.0,
    on_page: PageHook | None = None,
) -> list[Movie]:
    """Fetch every catalog page and return deduplicated movies in site order."""
    movies: dict[str, Movie] = {}
    for page in iter_catalog(
        session,
        start_url=start_url,
        max_pages=max_pages,
        timeout=timeout,
        delay=delay,
        on_page=on_page,
    ):
        for movie in page:
            movies.setdefault(movie.url, movie)
    return list(movies.values())


def search_catalog(session, query: str, timeout: int = 30) -> list[Movie]:
    """Run the site's WordPress search and parse movie results only."""
    query = (query or "").strip()
    if not query:
        return []
    url = f"{BASE_URL}/?s={quote_plus(query)}"
    try:
        response = session.get(url, timeout=timeout, headers={"Referer": BASE_URL + "/"})
    except Exception as exc:
        raise CatalogError(f"search request failed: {exc}") from exc
    if getattr(response, "status_code", 0) != 200:
        raise CatalogError(
            f"search returned HTTP {getattr(response, 'status_code', '?')}"
        )
    final_url = validate_response_url(response, url)
    return parse_movies(response.text, final_url)


def filter_movies(movies: Sequence[Movie], query: str) -> list[Movie]:
    """Case-insensitive local filter over title and slug (all tokens)."""
    tokens = [t for t in (query or "").casefold().split() if t]
    if not tokens:
        return list(movies)
    result = []
    for movie in movies:
        haystack = f"{movie.title} {movie.slug}".casefold()
        if all(token in haystack for token in tokens):
            result.append(movie)
    return result
