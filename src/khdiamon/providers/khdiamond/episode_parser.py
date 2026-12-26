"""KhDiamond standalone Episode detail page parser (``/episodes/<slug>/``)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from khdiamon.providers.khdiamond.movie_parser import (
    extract_access_indicators,
    extract_images,
    extract_release_date,
    extract_runtime,
    extract_synopsis,
    parse_json_ld,
    select_jsonld,
    utc_now,
)
from khdiamon.providers.khdiamond.selectors import (
    SITE_HOST,
    get_main_content_scope,
    text_of,
)
from khdiamon.providers.khdiamond.series_parser import (
    _build_identity,
    _classify_grouping,
    _extract_variant_from_title_or_num,
)


def parse_episode_page(html: str, page_url: str) -> dict[str, Any]:
    """Parse a standalone KhDiamond ``/episodes/<slug>/`` detail page."""
    soup = BeautifulSoup(html, "html.parser")
    soup.base_url = page_url  # type: ignore[attr-defined]

    jsonld_objects = parse_json_ld(soup)
    jsonld = select_jsonld(jsonld_objects, ("TVEpisode", "Episode", "VideoObject", "CreativeWork"))
    scope = get_main_content_scope(soup)
    body_text = text_of(scope) or text_of(soup.body)
    page_title = text_of(soup.title)

    h1 = scope.find("h1") or soup.find("h1")
    ep_title = text_of(h1) or text_of(scope.select_one(".epih1, .data h1")) or page_title or None

    # Find parent TV series URL if linked on the episode page
    parent_series_url: str | None = None
    parent_series_title: str | None = None
    for anchor in scope.find_all("a", href=True):
        href = urljoin(page_url, str(anchor.get("href", "")))
        if "/tvshows/" in urlparse(href).path.lower():
            parent_series_url = href
            parent_series_title = text_of(anchor) or None
            break

    # Determine season & episode number from title/body (e.g. "S1 - E1", "Season 1 Episode 2", "1x02")
    season_number = 1
    ep_raw = "1"
    m_se = re.search(r"\bS\s*(\d+)\s*[-–:]?\s*E\s*(\d+[A-Za-z]?)\b", f"{ep_title or ''} {body_text}", re.IGNORECASE)
    if m_se:
        season_number = int(m_se.group(1))
        ep_raw = m_se.group(2)
    else:
        m_ep = re.search(r"(?:ភាគទី|Episode)\s*(\d+[A-Za-z]?)", f"{ep_title or ''} {body_text}", re.IGNORECASE)
        if m_ep:
            ep_raw = m_ep.group(1)

    episode_number, variant = _extract_variant_from_title_or_num(ep_title, ep_raw)
    grouping = _classify_grouping(season_number, ep_title)
    identity = _build_identity(season_number, episode_number, variant, grouping)

    synopsis = extract_synopsis(soup, jsonld)
    images = extract_images(soup, page_url)
    release_date = jsonld.get("datePublished") or extract_release_date(body_text)
    runtime_minutes = extract_runtime(body_text)
    access_info = extract_access_indicators(soup, body_text)

    episode_entry = {
        "season_number": season_number,
        "episode_number": episode_number,
        "episode_number_label": ep_raw,
        "variant": variant,
        "grouping": grouping,
        "title": ep_title,
        "runtime": f"{runtime_minutes}:00" if runtime_minutes else None,
        "release_date_text": release_date,
        "detail_url": page_url,
        "thumbnail_url": images["poster_url"],
        "is_free": access_info["is_free_badge"],
        "identity": identity,
        "synopsis": synopsis.get("khmer_or_page"),
    }

    return {
        "schema_version": "1.0",
        "source": {
            "site": SITE_HOST,
            "page_url": page_url,
            "content_type": "EPISODE",
            "page_title": page_title or None,
            "parent_series_url": parent_series_url,
            "parent_series_title": parent_series_title,
            "fetched_at_utc": utc_now(),
        },
        "content": {
            "type": "EPISODE",
            "titles": {
                "khmer": ep_title,
                "english": None,
                "original": None,
                "page_title": page_title or None,
            },
            "release_date": release_date,
            "year": str(release_date)[-4:]
            if release_date and re.search(r"\b((?:19|20)\d{2})\b", str(release_date))
            else None,
            "runtime_minutes": runtime_minutes,
            "synopsis": synopsis,
            "access_indicators": access_info,
            "artwork": {
                "poster_url": images["poster_url"],
                "backdrop_url": images["backdrop_url"],
                "gallery": images["all_page_images"],
            },
        },
        "episode": episode_entry,
        "series": None,
        "extraction": {
            "json_ld_blocks_found": len(jsonld_objects),
            "images_found": len(images["all_page_images"]),
            "fields_not_found_are_null": True,
        },
    }
