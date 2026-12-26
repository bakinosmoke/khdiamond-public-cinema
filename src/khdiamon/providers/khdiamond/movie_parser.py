"""KhDiamond Movie detail page parser (DooPlay theme)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from khdiamon.providers.khdiamond.selectors import (
    CAST_HEADINGS,
    DIRECTOR_HEADINGS,
    FREE_BADGE_MARKERS,
    NON_TITLE_BRACKET_RE,
    PLACEHOLDER_IMAGE_TOKENS,
    SITE_HOST,
    SYNOPSIS_HEADINGS,
    WALLET_GATE_MARKERS,
    extract_synopsis_from_dom,
    get_main_content_scope,
    text_of,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def first_meta(soup: BeautifulSoup, *selectors: str) -> str | None:
    for selector in selectors:
        tag = soup.select_one(selector)
        if tag:
            value = tag.get("content") or tag.get("href")
            if value and str(value).strip():
                return str(value).strip()
    return None


def parse_json_ld(soup: BeautifulSoup) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def add_obj(obj: Any) -> None:
        if isinstance(obj, dict):
            found.append(obj)
            graph = obj.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    add_obj(item)
            main = obj.get("mainEntity")
            if isinstance(main, dict):
                add_obj(main)
        elif isinstance(obj, list):
            for item in obj:
                add_obj(item)

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.IGNORECASE)}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            add_obj(json.loads(raw.strip()))
        except (json.JSONDecodeError, TypeError):
            continue
    return found


def select_jsonld(objects: list[dict[str, Any]], kinds: Iterable[str]) -> dict[str, Any]:
    wanted = {kind.lower() for kind in kinds}
    for obj in objects:
        kind = obj.get("@type")
        kinds_here = kind if isinstance(kind, list) else [kind]
        if any(str(item).lower() in wanted for item in kinds_here if item):
            return obj
    return objects[0] if objects else {}


def extract_people(soup: BeautifulSoup, heading_labels: Iterable[str]) -> list[dict[str, Any]]:
    """Extract linked names from the section immediately following a heading, keeping Director & Cast separate."""
    labels = [x.casefold() for x in heading_labels]
    scope = get_main_content_scope(soup)
    heading: Tag | None = None

    for item in scope.find_all(re.compile(r"^h[1-6]$")):
        if any(label in text_of(item).casefold() for label in labels):
            heading = item
            break

    links: list[Tag] = []
    if heading is not None:
        # Walk siblings after this heading and stop at the next heading
        for sibling in heading.next_siblings:
            if isinstance(sibling, Tag) and re.match(r"^h[1-6]$", sibling.name or ""):
                break
            if isinstance(sibling, Tag):
                if sibling.find(re.compile(r"^h[1-6]$")):
                    # A sibling container that itself holds headings: inspect only before next heading
                    for child in sibling.children:
                        if isinstance(child, Tag) and re.match(r"^h[1-6]$", child.name or ""):
                            break
                        if isinstance(child, Tag):
                            links.extend(child.find_all("a", href=True))
                            if child.name == "a" and child.get("href"):
                                links.append(child)
                    break
                links.extend(sibling.find_all("a", href=True))
                if sibling.name == "a" and sibling.get("href"):
                    links.append(sibling)

        # If the heading is wrapped inside a narrow header div, check its parent container
        # up to the next heading in document order.
        if not links:
            for node in heading.find_all_next(["a", "h1", "h2", "h3", "h4", "h5", "h6"]):
                if re.match(r"^h[1-6]$", node.name or "") and node is not heading:
                    break
                if node.name == "a" and node.get("href"):
                    href_val = str(node.get("href") or "").lower()
                    if any(tok in href_val for tok in ("/person/", "/director/", "/cast/", "/actor/", "/creator/")):
                        links.append(node)
    else:
        # Fallback to schema/itemprop-scoped containers so director and cast never mix
        is_director = any(lbl in ("director", "directors", "អ្នកដឹកនាំ", "អ្នកដឹងនាំ") for lbl in labels)
        if is_director:
            for selector in ('[itemprop="director"] a', ".director a", ".directors a"):
                links.extend(scope.select(selector))
        else:
            for selector in ('[itemprop="actor"] a', ".cast a", ".actors a", ".dt_actors a"):
                links.extend(scope.select(selector))

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    base_url = getattr(soup, "base_url", "") or ""
    for anchor in links:
        name = text_of(anchor)
        href = urljoin(base_url, anchor.get("href", ""))
        if not name or name.casefold() in labels or name in seen:
            continue
        if len(name) > 90 or len(name) < 2:
            continue
        parent_text = text_of(anchor.parent)
        role = parent_text.replace(name, "", 1).strip(" -:|•") if parent_text else ""
        if role.casefold() in labels:
            role = ""
        result.append({"name": name, "role": role or None, "url": href or None})
        seen.add(name)
        if len(result) >= 40:
            break
    return result


def extract_genres_and_countries(soup: BeautifulSoup) -> tuple[list[str], list[str]]:
    """Extract genres and countries from the main detail content scope (ignoring header mega-menus)."""
    genres: list[str] = []
    countries: list[str] = []
    scope = get_main_content_scope(soup)

    # First check explicit DooPlay genre/country containers if present
    for anchor in scope.select(".sgeneros a, .genres a, .dt_genres a"):
        val = text_of(anchor)
        if val and val not in genres:
            genres.append(val)

    for anchor in scope.select(".country a, .dt_country a"):
        val = text_of(anchor)
        if val and val not in countries:
            countries.append(val)

    # Then check taxonomy links within the main content scope
    for anchor in scope.find_all("a", href=True):
        label = text_of(anchor)
        href = str(anchor.get("href") or "").lower()
        if not label:
            continue
        if any(token in href for token in ("/genre/", "genre=")):
            if label not in genres:
                genres.append(label)
        if any(token in href for token in ("/country/", "country=")):
            if label not in countries:
                countries.append(label)

    return genres, countries


def extract_title_variants(
    soup: BeautifulSoup, jsonld: dict[str, Any], page_title: str
) -> dict[str, str | None]:
    scope = get_main_content_scope(soup)
    h1 = scope.find("h1") or soup.find("h1")
    khmer = text_of(h1) or None

    english: str | None = None
    original: str | None = None

    alternate_names = jsonld.get("alternateName")
    if isinstance(alternate_names, str):
        alternate_names = [alternate_names]
    if isinstance(alternate_names, list):
        for item in alternate_names:
            if isinstance(item, str) and item.strip():
                if re.search(r"[\u1780-\u17FF]", item):
                    if not khmer:
                        khmer = item.strip()
                elif not english:
                    english = item.strip()

    scoped_text = text_of(scope)
    # KhDiamond displays the international/English title in [brackets].
    # Collect all valid non-Khmer bracketed titles and prefer the most specific one.
    bracket_matches = re.findall(r"\[([^\[\]]{2,140})\]", scoped_text)
    valid_bracket_titles: list[str] = []
    for candidate in bracket_matches:
        candidate = candidate.strip()
        if not candidate or NON_TITLE_BRACKET_RE.match(candidate):
            continue
        if not re.search(r"[\u1780-\u17FF]", candidate):
            valid_bracket_titles.append(candidate)

    if valid_bracket_titles and not english:
        # Prefer the longest/most descriptive bracketed English title on the page
        english = max(valid_bracket_titles, key=len)

    # Also check DooPlay .custom_fields for Original title
    for cf in scope.select(".custom_fields"):
        label_el = cf.select_one("b.variante, span, strong")
        val_el = cf.select_one("span.valor")
        if label_el and val_el:
            lbl = text_of(label_el).casefold()
            if "ចំណងជើងដើម" in lbl or "original title" in lbl:
                original = text_of(val_el) or None
                break

    if not original:
        original_match = re.search(
            r"(?:ចំណងជើងដើម|Original\s+title)\s*[:：]?\s*([^\[\]\n]{2,150})",
            scoped_text,
            re.IGNORECASE,
        )
        if original_match:
            value = original_match.group(1).strip()
            value = re.split(
                r"\s+(?:រង្វាយតម្លៃ|IMDb|TMDb|អ្នកដឹកនាំ|អ្នកដឹងនាំ|តួសម្តែង|មតិអ្នកទស្សនា)\b",
                value,
                flags=re.IGNORECASE,
            )[0].strip()
            original = value or None

    if not english and jsonld.get("name"):
        candidate = str(jsonld["name"]).strip()
        if candidate and candidate != khmer and not re.search(r"[\u1780-\u17FF]", candidate):
            english = candidate

    return {
        "khmer": khmer,
        "english": english,
        "original": original,
        "page_title": page_title or None,
    }


def extract_rating_fields(soup: BeautifulSoup, body_text: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "site_rating": None,
        "site_vote_count": None,
        "imdb_rating": None,
        "imdb_vote_count": None,
        "tmdb_rating": None,
        "tmdb_vote_count": None,
        "age_rating": None,
    }

    # DooPlay DOM rating elements (.dt_rating_vgs / .rating-count)
    vgs = soup.select_one(".dt_rating_vgs, .rating-value")
    if vgs:
        try:
            result["site_rating"] = float(text_of(vgs))
        except (TypeError, ValueError):
            pass
    cnt = soup.select_one(".rating-count, .dt_rating_cnt")
    if cnt:
        m_cnt = re.search(r"([\d,]+)", text_of(cnt))
        if m_cnt:
            result["site_vote_count"] = int(m_cnt.group(1).replace(",", ""))

    # Text pattern e.g. "9.5 10 votes"
    if result["site_rating"] is None:
        match = re.search(r"(?<![\d.])(\d(?:\.\d+)?)\s+([\d,]+)\s+votes?\b", body_text, re.IGNORECASE)
        if match:
            result["site_rating"] = float(match.group(1))
            result["site_vote_count"] = int(match.group(2).replace(",", ""))

    # IMDb and TMDb ratings (with or without vote counts, in Khmer or English word order)
    for label, prefix in (("IMDb", "imdb"), ("TMDb", "tmdb")):
        # Pattern 1: with vote count ("រង្វាយតម្លៃលើ TMDb 7.314 420 នាក់" or "TMDb Rating 7.314 420 votes")
        match_with_votes = re.search(
            rf"(?:រង្វាយតម្លៃលើ\s*{label}|{label}\s*(?:rating|រង្វាយតម្លៃ)?)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\s+([\d,]+)\s*(?:នាក់|votes?)",
            body_text,
            re.IGNORECASE,
        )
        if match_with_votes:
            result[f"{prefix}_rating"] = float(match_with_votes.group(1))
            result[f"{prefix}_vote_count"] = int(match_with_votes.group(2).replace(",", ""))
            continue

        # Pattern 2: without vote count ("រង្វាយតម្លៃលើ IMDb 7.8" or "IMDb: 7.8")
        match_score_only = re.search(
            rf"(?:រង្វាយតម្លៃលើ\s*{label}|{label}\s*(?:rating|រង្វាយតម្លៃ))\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\b",
            body_text,
            re.IGNORECASE,
        )
        if match_score_only:
            score = float(match_score_only.group(1))
            if 0.0 < score <= 10.0:
                result[f"{prefix}_rating"] = score

    # Certification token
    rated_el = soup.select_one(".sheader .extra .C, .extra .rated, span.rated")
    if rated_el:
        rated_txt = text_of(rated_el)
        if rated_txt:
            result["age_rating"] = rated_txt
    if not result["age_rating"]:
        match = re.search(r"\b(G|PG-13|PG|R|NC-17|TV-[A-Z0-9-]+)\b", body_text)
        if match:
            result["age_rating"] = match.group(1)

    return result


def extract_runtime(body_text: str) -> int | None:
    match = re.search(r"\b(\d{1,3})\s*(?:Min\.?|Minutes?|នាទី)\b", body_text, re.IGNORECASE)
    return int(match.group(1)) if match else None


def extract_release_date(body_text: str) -> str | None:
    patterns = [
        r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+\d{1,2},\s+\d{4}\b",
        r"\b\d{4}-\d{2}-\d{2}\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, body_text, re.IGNORECASE)
        if match:
            return match.group(0)
    return None


def extract_tagline(soup: BeautifulSoup) -> str | None:
    scope = get_main_content_scope(soup)
    tag_el = scope.select_one(".sheader .extra .tagline, .wp-content p.tagline, .tagline")
    if tag_el:
        val = text_of(tag_el)
        if val:
            return val
    return None


def extract_synopsis(soup: BeautifulSoup, jsonld: dict[str, Any]) -> dict[str, str | None]:
    scope = get_main_content_scope(soup)
    khmer = extract_synopsis_from_dom(scope, SYNOPSIS_HEADINGS)
    if not khmer:
        khmer = extract_synopsis_from_dom(soup, SYNOPSIS_HEADINGS)
    if not khmer:
        meta_desc = first_meta(soup, 'meta[property="og:description"]', 'meta[name="description"]')
        if meta_desc and len(meta_desc.strip()) >= 8:
            khmer = meta_desc.strip()
    description = jsonld.get("description")
    structured = (
        description.strip()
        if isinstance(description, str) and description.strip()
        else None
    )
    return {
        "khmer": khmer or None,
        "english": structured,
        "khmer_or_page": khmer or None,
        "structured_description": structured,
    }


def _is_placeholder_image(url: str, alt: str = "") -> bool:
    lower_url = (url or "").lower()
    lower_alt = (alt or "").lower()
    if any(tok in lower_url for tok in PLACEHOLDER_IMAGE_TOKENS):
        return True
    if re.search(r"\b(?:logo|avatar|gravatar|icon)\b", lower_alt):
        return True
    return False


def extract_images(soup: BeautifulSoup, page_url: str) -> dict[str, Any]:
    def absolute(value: str | None) -> str | None:
        if not value:
            return None
        raw = value.strip()
        if not raw or raw.startswith("data:"):
            return None
        # Handle srcset entry if someone passed "https://... 1x"
        raw = raw.split(",")[0].strip().split(" ")[0].strip()
        resolved = urljoin(page_url, raw)
        if urlparse(resolved).scheme not in {"http", "https"}:
            return None
        return resolved

    scope = get_main_content_scope(soup)

    # Check explicit DooPlay poster container first, then OpenGraph
    poster: str | None = None
    poster_img = scope.select_one(".sheader .poster img, .poster img")
    if poster_img:
        candidate = absolute(
            poster_img.get("data-src")
            or poster_img.get("data-lazy-src")
            or poster_img.get("data-original")
            or poster_img.get("src")
        )
        if candidate and not _is_placeholder_image(candidate, text_of(poster_img)):
            poster = candidate

    if not poster:
        og_img = absolute(first_meta(soup, 'meta[property="og:image"]', 'meta[name="twitter:image"]'))
        if og_img and not _is_placeholder_image(og_img):
            poster = og_img

    backdrop: str | None = None
    gallery_anchor = scope.select_one("#dt_galery a[href], .g-item a[href], .galeria a[href]")
    if gallery_anchor:
        cand_bg = absolute(gallery_anchor.get("href"))
        if cand_bg and not _is_placeholder_image(cand_bg):
            backdrop = cand_bg
    if not backdrop:
        og_sec = absolute(first_meta(soup, 'meta[property="og:image:secure_url"]'))
        if og_sec and not _is_placeholder_image(og_sec) and og_sec != poster:
            backdrop = og_sec

    images: list[dict[str, Any]] = []
    seen: set[str] = set()
    for image in scope.find_all("img"):
        src = (
            image.get("data-src")
            or image.get("data-lazy-src")
            or image.get("data-original")
            or image.get("src")
        )
        resolved = absolute(src)
        if not resolved or resolved in seen:
            continue
        alt = (image.get("alt") or "").strip() or text_of(image)
        if _is_placeholder_image(resolved, alt):
            continue
        width = image.get("width")
        height = image.get("height")
        item = {
            "url": resolved,
            "alt": alt or None,
            "width": int(width) if str(width).isdigit() else None,
            "height": int(height) if str(height).isdigit() else None,
        }
        images.append(item)
        seen.add(resolved)

    if not poster and images:
        poster = images[0]["url"]

    if not backdrop:
        for item in images:
            if item["url"] != poster:
                backdrop = item["url"]
                break

    return {
        "poster_url": poster,
        "backdrop_url": backdrop,
        "all_page_images": images[:80],
    }


def extract_access_indicators(soup: BeautifulSoup, body_text: str) -> dict[str, Any]:
    lowered = body_text.casefold()
    is_free = any(m.casefold() in lowered for m in FREE_BADGE_MARKERS)
    is_wallet_gated = any(m.casefold() in lowered for m in WALLET_GATE_MARKERS)
    player_opts = soup.select(".dooplay_player_option, #playeroptionsul li[data-post]")
    return {
        "is_free_badge": is_free,
        "is_wallet_gated": is_wallet_gated,
        "has_player_options": len(player_opts) > 0,
        "player_option_count": len(player_opts),
    }


def parse_movie_page(html: str, page_url: str) -> dict[str, Any]:
    """Parse a KhDiamond Movie detail page into schema 1.0 payload."""
    soup = BeautifulSoup(html, "html.parser")
    soup.base_url = page_url  # type: ignore[attr-defined]

    jsonld_objects = parse_json_ld(soup)
    jsonld = select_jsonld(jsonld_objects, ("Movie", "CreativeWork", "VideoObject"))
    scope = get_main_content_scope(soup)
    body_text = text_of(scope) or text_of(soup.body)
    page_title = text_of(soup.title)

    genres, countries = extract_genres_and_countries(soup)
    titles = extract_title_variants(soup, jsonld, page_title)
    images = extract_images(soup, page_url)
    synopsis = extract_synopsis(soup, jsonld)

    poster_url = images["poster_url"]
    release_date = jsonld.get("datePublished") or jsonld.get("dateCreated")
    if not release_date:
        release_date = extract_release_date(body_text)

    runtime_minutes: int | None = None
    duration = jsonld.get("duration")
    if isinstance(duration, str):
        iso = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?", duration)
        if iso:
            runtime_minutes = int(iso.group(1) or 0) * 60 + int(iso.group(2) or 0)
    if runtime_minutes is None:
        runtime_minutes = extract_runtime(body_text)

    rating = extract_rating_fields(soup, body_text)
    if jsonld.get("aggregateRating"):
        aggregate = jsonld["aggregateRating"]
        if isinstance(aggregate, dict):
            try:
                rating["structured_rating"] = float(aggregate.get("ratingValue"))
            except (TypeError, ValueError):
                rating["structured_rating"] = None
            try:
                rating["structured_vote_count"] = int(
                    aggregate.get("ratingCount") or aggregate.get("reviewCount")
                )
            except (TypeError, ValueError):
                rating["structured_vote_count"] = None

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

    access_info = extract_access_indicators(soup, body_text)

    year_match = re.search(r"\b((?:19|20)\d{2})\b", str(release_date or ""))
    extracted_year = year_match.group(1) if year_match else None

    return {
        "schema_version": "1.0",
        "source": {
            "site": SITE_HOST,
            "page_url": page_url,
            "content_type": "MOVIE",
            "page_title": page_title or None,
            "fetched_at_utc": utc_now(),
        },
        "content": {
            "type": "MOVIE",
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
        "series": None,
        "extraction": {
            "json_ld_blocks_found": len(jsonld_objects),
            "images_found": len(images["all_page_images"]),
            "fields_not_found_are_null": True,
        },
    }
