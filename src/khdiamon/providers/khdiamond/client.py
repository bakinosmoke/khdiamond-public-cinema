"""KhDiamond metadata provider client — fetch, parse, debug-snapshot, and self-test."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup

from khdiamon.providers.khdiamond.episode_parser import parse_episode_page
from khdiamon.providers.khdiamond.movie_parser import parse_movie_page
from khdiamon.providers.khdiamond.selectors import (
    SITE_HOST,
    USER_AGENT,
    redact_html_for_debug,
    safe_public_http_url,
    text_of,
)
from khdiamon.providers.khdiamond.series_parser import parse_series_page

TIMEOUT_SECONDS = 25
MAX_PAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024


class FetchError(RuntimeError):
    """A controlled fetch or parsing error."""


def clean_filename(value: str, limit: int = 110) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value or "khdiamond_item")[:limit]


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise FetchError("URL is empty.")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise FetchError("Only HTTP/HTTPS URLs are supported.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host != SITE_HOST and not host.endswith("." + SITE_HOST):
        raise FetchError(f"Only {SITE_HOST} pages are accepted.")
    if parsed.username or parsed.password:
        raise FetchError("URLs containing embedded credentials are not accepted.")
    return url


def detect_content_type(url: str, soup: BeautifulSoup) -> str:
    path = urlparse(url).path.lower()
    if "/episodes/" in path or "/episode/" in path:
        return "EPISODE"
    if "/tvshows/" in path or "/series/" in path:
        return "TV_SERIES"
    if "/movies/" in path or "/movie/" in path:
        return "MOVIE"
    body_text = text_of(soup.body).casefold()
    if "រដូវកាលទី" in body_text or re.search(r"\bS\d+\s*-\s*E\d+", body_text):
        return "TV_SERIES"
    if soup.find("h1"):
        return "MOVIE"
    return "UNKNOWN"


def parse_page(html: str, page_url: str) -> dict[str, Any]:
    """Parse a KhDiamond Movie, TV Series, or Episode HTML document into schema 1.0 payload."""
    soup = BeautifulSoup(html, "html.parser")
    content_type = detect_content_type(page_url, soup)
    if content_type == "TV_SERIES":
        return parse_series_page(html, page_url)
    if content_type == "EPISODE":
        return parse_episode_page(html, page_url)
    data = parse_movie_page(html, page_url)
    if content_type == "UNKNOWN":
        data["source"]["content_type"] = "UNKNOWN"
        data["content"]["type"] = "UNKNOWN"
    return data


def fetch_html(
    url: str,
    timeout: int = TIMEOUT_SECONDS,
    session: Any = None,
) -> tuple[str, str]:
    url = normalize_url(url)
    own_session = session is None
    http = session if session is not None else requests.Session()
    if own_session and hasattr(http, "headers"):
        http.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "km-KH,km;q=0.9,en-US;q=0.8,en;q=0.7",
                "Cache-Control": "no-cache",
            }
        )

    last_error: Exception | None = None
    for attempt in range(3):
        response = None
        try:
            response = http.get(url, timeout=timeout, allow_redirects=True, stream=True)
            final_url = normalize_url(getattr(response, "url", None) or url)
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            elif getattr(response, "status_code", 200) >= 400:
                raise FetchError(f"HTTP {getattr(response, 'status_code', '?')} for {url}")

            headers = getattr(response, "headers", {}) or {}
            content_type = str(headers.get("Content-Type", "")).lower()
            if "html" not in content_type and content_type:
                raise FetchError(f"URL did not return HTML (Content-Type: {content_type}).")

            if hasattr(response, "iter_content"):
                chunks = []
                total = 0
                for chunk in response.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_PAGE_BYTES:
                        raise FetchError(
                            f"Page exceeded the {MAX_PAGE_BYTES // (1024 * 1024)} MB safety limit."
                        )
                    chunks.append(chunk)
                raw = b"".join(chunks)
                if not raw:
                    raise FetchError("The website returned an empty page.")
                encoding = (
                    getattr(response, "encoding", None)
                    or getattr(response, "apparent_encoding", None)
                    or "utf-8"
                )
                html = raw.decode(encoding, errors="replace")
            else:
                html = getattr(response, "text", "") or ""
                if not html:
                    raise FetchError("The website returned an empty page.")
            return html, final_url
        except FetchError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
        finally:
            if response is not None and hasattr(response, "close"):
                try:
                    response.close()
                except Exception:
                    pass

    raise FetchError(f"Could not fetch the page after 3 attempts: {last_error}")


def extension_from_url(url: str, fallback: str = ".jpg") -> str:
    suffix = Path(unquote(urlparse(url).path)).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return suffix
    return fallback


def download_image(url: str, destination: Path, timeout: int = TIMEOUT_SECONDS) -> bool:
    if not safe_public_http_url(url, SITE_HOST):
        return False

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    try:
        with requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "image/*"},
            timeout=timeout,
            stream=True,
        ) as response:
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").lower()
            if not content_type.startswith("image/"):
                raise FetchError(f"Not an image response ({content_type or 'unknown type'}).")
            total = 0
            with temporary.open("wb") as output:
                for chunk in response.iter_content(65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_IMAGE_BYTES:
                        raise FetchError("Image exceeded the 20 MB safety limit.")
                    output.write(chunk)
        if total == 0:
            raise FetchError("Empty image response.")
        temporary.replace(destination)
        return True
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except Exception:
            pass
        return False


def save_result(
    data: dict[str, Any],
    output_dir: Path,
    download_artwork: bool = True,
    raw_html_for_debug: str | None = None,
) -> Path:
    content = data["content"]
    title = (
        content.get("titles", {}).get("english")
        or content.get("titles", {}).get("khmer")
        or data["source"].get("page_title")
        or "khdiamond_item"
    )
    page_path = urlparse(data["source"]["page_url"]).path.rstrip("/")
    slug = page_path.split("/")[-1] if page_path else "item"
    folder = output_dir / f"{clean_filename(title)}_{clean_filename(slug, 45)}"
    folder.mkdir(parents=True, exist_ok=True)

    if raw_html_for_debug is not None:
        html_snapshot = folder / "page_sanitized.html"
        html_snapshot.write_text(redact_html_for_debug(raw_html_for_debug), encoding="utf-8")

    artwork = content.get("artwork") or {}
    if download_artwork:
        poster_url = artwork.get("poster_url")
        if poster_url:
            poster_file = folder / ("poster" + extension_from_url(poster_url))
            if download_image(poster_url, poster_file):
                artwork["poster_local"] = str(poster_file.resolve())

        backdrop_url = artwork.get("backdrop_url")
        if backdrop_url:
            backdrop_file = folder / ("backdrop" + extension_from_url(backdrop_url))
            if download_image(backdrop_url, backdrop_file):
                artwork["backdrop_local"] = str(backdrop_file.resolve())

        gallery_dir = folder / "gallery"
        downloaded = set()
        for index, item in enumerate(artwork.get("gallery") or [], 1):
            image_url = item.get("url")
            if not image_url or image_url in downloaded:
                continue
            if image_url in {poster_url, backdrop_url}:
                continue
            if index > 30:
                break
            filename = f"image_{index:03d}{extension_from_url(image_url)}"
            if download_image(image_url, gallery_dir / filename):
                item["local_path"] = str((gallery_dir / filename).resolve())
                downloaded.add(image_url)

    json_path = folder / "metadata.json"
    temporary = json_path.with_suffix(".json.part")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(json_path)
    return json_path


class KhDiamondMetadataClient:
    """High-level KhDiamond metadata provider client supporting live fetch and offline HTML."""

    def __init__(self, *, timeout: int = TIMEOUT_SECONDS, session: Any = None):
        self.timeout = timeout
        self.session = session

    def fetch_and_parse(
        self,
        url: str,
        *,
        save_html_to: Path | None = None,
        debug: bool = False,
    ) -> dict[str, Any]:
        html, final_url = fetch_html(url, timeout=self.timeout, session=self.session)
        if save_html_to is not None:
            save_html_to.parent.mkdir(parents=True, exist_ok=True)
            save_html_to.write_text(redact_html_for_debug(html), encoding="utf-8")
        payload = parse_page(html, final_url)
        if debug:
            payload["debug"] = {
                "html_bytes": len(html.encode("utf-8")),
                "final_url": final_url,
                "synopsis_found": bool(
                    (payload.get("content", {}).get("synopsis") or {}).get("khmer_or_page")
                ),
            }
        return payload

    def parse_from_html_file(
        self,
        html_path: Path,
        *,
        page_url: str = "https://khdiamond.net/movies/local-fixture/",
        debug: bool = False,
    ) -> dict[str, Any]:
        html = Path(html_path).read_text(encoding="utf-8")
        payload = parse_page(html, page_url)
        if debug:
            payload["debug"] = {
                "html_bytes": len(html.encode("utf-8")),
                "source_file": str(Path(html_path).resolve()),
                "synopsis_found": bool(
                    (payload.get("content", {}).get("synopsis") or {}).get("khmer_or_page")
                ),
            }
        return payload


def run_self_test() -> int:
    """Offline parser verification covering movie synopsis, DooPlay mega-menu noise, and series A/B variants."""
    movie_html = """
    <html><head><title>សមរភូមិជើងឯកបាល់ទះ – KhDiaMonD</title>
    <meta property="og:image" content="https://khdiamond.net/wp-content/uploads/poster.jpg">
    </head><body>
    <header><nav class="menu">
      <a href="/genre/horror/">Horror</a>
      <a href="/genre/crime/">Crime</a>
    </nav></header>
    <main id="single">
    <h1>សមរភូមិជើងឯកបាល់ទះ</h1>
    <p>Let's play a game that can't be repeated. Feb. 16, 2024 NA 84 Min. PG-13</p>
    <p>9.5 10 votes</p>
    <a href="/genre/animation/">Animation - គំនូរជីវចល</a>
    <a href="/country/japan/">ជប៉ុន</a>
    <h2>សង្ខេប</h2><p>សង្ខេបជាភាសាខ្មែរ។</p>
    <p>[HAIKYU!! The Dumpster Battle]</p>
    <p>ចំណងជើងដើម 劇場版ハイキュー!! ゴミ捨て場の決戦</p>
    <p>រង្វាយតម្លៃលើ IMDb 7.8 1,200 នាក់</p>
    <p>រង្វាយតម្លៃលើ TMDb 7.314 420 នាក់</p>
    <h2>អ្នកដឹកនាំ</h2><a href="/person/director">Susumu Mitsunaka</a>
    <h2>តួសម្តែង</h2><a href="/person/cast">Ayumu Murase</a>
    </main></body></html>
    """
    series_html = """
    <html><head><title>Series – KhDiaMonD</title>
    <meta property="og:image" content="https://khdiamond.net/wp-content/uploads/series.jpg">
    </head><body><main id="single">
    <h1>ក្រុមអ្នកលេង ភីកគី ព’ឡាញដឺ</h1>
    <p>Sep. 12, 2013</p><p>9.2 90 votes</p>
    <div id="info" class="sbox">
      <h2>សង្ខេប</h2>
      <div class="wp-content">
        <p>រឿងភាគអំពីគ្រួសារ Shelby នៅទីក្រុង Birmingham។</p>
        <p>វគ្គពិសេស និងការតស៊ូដើម្បីអំណាច។</p>
        <p>[Peaky Blinders]</p>
      </div>
    </div>
    <p>រដូវកាលទី 1</p>
    <p>0:25:43</p><p>ភាគទី 1 : Episode 1 (A)</p><p>S1 - E1 • Sep. 12, 2013</p>
    <p>0:31:27</p><p>ភាគទី 1 : Episode 1 (B)</p><p>S1 - E1 • Sep. 12, 2013</p>
    <p>រដូវកាលទី 2</p>
    <p>0:29:18</p><p>ភាគទី 2 : Episode 2</p><p>S2 - E2 • Oct. 09, 2014</p>
    </main></body></html>
    """
    movie = parse_page(movie_html, "https://khdiamond.net/movies/example/")
    assert movie["content"]["type"] == "MOVIE"
    assert movie["content"]["titles"]["khmer"] == "សមរភូមិជើងឯកបាល់ទះ"
    assert movie["content"]["titles"]["english"] == "HAIKYU!! The Dumpster Battle"
    assert movie["content"]["titles"]["original"] == "劇場版ハイキュー!! ゴミ捨て場の決戦"
    assert movie["content"]["synopsis"]["khmer_or_page"] == "សង្ខេបជាភាសាខ្មែរ។"
    assert movie["content"]["runtime_minutes"] == 84
    assert movie["content"]["year"] == "2024"
    assert movie["content"]["rating"]["site_rating"] == 9.5
    assert movie["content"]["rating"]["imdb_rating"] == 7.8
    assert movie["content"]["rating"]["imdb_vote_count"] == 1200
    assert movie["content"]["rating"]["tmdb_rating"] == 7.314
    assert movie["content"]["rating"]["tmdb_vote_count"] == 420
    assert movie["content"]["genres"] == ["Animation - គំនូរជីវចល"]
    assert movie["content"]["artwork"]["poster_url"].endswith("poster.jpg")
    assert [d["name"] for d in movie["content"]["director"]] == ["Susumu Mitsunaka"]
    assert [c["name"] for c in movie["content"]["cast"]] == ["Ayumu Murase"]

    series = parse_page(series_html, "https://khdiamond.net/tvshows/example/")
    assert series["content"]["type"] == "TV_SERIES"
    assert series["content"]["titles"]["english"] == "Peaky Blinders"
    assert "គ្រួសារ Shelby" in (series["content"]["synopsis"]["khmer_or_page"] or "")
    assert "\n\n" in (series["content"]["synopsis"]["khmer_or_page"] or "")
    assert series["series"]["season_count"] == 2
    assert series["series"]["episode_count"] == 3
    assert series["series"]["episodes"][0]["variant"] == "A"
    assert series["series"]["episodes"][1]["variant"] == "B"

    print("[PASS] Movie parsing fixture (including Khmer synopsis & separate ratings)")
    print("[PASS] Header mega-menu genre noise excluded")
    print("[PASS] Series/season/episode multi-paragraph synopsis & A/B variants")
    print("[PASS] Poster URL extraction")
    print("All offline self-tests passed. Live website fetch was not tested.")
    return 0
