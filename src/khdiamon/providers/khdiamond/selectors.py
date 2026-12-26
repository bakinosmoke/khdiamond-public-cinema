"""DOM selectors, labels, stop markers, and cleaning helpers for KhDiamond (DooPlay)."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

SITE_HOST = "khdiamond.net"
BASE_URL = "https://khdiamond.net"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

SYNOPSIS_HEADINGS: tuple[str, ...] = (
    "សង្ខេប",
    "រឿងសង្ខេប",
    "សាច់រឿង",
    "synopsis",
    "overview",
    "plot",
    "description",
    "storyline",
)

DIRECTOR_HEADINGS: tuple[str, ...] = (
    "អ្នកដឹងនាំ",
    "អ្នកដឹកនាំ",
    "director",
    "directors",
)

CAST_HEADINGS: tuple[str, ...] = (
    "តួសម្តែង",
    "cast",
    "actors",
)

# Stop markers that indicate we have left the synopsis and entered trailing metadata/credits.
# NOTE: Never include bare "[" here; bracketed English titles like [HAIKYU!!] are handled
# separately so they never abort synopsis extraction.
SYNOPSIS_STOP_MARKERS: tuple[str, ...] = (
    "ចំណងជើងដើម",
    "original title",
    "រង្វាយតម្លៃលើ imdb",
    "រង្វាយតម្លៃលើ tmdb",
    "imdb rating",
    "tmdb rating",
    "អ្នកដឹងនាំ",
    "អ្នកដឹកនាំ",
    "តួសម្តែង",
    "មតិអ្នកទស្សនា",
    "leave a reply",
)

# Containers outside the main detail body that contain duplicated 20-genre mega-menus,
# sidebars, widgets, or comments.
CHROME_NOISE_SELECTORS: tuple[str, ...] = (
    "header",
    "nav",
    "footer",
    "aside",
    "#header",
    "#arch-menu",
    ".main-header",
    ".menu",
    ".responsive",
    "#sidebar",
    ".sidebar",
    ".widget",
    "#comments",
    ".comments-area",
    ".comment-respond",
    ".srelacionados",
    "script",
    "style",
    "noscript",
)

SYNOPSIS_CONTAINER_SELECTORS: tuple[str, ...] = (
    "#info .wp-content",
    ".sbox .wp-content",
    ".wp-content",
    ".movie-description",
    ".description",
    ".entry-content",
    "#info",
)

UI_NOISE_EXACT: frozenset[str] = frozenset(
    {
        "loading..",
        "loading...",
        "loading",
        "កំពុងផ្ទុក..",
        "កំពុងផ្ទុក...",
        "កំពុងផ្ទុក",
        "សង្ខេប",
        "រឿងសង្ខេប",
        "សាច់រឿង",
        "synopsis",
        "overview",
        "plot",
        "description",
        "storyline",
        "info",
        "ព័ត៌មាន",
        "អ្នកដឹងនាំ",
        "អ្នកដឹកនាំ",
        "តួសម្តែង",
        "director",
        "directors",
        "cast",
        "actors",
        "មតិអ្នកទស្សនា",
        "comments",
        "seasons",
        "episodes",
        "រដូវកាល",
        "ភាគ",
    }
)

UI_NOISE_PREFIXES: tuple[str, ...] = (
    "សូមចុចលើរដូវកាលនីមួយៗខាងក្រោម",
    "ពិនិត្យការបញ្ជាទិញរបស់អ្នក",
    "មតិអ្នកទស្សនា",
)

PLACEHOLDER_IMAGE_TOKENS: tuple[str, ...] = (
    "ssss2.png",
    "themes/dooplay/assets",
    "blank.gif",
    "placeholder",
    "gravatar.com",
)

NON_TITLE_BRACKET_RE = re.compile(
    r"^(?:\d{3,4}p|4k|hd|fhd|uhd|cam|ts|sub|dub|khmer|eng|end|new|hot|vip|free|ova|special)s?$",
    re.IGNORECASE,
)

STANDALONE_BRACKET_LINE_RE = re.compile(r"^\s*\[([^\[\]]{2,150})\]\s*$")
TRAILING_BRACKET_RE = re.compile(r"\s*\[([^\[\]]{2,150})\]\s*$")

INLINE_METADATA_CUT_RE = re.compile(
    r"(?:ចំណងជើងដើម|Original\s+title|រង្វាយតម្លៃលើ\s*(?:IMDb|TMDb)|(?:IMDb|TMDb)\s+Rating|អ្នកដឹងនាំ|អ្នកដឹកនាំ|តួសម្តែង|មតិអ្នកទស្សនា)\b.*$",
    re.IGNORECASE | re.DOTALL,
)

FREE_BADGE_MARKERS: tuple[str, ...] = ("ឥតគិតថ្លៃ", "free episode", "free")
WALLET_GATE_MARKERS: tuple[str, ...] = (
    "ពិនិត្យការបញ្ជាទិញរបស់អ្នក",
    "សមតុល្យទឹកប្រាក់",
    "ទិញឥឡូវនេះ",
    "បញ្ចូលទឹកប្រាក់",
)


def text_of(node: Any) -> str:
    """Collapse inline whitespace of a BS4 node or string into a single line."""
    if node is None:
        return ""
    if isinstance(node, str):
        value = node
    else:
        value = node.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", value).strip()


def normalize_multiline_text(raw: str) -> str:
    """Preserve paragraph boundaries while normalizing horizontal whitespace."""
    lines: list[str] = []
    for line in (raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        cleaned = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n\n".join(lines)


def is_standalone_bracket_title(line: str) -> bool:
    match = STANDALONE_BRACKET_LINE_RE.match(line or "")
    if not match:
        return False
    inner = match.group(1).strip()
    return bool(inner) and not NON_TITLE_BRACKET_RE.match(inner)


def is_metadata_or_noise_line(line: str) -> bool:
    """Return True if a candidate paragraph is actually a UI label, metadata line, or rating line."""
    cleaned = (line or "").strip()
    if not cleaned:
        return True
    folded = cleaned.casefold().rstrip(":：")
    if folded in UI_NOISE_EXACT:
        return True
    if any(folded.startswith(prefix.casefold()) for prefix in UI_NOISE_PREFIXES):
        return True
    if is_standalone_bracket_title(cleaned):
        return True
    if any(folded.startswith(marker) for marker in SYNOPSIS_STOP_MARKERS):
        return True
    # Pure rating/vote line such as "9.5 10 votes" or "TMDb 7.314 420 នាក់"
    if re.fullmatch(
        r"(?:(?:imdb|tmdb)\s*(?:rating|រង្វាយតម្លៃ)?\s*)?\d+(?:\.\d+)?\s+[\d,]+\s*(?:votes?|នាក់)",
        folded,
        re.IGNORECASE,
    ):
        return True
    # Release/runtime metadata line like "Feb. 16, 2024 NA 84 Min. PG-13"
    if re.search(r"\b\d{1,3}\s*(?:Min\.?|Minutes?)\b", cleaned, re.IGNORECASE) and re.search(
        r"\b(?:19|20)\d{2}\b", cleaned
    ):
        if len(cleaned) < 120:
            return True
    return False


def clean_synopsis_paragraph(text: str) -> str:
    """Trim inline trailing metadata markers or bracketed English title from a synopsis paragraph."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    if is_metadata_or_noise_line(cleaned):
        return ""

    # Cut trailing inline metadata if markup collapsed into one text node
    cleaned = INLINE_METADATA_CUT_RE.sub("", cleaned).strip()
    if not cleaned:
        return ""

    # If a trailing [English Title] is attached to the end of a Khmer/prose paragraph, strip it
    trailing_match = TRAILING_BRACKET_RE.search(cleaned)
    if trailing_match:
        candidate_title = trailing_match.group(1).strip()
        prefix = cleaned[: trailing_match.start()].strip()
        if prefix and not re.search(r"[\u1780-\u17FF]", candidate_title):
            cleaned = prefix

    if is_metadata_or_noise_line(cleaned):
        return ""
    if len(cleaned) < 4:
        return ""
    return cleaned


def split_node_into_paragraphs(container: Tag) -> list[str]:
    """Extract ordered paragraphs from a container supporting both <p>/<blockquote> and <br> blocks."""
    paragraphs: list[str] = []

    # Replace <br> tags in a shallow clone-like traversal by walking children
    block_tags = {"p", "blockquote", "li", "div", "article", "section"}
    has_child_blocks = any(
        isinstance(child, Tag) and child.name in block_tags for child in container.children
    )

    if not has_child_blocks:
        # Container has direct text or <br>-separated text
        buf: list[str] = []
        for elem in container.descendants:
            if isinstance(elem, Tag) and elem.name == "br":
                joined = re.sub(r"\s+", " ", " ".join(buf)).strip()
                if joined:
                    paragraphs.append(joined)
                buf.clear()
            elif isinstance(elem, NavigableString):
                parent = elem.parent
                if parent and parent.name in {"script", "style", "noscript"}:
                    continue
                txt = str(elem).strip()
                if txt:
                    buf.append(txt)
        if buf:
            joined = re.sub(r"\s+", " ", " ".join(buf)).strip()
            if joined:
                paragraphs.append(joined)
        return paragraphs

    # Mixed container: collect direct text/<br> runs AND child block elements in document order
    buf = []

    def flush_buf() -> None:
        if buf:
            joined = re.sub(r"\s+", " ", " ".join(buf)).strip()
            if joined:
                paragraphs.append(joined)
            buf.clear()

    for child in container.children:
        if isinstance(child, NavigableString):
            txt = str(child).strip()
            if txt:
                buf.append(txt)
        elif isinstance(child, Tag):
            if child.name in {"script", "style", "noscript"}:
                continue
            if child.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                flush_buf()
                heading_txt = text_of(child)
                if heading_txt:
                    paragraphs.append(f"__HEADING__:{heading_txt}")
            elif child.name == "br":
                flush_buf()
            elif child.name in block_tags:
                flush_buf()
                paragraphs.extend(split_node_into_paragraphs(child))
            else:
                txt = text_of(child)
                if txt:
                    buf.append(txt)
    flush_buf()
    return paragraphs


def extract_synopsis_from_dom(
    soup: BeautifulSoup,
    heading_labels: Iterable[str] = SYNOPSIS_HEADINGS,
) -> str:
    """Robustly extract single- or multi-paragraph synopsis from DooPlay / KhDiamond HTML.

    Fixes all root causes from the legacy fetcher:
    1. Does not abort when ``[English Title]`` appears before, inside, or after the synopsis.
    2. Does not discard short Khmer sentences (< 25 chars).
    3. Extracts text from ``div.wp-content`` whether structured as ``<p>`` children,
       ``<br>``-separated text nodes, or direct text alongside metadata ``<p>`` tags.
    4. Stops cleanly at genuine trailing metadata sections (``ចំណងជើងដើម``, ``អ្នកដឹកនាំ``,
       ``តួសម្តែង``, ``រង្វាយតម្លៃលើ IMDb/TMDb``, ``មតិអ្នកទស្សនា``).
    """
    labels = [label.casefold() for label in heading_labels]
    heading: Tag | None = None

    for candidate in soup.find_all(re.compile(r"^h[1-6]$")):
        candidate_text = text_of(candidate).casefold()
        if any(label in candidate_text for label in labels):
            heading = candidate
            break

    chunks: list[str] = []
    seen: set[str] = set()

    def add_candidate(raw_line: str) -> bool:
        """Process a raw paragraph; return False if we hit a hard stop section."""
        stripped = (raw_line or "").strip()
        if not stripped:
            return True
        if stripped.startswith("__HEADING__:"):
            h_text = stripped.split(":", 1)[1].strip().casefold()
            if any(label in h_text for label in labels):
                return True
            # Hit a different section heading (e.g. Director, Cast, Comments)
            return False

        folded = stripped.casefold()
        # Check if paragraph starts with a hard stop marker
        if any(folded.startswith(marker) for marker in SYNOPSIS_STOP_MARKERS):
            return False

        # Skip standalone bracketed English title lines without stopping!
        if is_standalone_bracket_title(stripped):
            return True

        # If paragraph contains an inline stop marker later in the text, keep the prefix
        # and then signal stop after adding the prefix.
        has_inline_stop = any(marker in folded for marker in SYNOPSIS_STOP_MARKERS)
        cleaned = clean_synopsis_paragraph(stripped)
        if cleaned and cleaned.casefold() not in seen:
            chunks.append(cleaned)
            seen.add(cleaned.casefold())
        if has_inline_stop:
            return False
        if sum(len(part) for part in chunks) >= 6000:
            return False
        return True

    # Strategy 1: Walk forward from the synopsis heading
    if heading is not None:
        # Check if the heading is inside a dedicated container like #info or .sbox
        parent_box = heading.find_parent(class_=re.compile(r"\b(?:sbox|wp-content|entry-content)\b")) or heading.find_parent(id="info")
        if parent_box is not None:
            raw_paras = split_node_into_paragraphs(parent_box)
            passed_heading = False
            for raw_p in raw_paras:
                if raw_p.startswith("__HEADING__:"):
                    h_txt = raw_p.split(":", 1)[1].strip().casefold()
                    if any(label in h_txt for label in labels):
                        passed_heading = True
                        continue
                    if passed_heading:
                        break
                elif passed_heading:
                    if not add_candidate(raw_p):
                        break

        if not chunks:
            for node in heading.find_all_next(["p", "blockquote", "div", "article", "h1", "h2", "h3", "h4", "h5", "h6"]):
                if re.match(r"^h[1-6]$", node.name or ""):
                    if node is not heading:
                        break
                    continue
                if node.name in {"div", "article"}:
                    # If div has child paragraphs, we still check direct text nodes before skipping
                    direct_texts = [
                        str(c).strip()
                        for c in node.children
                        if isinstance(c, NavigableString) and str(c).strip()
                    ]
                    if direct_texts:
                        if not add_candidate(" ".join(direct_texts)):
                            break
                    if node.find(["p", "blockquote", "div", "article"]):
                        continue
                for raw_p in split_node_into_paragraphs(node):
                    if not add_candidate(raw_p):
                        break
                else:
                    continue
                break

    if chunks:
        return "\n\n".join(chunks)

    # Strategy 2: Inspect known DooPlay description containers directly
    for selector in SYNOPSIS_CONTAINER_SELECTORS:
        for container in soup.select(selector):
            chunks.clear()
            seen.clear()
            for raw_p in split_node_into_paragraphs(container):
                if not add_candidate(raw_p):
                    break
            if chunks:
                return "\n\n".join(chunks)

    return ""


def get_main_content_scope(soup: BeautifulSoup) -> Tag | BeautifulSoup:
    """Return a cloned or scoped content root excluding header mega-menus, sidebars, and comments."""
    # Clone the soup so stripping header/nav/footer does not mutate the caller's soup
    cloned = BeautifulSoup(str(soup), "html.parser")
    for sel in CHROME_NOISE_SELECTORS:
        for noise in cloned.select(sel):
            noise.decompose()
    for candidate_sel in ("#single", "main", "article.post", ".content", "body"):
        found = cloned.select_one(candidate_sel)
        if found is not None:
            return found
    return cloned


def safe_public_http_url(url: str, allowed_host_suffix: str | None = SITE_HOST) -> bool:
    """Conservative URL check; reject non-HTTP(S), credentials, and local/private IPs."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username or parsed.password:
            return False
        host = parsed.hostname.lower().rstrip(".")
        if allowed_host_suffix:
            suffix = allowed_host_suffix.lower().rstrip(".")
            if host != suffix and not host.endswith("." + suffix):
                return False
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global:
                return False
        except ValueError:
            pass
        return True
    except Exception:
        return False


def redact_html_for_debug(html: str) -> str:
    """Strip cookies, nonces, tokens, and email addresses before saving debug HTML snapshots."""
    redacted = html or ""
    # Redact WordPress / DooPlay nonces and token values in inline JSON or inputs
    redacted = re.sub(
        r'("(?:nonce|security|token|access_token|refresh_token|cookie|session[^"]*)"\s*:\s*)"[^"]*"',
        r'\1"[REDACTED]"',
        redacted,
        flags=re.IGNORECASE,
    )
    redacted = re.sub(
        r"((?:name|id)=[\"'](?:[^\"']*nonce[^\"']*|_wpnonce|csrf[^\"']*)[\"'][^>]*value=[\"'])[^\"']*([\"'])",
        r"\1[REDACTED]\2",
        redacted,
        flags=re.IGNORECASE,
    )
    # Redact email addresses
    redacted = re.sub(
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
        "[REDACTED_EMAIL]",
        redacted,
    )
    return redacted
