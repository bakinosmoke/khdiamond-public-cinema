"""Account library discovery for KhDiamond.

The KhDiamond account dashboard ("my account") is the page where an
authenticated user sees the content their account is entitled to access. This
module fetches that page and extracts canonical movie / TV-series / episode
links using the same parsers as the public catalog.

IMPORTANT: the exact account-library markup has NOT been verified against the
live site (no authenticated live test is possible in the offline development
environment). The parser below is therefore a best-effort implementation using
the site's known DooPlay structure. If the live account page differs, the fetch
will return an empty list (fail-closed) rather than fabricating access.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from khdiamon.catalog import (
    BASE_URL,
    canonical_media_url,
    is_authorized_page_url,
    parse_movies,
    parse_series_catalog,
)
from khdiamon.core.models import ContentType

logger = logging.getLogger("khdiamon.providers.khdiamond.library")

MY_ACCOUNT_URL = BASE_URL + "/my-account/"


@dataclass(frozen=True)
class LibraryEntry:
    """One media item observed in an account's accessible library."""

    url: str
    content_type: ContentType
    title: str = ""
    poster: str | None = None


def fetch_account_library(
    session,
    *,
    pages: Sequence[str] | None = None,
    timeout: int = 30,
) -> list[LibraryEntry]:
    """Return media entries visible on the authenticated account pages.

    Fails closed: a non-200 response, an off-site redirect, or malformed HTML
    yields an empty result (logged) rather than invented access mappings.
    """
    targets = list(pages) if pages else [MY_ACCOUNT_URL]
    entries: dict = {}
    for url in targets:
        if not is_authorized_page_url(url):
            logger.warning("skipping unauthorized account page %s", url)
            continue
        try:
            response = session.get(
                url, timeout=timeout, headers={"Referer": BASE_URL + "/"}
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("account page request failed for %s: %s", url, type(exc).__name__)
            continue
        if getattr(response, "status_code", 0) != 200:
            logger.warning("account page %s returned HTTP %s", url, getattr(response, "status_code", "?"))
            continue
        final_url = getattr(response, "url", None) or url
        if not is_authorized_page_url(final_url):
            logger.warning("account page %s redirected off-site; skipping", url)
            continue
        html = getattr(response, "text", "") or ""

        for movie in parse_movies(html, final_url):
            canonical = canonical_media_url(movie.url)
            if canonical:
                entries.setdefault(
                    canonical,
                    LibraryEntry(
                        url=canonical,
                        content_type=ContentType.MOVIE,
                        title=movie.title,
                        poster=movie.poster,
                    ),
                )
        for series in parse_series_catalog(html, final_url):
            canonical = canonical_media_url(series.url)
            if canonical:
                entries.setdefault(
                    canonical,
                    LibraryEntry(
                        url=canonical,
                        content_type=ContentType.TV_SERIES,
                        title=series.title,
                        poster=series.poster,
                    ),
                )

    return list(entries.values())
