"""KhDiamond TV Series / Anime detail page parser (DooPlay theme)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from khdiamon.providers.khdiamond.movie_parser import (
     _is_placeholder_image,
    extract_access_indicators,
    extract_genres_and_countries,
    extract_images,
    extract_people,
    extract_rating_fields,
    extract_release_date,
    extract_runtime,
    extract_synopsis,
    extract_tagline,
    extract_title_variants,
    parse_json_ld,
    select_jsonld,
    utc_now,
)
from khdiamon.providers.khdiamond.selectors import (
    CAST_HEADINGS,
    DIRECTOR_HEADINGS,
    FREE_BADGE_MARKERS,
    SITE_HOST,
    get_main_content_scope,
    text_of,
)


def _classify_grouping(season_number: int, title: str | None, raw_label: str | None = None) -> str:
    combined = f"{title or ''} {raw_label or ''}".casefold()
    if re.search(r"\b(?:ova|oad|ona)\b", combined):
        return "ova"
    if season_number == 0 or re.search(r"\b(?:special|specials)\b|ភាគពិសេស", combined):
        return "special"
    return "season"


def _extract_variant_from_title_or_num(title: str | None, ep_num_raw: str) -> tuple[int, str | None]:
    num_match = re.match(r"(\d+)", ep_num_raw.strip())
    episode_number = int(num_match.group(1)) if num_match else 1
    suffix = ep_num_raw.strip()[len(str(episode_number)) :].strip(" -_").upper() if num_match else ""

    variant: str | None = suffix or None
    if not variant and title:
        # Match "(A)", "(B)", "Part A", "Part B" at end of title
        v_match = re.search(r"(?:\(\s*([A-Za-z])\s*\)|\bPart\s+([A-Za-z]))\s*$", title, re.IGNORECASE)
        if v_match:
            variant = (v_match.group(1) or v_match.group(2)).upper()
    return episode_number, variant


def _build_identity(season_number: int, episode_number: int, variant: str | None, grouping: str) -> str:
    if grouping == "ova":
        base = f"OVA{episode_number:02d}"
    elif grouping == "special" and season_number == 0:
        base = f"SP{episode_number:02d}"
    else:
        base = f"S{season_number:02d}E{episode_number:02d}"
    return f"{base}-{variant}" if variant else base


def _parse_structured_dooplay_episodes(
    soup: BeautifulSoup, page_url: str
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Parse structured DooPlay `#seasons .se-c` and `ul.episodios li` blocks if present."""
    scope = get_main_content_scope(soup)
    seasons: dict[int, dict[str, Any]] = {}
    episodes: list[dict[str, Any]] = []

    season_containers = scope.select("#seasons .se-c, .se-c")
    for se_c in season_containers:
        header_el = se_c.select_one(".se-q, .se-t")
        header_txt = text_of(header_el)
        s_num = 1
        s_match = re.search(r"(?:រដូវកាលទី|Season)\s*#?\s*(\d+)", header_txt, re.IGNORECASE)
        if s_match:
            s_num = int(s_match.group(1))
        elif re.search(r"\b(?:special|specials|ova)\b|ភាគពិសេស", header_txt, re.IGNORECASE):
            s_num = 0
        else:
            se_t = se_c.select_one(".se-t")
            if se_t and text_of(se_t).isdigit():
                s_num = int(text_of(se_t))

        seasons.setdefault(
            s_num,
            {
                "season_number": s_num,
                "title": header_txt or f"Season {s_num}",
                "episode_count": 0,
            },
        )

        # Support live KhDiamond `.video-grid .video-card` episode cards
        for card in se_c.select(".video-grid .video-card, .video-card"):
            thumb_link = card.select_one(".thumbnail a[href]") or card.find("a", href=True)
            title_el = card.select_one(".video-text .title, .video-info .title, .title")
            meta_el = card.select_one(".video-text .meta, .meta")
            dur_el = card.select_one(".duration")
            if not thumb_link and not title_el and not meta_el:
                continue

            meta_txt = text_of(meta_el)
            ep_s_num = s_num
            ep_raw = "1"
            m_se = re.search(r"S?\s*(\d+)\s*[-–x]\s*E?\s*(\d+[A-Za-z]?)", meta_txt, re.I)
            if m_se:
                ep_s_num = int(m_se.group(1))
                ep_raw = m_se.group(2)
            else:
                m_ep = re.search(r"(?:ភាគទី|Episode)\s*(\d+[A-Za-z]?)", text_of(title_el), re.I)
                if m_ep:
                    ep_raw = m_ep.group(1)

            title = text_of(title_el) or (text_of(thumb_link) if thumb_link else None)
            detail_url = (
                urljoin(page_url, str(thumb_link.get("href")))
                if thumb_link and thumb_link.get("href")
                else None
            )
            release_text = ""
            m_rel = re.search(
                r"[•·|]\s*([A-Za-z]{3,9}\.?\s+\d{1,2},\s+\d{4}|\d{4}-\d{2}-\d{2})",
                meta_txt,
            )
            if m_rel:
                release_text = m_rel.group(1).strip()

            runtime: str | None = None
            dur_txt = text_of(dur_el)
            m_rt = re.search(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b", dur_txt)
            if m_rt:
                runtime = m_rt.group(1)

            thumb_url: str | None = None
            img = card.find("img")
            if img:
                raw_src = (
                    img.get("data-src")
                    or img.get("data-lazy-src")
                    or img.get("data-original")
                    or img.get("src")
                )
                if raw_src:
                    cand = urljoin(page_url, str(raw_src).strip())
                    if not _is_placeholder_image(cand):
                        thumb_url = cand

            card_text = text_of(card)
            ep_number, variant = _extract_variant_from_title_or_num(title, ep_raw)
            grouping = _classify_grouping(ep_s_num, title, header_txt)
            is_free = any(m.casefold() in card_text.casefold() for m in FREE_BADGE_MARKERS)

            seasons.setdefault(
                ep_s_num,
                {
                    "season_number": ep_s_num,
                    "title": header_txt or f"Season {ep_s_num}",
                    "episode_count": 0,
                },
            )
            episodes.append(
                {
                    "season_number": ep_s_num,
                    "episode_number": ep_number,
                    "episode_number_label": ep_raw,
                    "variant": variant,
                    "grouping": grouping,
                    "title": title,
                    "runtime": runtime,
                    "release_date_text": release_text or None,
                    "detail_url": detail_url,
                    "thumbnail_url": thumb_url,
                    "is_free": is_free,
                    "identity": _build_identity(ep_s_num, ep_number, variant, grouping),
                }
            )

        for li in se_c.select("ul.episodios li, li"):
            num_el = li.select_one(".numerando")
            title_anchor = li.select_one(".episodiotitle a[href]") or li.find("a", href=True)
            date_el = li.select_one(".date")
            if not num_el and not title_anchor:
                continue

            num_txt = text_of(num_el)
            ep_s_num = s_num
            ep_raw = "1"
            m_se = re.search(r"S?\s*(\d+)\s*[-–x]\s*E?\s*(\d+[A-Za-z]?)", num_txt, re.IGNORECASE)
            if m_se:
                ep_s_num = int(m_se.group(1))
                ep_raw = m_se.group(2)
            elif re.search(r"(\d+[A-Za-z]?)", num_txt):
                ep_raw = re.search(r"(\d+[A-Za-z]?)", num_txt).group(1)  # type: ignore[union-attr]

            title = text_of(title_anchor) if title_anchor else None
            detail_url = (
                urljoin(page_url, str(title_anchor.get("href")))
                if title_anchor and title_anchor.get("href")
                else None
            )
            release_text = text_of(date_el) if date_el else ""
            li_text = text_of(li)
            if not release_text:
                m_rel = re.search(r"[•·|]\s*([A-Za-z]{3,9}\.?\s+\d{1,2},\s+\d{4}|\d{4}-\d{2}-\d{2})", li_text)
                if m_rel:
                    release_text = m_rel.group(1).strip()

            runtime: str | None = None
            m_rt = re.search(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b", li_text)
            if m_rt:
                runtime = m_rt.group(1)

            thumb_url: str | None = None
            img = li.find("img")
            if img:
                raw_src = (
                    img.get("data-src")
                    or img.get("data-lazy-src")
                    or img.get("data-original")
                    or img.get("src")
                )
                if raw_src:
                    cand = urljoin(page_url, str(raw_src).strip())
                    if not _is_placeholder_image(cand):
                        thumb_url = cand

            ep_number, variant = _extract_variant_from_title_or_num(title, ep_raw)
            grouping = _classify_grouping(ep_s_num, title, header_txt)
            is_free = any(m.casefold() in li_text.casefold() for m in FREE_BADGE_MARKERS)

            seasons.setdefault(
                ep_s_num,
                {
                    "season_number": ep_s_num,
                    "title": header_txt or f"Season {ep_s_num}",
                    "episode_count": 0,
                },
            )
            episodes.append(
                {
                    "season_number": ep_s_num,
                    "episode_number": ep_number,
                    "episode_number_label": ep_raw,
                    "variant": variant,
                    "grouping": grouping,
                    "title": title,
                    "runtime": runtime,
                    "release_date_text": release_text or None,
                    "detail_url": detail_url,
                    "thumbnail_url": thumb_url,
                    "is_free": is_free,
                    "identity": _build_identity(ep_s_num, ep_number, variant, grouping),
                }
            )

    return seasons, episodes


def parse_episode_text_lines(
    soup: BeautifulSoup, page_url: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse both structured DooPlay episode lists and visible season/episode text lines.

    Preserves A/B episode variants (e.g. ``Episode 1 (A)`` and ``Episode 1 (B)``)
    and classifies Specials and OVAs.
    """
    seasons, episodes = _parse_structured_dooplay_episodes(soup, page_url)

    scope = get_main_content_scope(soup)
    strings = [re.sub(r"\s+", " ", s).strip() for s in scope.stripped_strings]
    current_season_header: str | None = None

    for index, value in enumerate(strings):
        season_match = re.search(r"(?:រដូវកាលទី|Season)\s*#?\s*(\d+)", value, re.IGNORECASE)
        if season_match:
            s_num = int(season_match.group(1))
            current_season_header = value
            seasons.setdefault(
                s_num,
                {
                    "season_number": s_num,
                    "title": value,
                    "episode_count": 0,
                },
            )
            continue

        if re.fullmatch(r"(?:Specials?|ភាគពិសេស|OVA|OAD)", value, re.IGNORECASE):
            current_season_header = value
            seasons.setdefault(
                0,
                {
                    "season_number": 0,
                    "title": value,
                    "episode_count": 0,
                },
            )
            continue

        ep_match = re.search(
            r"\b(?:S\s*(\d+)\s*[-–]\s*E\s*(\d+[A-Za-z]?)|(OVA|Special|SP)\s*[-–#]?\s*(\d+[A-Za-z]?))\s*[•·|]\s*(.+)$",
            value,
            re.IGNORECASE,
        )
        if not ep_match:
            continue

        if ep_match.group(1) is not None:
            season_number = int(ep_match.group(1))
            episode_number_raw = ep_match.group(2)
            special_prefix = None
        else:
            season_number = 0
            special_prefix = ep_match.group(3)
            episode_number_raw = ep_match.group(4)
        release_text = ep_match.group(5).strip()

        seasons.setdefault(
            season_number,
            {
                "season_number": season_number,
                "title": current_season_header if season_number == 0 and current_season_header else f"Season {season_number}",
                "episode_count": 0,
            },
        )

        title: str | None = None
        runtime: str | None = None
        is_free = False
        # Inspect preceding 1..3 strings for title, runtime, and free badge
        for back in range(1, min(4, index + 1)):
            prev = strings[index - back]
            if re.search(r"\bS\s*\d+\s*[-–]\s*E\s*\d+", prev, re.IGNORECASE):
                break
            if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", prev) and runtime is None:
                runtime = prev
            elif any(m.casefold() == prev.casefold() for m in FREE_BADGE_MARKERS):
                is_free = True
            elif title is None and (
                re.search(r"Episode|ភាគទី|OVA|Special|ភាគពិសេស", prev, re.IGNORECASE)
                or (not re.search(r"^(?:រដូវកាលទី|Season)\s*\d+$", prev, re.IGNORECASE) and len(prev) >= 3)
            ):
                if not re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", prev):
                    title = prev

        episode_number, variant_key = _extract_variant_from_title_or_num(title, episode_number_raw)
        grouping = _classify_grouping(season_number, title, special_prefix or current_season_header)

        detail_url: str | None = None
        title_key = (title or "").casefold()
        for anchor in scope.find_all("a", href=True):
            anchor_text = text_of(anchor).casefold()
            if title_key and (anchor_text == title_key or title_key in anchor_text):
                detail_url = urljoin(page_url, str(anchor.get("href", "")))
                break

        episode = {
            "season_number": season_number,
            "episode_number": episode_number,
            "episode_number_label": episode_number_raw,
            "variant": variant_key,
            "grouping": grouping,
            "title": title,
            "runtime": runtime,
            "release_date_text": release_text,
            "detail_url": detail_url,
            "is_free": is_free,
            "identity": _build_identity(season_number, episode_number, variant_key, grouping),
        }

        identity_tuple = (
            episode["season_number"],
            episode["episode_number"],
            (episode["variant"] or "").casefold(),
            episode["grouping"],
            (episode["title"] or "").casefold(),
        )
        if not any(
            (
                old["season_number"],
                old["episode_number"],
                (old.get("variant") or "").casefold(),
                old.get("grouping", "season"),
                (old.get("title") or "").casefold(),
            )
            == identity_tuple
            for old in episodes
        ):
            episodes.append(episode)

    for season in seasons.values():
        season["episode_count"] = sum(
            1 for ep in episodes if ep["season_number"] == season["season_number"]
        )

    sorted_seasons = sorted(
        (s for s in seasons.values() if s["episode_count"] > 0 or len(seasons) == 1),
        key=lambda x: x["season_number"],
    )
    return sorted_seasons, episodes


def parse_series_page(html: str, page_url: str) -> dict[str, Any]:
    """Parse a KhDiamond TV Series / Anime detail page into schema 1.0 payload."""
    soup = BeautifulSoup(html, "html.parser")
    soup.base_url = page_url  # type: ignore[attr-defined]

    jsonld_objects = parse_json_ld(soup)
    jsonld = select_jsonld(jsonld_objects, ("TVSeries", "CreativeWork", "VideoObject", "Movie"))
    scope = get_main_content_scope(soup)
    body_text = text_of(scope) or text_of(soup.body)
    page_title = text_of(soup.title)

    genres, countries = extract_genres_and_countries(soup)
    titles = extract_title_variants(soup, jsonld, page_title)
    images = extract_images(soup, page_url)
    synopsis = extract_synopsis(soup, jsonld)
    seasons, episodes = parse_episode_text_lines(soup, page_url)

    poster_url = images["poster_url"]
    release_date = jsonld.get("datePublished") or jsonld.get("dateCreated")
    if not release_date:
        release_date = extract_release_date(body_text)

    runtime_minutes = extract_runtime(body_text)
    rating = extract_rating_fields(soup, body_text)
    directors = extract_people(soup, DIRECTOR_HEADINGS)
    cast = extract_people(soup, CAST_HEADINGS)

    original_title = titles.get("original")
    if not original_title:
        alt = jsonld.get("alternateName")
        if isinstance(alt, str) and alt != titles.get("khmer") and alt != titles.get("english"):
            original_title = alt

    poster_alt = None
    for image in images["all_page_images"]:
        if image["url"] == poster_url:
            poster_alt = image["alt"]
            break

    year_match = re.search(r"\b((?:19|20)\d{2})\b", str(release_date or ""))
    extracted_year = year_match.group(1) if year_match else None
    access_info = extract_access_indicators(soup, body_text)

    specials = [ep for ep in episodes if ep.get("grouping") == "special"]
    ovas = [ep for ep in episodes if ep.get("grouping") == "ova"]

    return {
        "schema_version": "1.0",
        "source": {
            "site": SITE_HOST,
            "page_url": page_url,
            "content_type": "TV_SERIES",
            "page_title": page_title or None,
            "fetched_at_utc": utc_now(),
        },
        "content": {
            "type": "TV_SERIES",
            "titles": titles,
            "tagline": extract_tagline(soup),
            "release_date": release_date,
            "year": extracted_year,
            "runtime_minutes": runtime_minutes,
            "age_rating": rating.get("age_rating"),
            "genres": genres,
            "countries_or_categories": countries,
            "synopsis": synopsis,
            "rating": rating,
            "original_language_title": original_title,
            "director": directors,
            "cast": cast,
            "access_indicators": access_info,
            "artwork": {
                "poster_url": poster_url,
                "poster_alt": poster_alt,
                "backdrop_url": images["backdrop_url"],
                "gallery": images["all_page_images"],
            },
        },
        "series": {
            "seasons": seasons,
            "episodes": episodes,
            "specials": specials,
            "ovas": ovas,
            "season_count": len(seasons),
            "episode_count": len(episodes),
        },
        "extraction": {
            "json_ld_blocks_found": len(jsonld_objects),
            "images_found": len(images["all_page_images"]),
            "fields_not_found_are_null": True,
        },
    }
