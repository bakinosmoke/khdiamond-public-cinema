"""Account library discovery for KhDiamond (supports both khdm_lib AJAX and HTML cards)."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urljoin

from khdiamon.catalog import (
    BASE_URL,
    canonical_media_url,
    is_authorized_page_url,
    is_authorized_poster_url,
    parse_movies,
    parse_series_catalog,
)
from khdiamon.core.models import ContentType

logger = logging.getLogger("khdiamon.providers.khdiamond.library")

MY_ACCOUNT_URL = BASE_URL + "/my-account/"
AJAX_URL = BASE_URL + "/wp-admin/admin-ajax.php"

_KHDM_LIB_NONCE_RE = re.compile(
    r'var\s+C\s*=\s*\{\s*"ajax"\s*:\s*"[^"]+"\s*,\s*"nonce"\s*:\s*"([a-zA-Z0-9]+)"\s*\}\s*;[^\n]*\n\s*var\s+\$lib\s*=\s*\$\([\'"]#khdm-lib[\'"]\)',
    re.MULTILINE,
)


@dataclass(frozen=True)
class LibraryEntry:
    """One media item observed in an account's accessible library."""

    url: str
    content_type: ContentType
    title: str = ""
    poster: str | None = None
    english_title: str | None = None
    year: int | None = None


def _has_set_cookie_marker(response, marker: str) -> bool:
    headers = getattr(response, "headers", None)
    if not headers:
        return False
    multi = getattr(headers, "multi_items", None)
    items = multi() if callable(multi) else headers.items()
    for k, v in items:
        if str(k).lower() == "set-cookie" and marker in str(v):
            return True
    return False


def _extract_khdm_lib_nonce(html: str) -> str | None:
    m = _KHDM_LIB_NONCE_RE.search(html or "")
    if m:
        return m.group(1)
    # Fallback: locate `action: 'khdm_lib'` and scan backward in the same IIFE for `"nonce":"..."`
    idx = (html or "").find("khdm_lib")
    if idx != -1:
        window = html[max(0, idx - 3500) : idx]
        matches = re.findall(r'"nonce"\s*:\s*"([a-zA-Z0-9]+)"', window)
        if matches:
            return matches[-1]
    return None


def _fetch_khdm_lib_ajax(
    session,
    html: str,
    page_url: str,
    timeout: int,
) -> list[LibraryEntry]:
    """Query KhDiamond's ``khdm_lib`` AJAX endpoint for the account's purchased titles."""
    post_fn = getattr(session, "post", None)
    if not callable(post_fn):
        return []

    nonce = _extract_khdm_lib_nonce(html)
    if not nonce:
        return []

    headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Origin": BASE_URL,
        "Referer": page_url,
    }

    payload = None
    for attempt in range(2):
        try:
            resp = post_fn(
                AJAX_URL,
                data={"action": "khdm_lib", "nonce": nonce},
                headers=headers,
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("khdm_lib AJAX failed: %s", type(exc).__name__)
            return []

        status = getattr(resp, "status_code", 0)
        data_obj = None
        try:
            data_obj = resp.json()
        except Exception:  # noqa: BLE001
            data_obj = None

        if status == 200 and isinstance(data_obj, dict) and data_obj.get("success") is True:
            payload = data_obj.get("data")
            break

        # First visit after login rotates wordpress_sec_ via khdiamond_rfr_lgck -> reload nonce once
        if attempt == 0 and (
            status == 403
            or (isinstance(data_obj, dict) and data_obj.get("data") == "reload")
        ):
            try:
                refreshed = session.get(
                    page_url, timeout=timeout, headers={"Referer": BASE_URL + "/"}
                )
                if getattr(refreshed, "status_code", 0) == 200:
                    new_nonce = _extract_khdm_lib_nonce(getattr(refreshed, "text", "") or "")
                    if new_nonce:
                        nonce = new_nonce
                        continue
            except Exception:  # noqa: BLE001
                pass
        break

    if not isinstance(payload, list):
        return []

    results: list[LibraryEntry] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        raw_u = str(item.get("u") or "").strip()
        if not raw_u:
            continue
        abs_url = urljoin(BASE_URL + "/", raw_u)
        canonical = canonical_media_url(abs_url)
        if not canonical:
            continue

        kind_code = str(item.get("k") or "").strip().lower()
        if kind_code == "s" or "/tvshows/" in canonical:
            ctype = ContentType.TV_SERIES
        else:
            ctype = ContentType.MOVIE

        title_kh = str(item.get("t") or "").strip()
        title_en = str(item.get("e") or "").strip() or None

        year_val: int | None = None
        raw_y = item.get("y")
        if isinstance(raw_y, int) and 1900 <= raw_y <= 2100:
            year_val = raw_y
        elif isinstance(raw_y, str) and raw_y.strip().isdigit():
            yv = int(raw_y.strip())
            if 1900 <= yv <= 2100:
                year_val = yv

        poster_url: str | None = None
        raw_p = str(item.get("p") or "").strip()
        if raw_p:
            cand_p = urljoin(BASE_URL + "/", raw_p)
            if is_authorized_poster_url(cand_p):
                poster_url = cand_p

        results.append(
            LibraryEntry(
                url=canonical,
                content_type=ctype,
                title=title_kh,
                poster=poster_url,
                english_title=title_en,
                year=year_val,
            )
        )
    return results


def fetch_account_library(
    session,
    *,
    pages: Sequence[str] | None = None,
    timeout: int = 30,
) -> list[LibraryEntry]:
    """Return media entries visible in the authenticated account's library.

    Supports both the post-2026 ``khdm_lib`` AJAX endpoint (including automatic
    post-login ``khdiamond_rfr_lgck`` cookie-rotation refresh) and HTML card
    extraction for offline fixtures and Continue Watching rows.
    """
    targets = list(pages) if pages else [MY_ACCOUNT_URL]
    entries: dict[str, LibraryEntry] = {}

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
            logger.warning(
                "account page %s returned HTTP %s",
                url,
                getattr(response, "status_code", "?"),
            )
            continue

        # If KhDiamond just rotated login cookies via khdiamond_rfr_lgck on first page load,
        # perform one clean follow-up GET so embedded nonces match the active cookie jar.
        if _has_set_cookie_marker(response, "khdiamond_rfr_lgck"):
            try:
                r2 = session.get(
                    url, timeout=timeout, headers={"Referer": BASE_URL + "/"}
                )
                if getattr(r2, "status_code", 0) == 200:
                    response = r2
            except Exception:  # noqa: BLE001
                pass

        final_url = getattr(response, "url", None) or url
        if not is_authorized_page_url(final_url):
            logger.warning("account page %s redirected off-site; skipping", url)
            continue
        html = getattr(response, "text", "") or ""

        # 1. Primary: khdm_lib AJAX JSON library
        for ajax_entry in _fetch_khdm_lib_ajax(session, html, final_url, timeout):
            entries[ajax_entry.url] = ajax_entry

        # 2. HTML cards (Continue Watching `.khd-cw-card`, legacy `<article>`, `.c`, `.r`)
        for movie in parse_movies(html, final_url):
            canonical = canonical_media_url(movie.url)
            if canonical and canonical not in entries:
                yr = int(movie.year) if (movie.year and movie.year.isdigit()) else None
                entries[canonical] = LibraryEntry(
                    url=canonical,
                    content_type=ContentType.MOVIE,
                    title=movie.title,
                    poster=movie.poster,
                    year=yr,
                )
        for series in parse_series_catalog(html, final_url):
            canonical = canonical_media_url(series.url)
            if canonical and canonical not in entries:
                yr = int(series.year) if (series.year and series.year.isdigit()) else None
                entries[canonical] = LibraryEntry(
                    url=canonical,
                    content_type=ContentType.TV_SERIES,
                    title=series.title,
                    poster=series.poster,
                    year=yr,
                )

    return list(entries.values())
