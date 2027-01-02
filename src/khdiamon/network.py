"""Network layer: authenticated sessions, login flow, and media resolution.

Implements the same parsing pipeline as the original downloader (nonce,
player option, embed, master/master-variant selection, media-segment parse,
stream token) but as pure functions that tests can run offline with stubs.

Login uses the site's ``dooplay_login`` AJAX endpoint.  A failed login marks the
account unhealthy; the caller is responsible for the retry policy.
"""

from __future__ import annotations

import html as _html_module
import json as _json_module
import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from khdiamon.catalog import (
    UntrustedUrlError,
    canonical_media_url,
    validate_response_url,
)
from khdiamon.config import BASE_DIR
from khdiamon.security import is_safe_http_url, mask_email

try:
    from curl_cffi import requests as _cffi_requests
except Exception:  # pragma: no cover - offline tests stub this
    _cffi_requests = None  # type: ignore

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
IMPERSONATE = "chrome120"
BASE_URL = "https://khdiamond.net"
STREAM_HOST = "https://stream.khdiamond.net"
AJAX_URL = BASE_URL + "/wp-admin/admin-ajax.php"
LOGIN_URL = BASE_URL + "/my-account/"


logger = logging.getLogger("khdiamon.network")

# ---- credentials source -------------------------------------------------


def _read_accounts(path: str | None = None) -> list[tuple[str, str]]:
    p = Path(path or (BASE_DIR / "accounts.txt"))
    return p.read_text(encoding="utf-8", errors="ignore").splitlines() \
        if p.exists() else []


# ---- login ---------------------------------------------------------------


def _build_session() -> _cffi_requests.Session:
    if _cffi_requests is None:
        raise RuntimeError("curl_cffi is required")
    s = _cffi_requests.Session(impersonate=IMPERSONATE)
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return s


class AuthenticationError(RuntimeError):
    """The configured account could not be authenticated."""


class EntitlementDeniedError(PermissionError):
    """The authenticated account is not entitled to access the requested content."""


def _perform_login(session, email: str, password: str, timeout: int) -> bool:
    """Authenticate an existing session without logging credential material."""
    login_page = session.get(LOGIN_URL, timeout=timeout)
    if getattr(login_page, "status_code", 200) not in range(200, 400):
        return False
    response = session.post(
        AJAX_URL,
        data={"log": email, "pwd": password, "rmb": "forever",
              "red": BASE_URL + "/", "action": "dooplay_login"},
        timeout=timeout,
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": LOGIN_URL},
    )
    if getattr(response, "status_code", 200) not in range(200, 300):
        return False
    try:
        payload = response.json()
        return isinstance(payload, dict) and bool(payload.get("response", False))
    except Exception:
        return '"response":true' in str(getattr(response, "text", "")).replace(" ", "")


def make_session(email: str = "", password: str = "", timeout: int = 60) -> _cffi_requests.Session:
    """Create an authenticated session or an explicit guest catalog session.

    Passing credentials is fail-closed: login failure closes the HTTP session
    and raises :class:`AuthenticationError`. Guest sessions are created only
    when *both* credential arguments are empty; the queue never uses that path.
    """
    session = _build_session()
    if not email and not password:
        return session
    if not email or not password:
        try:
            session.close()
        except Exception:
            pass
        raise AuthenticationError("both account identifier and password are required")
    try:
        if not _perform_login(session, email, password, timeout):
            raise AuthenticationError(
                f"authentication failed for {mask_email(email)}"
            )
    except AuthenticationError:
        try:
            session.close()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            session.close()
        except Exception:
            pass
        raise AuthenticationError(
            f"authentication request failed ({type(exc).__name__})"
        ) from exc
    return session


def _login_cached(email: str, password: str, timeout: int = 60) -> bool:
    session = _build_session()
    try:
        return _perform_login(session, email, password, timeout)
    except Exception:
        return False
    finally:
        try:
            session.close()
        except Exception:
            pass


def login(email: str, password: str, timeout: int = 60) -> bool:
    """Authenticate one account; returns True when the session is authenticated."""
    ok = _login_cached(email, password, timeout)
    logger.info("auth %s=%s", mask_email(email), ok)
    return ok


# ---- HTML / HLS parsing ---------------------------------------------------


def parse_search_results(html: str) -> list[dict[str, str]]:
    """Parse movie results using the shared global-catalog parser."""
    from khdiamon.catalog import parse_search_results as _parse

    return _parse(html)


def search_movies(session, query: str, timeout: int = 30) -> list[dict[str, str]]:
    from urllib.parse import quote_plus

    response = session.get(f"{BASE_URL}/?s={quote_plus(query)}", timeout=timeout)
    if response.status_code != 200:
        raise RuntimeError(f"movie search failed: HTTP {response.status_code}")
    validate_response_url(response, f"{BASE_URL}/?s={quote_plus(query)}")
    return parse_search_results(response.text)


def _get_nonce(html: str) -> str | None:
    for pat in (
        r"var\s+dtAjax\s*=\s*\{[^}]*['\"]nonce['\"]\s*:\s*['\"]([^'\"]+)['\"]",
        r"['\"]nonce['\"]\s*:\s*['\"]([A-Za-z0-9]+)['\"]",
    ):
        m = re.search(pat, html, re.DOTALL)
        if m:
            return m.group(1)
    return None


_BAD_EMBED_HOSTS = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "facebook.com",
    "fb.watch",
    "dailymotion.com",
    "vimeo.com",
)


def _nume_rank(n: str) -> int:
    try:
        return int(n)
    except (TypeError, ValueError):
        return 9999


def _is_bad_embed(url: str) -> bool:
    try:
        host = (
            urlsplit("https:" + url if url.startswith("//") else url).hostname or ""
        ).lower()
    except Exception:
        return True
    return any(h in host for h in _BAD_EMBED_HOSTS)


def _player_candidates(html: str) -> list[dict]:
    out: list[dict] = []
    for tag in re.findall(r"<[^>]*data-post=[^>]*>", html, re.IGNORECASE):
        attrs = {
            k.lower(): v for k, v in re.findall(
                r"data-(type|post|nume)\s*=\s*['\"]([^'\"]*)['\"]", tag, re.IGNORECASE
            )
        }
        if "post" in attrs and "nume" in attrs:
            out.append({
                "type": attrs.get("type", "movie") or "movie",
                "post": attrs["post"],
                "nume": attrs["nume"],
            })
    if not out:
        m = re.search(r"data-post=['\"](\d+)['\"][^>]*data-nume=['\"](\d+)['\"]", html)
        if m:
            out.append({"type": "movie", "post": m.group(1), "nume": m.group(2)})
    out.sort(key=lambda c: (
        c["nume"].strip().lower() == "trailer",
        _nume_rank(c["nume"]),
    ))
    return out


def _get_player_option(html: str) -> dict | None:
    cands = _player_candidates(html)
    return cands[0] if cands else None


def _get_embed_url(s, nonce: str, post: str, nume: str, ptype: str,
                   referer: str, timeout: int = 60) -> str | None:
    try:
        r = s.post(
            AJAX_URL, data={"action": "doo_player_ajax", "nonce": nonce,
                            "post": post, "nume": nume, "type": ptype},
            timeout=timeout,
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": referer},
        )
        return r.json().get("embed_url")
    except Exception:
        return None


def _parse_embed(html: str) -> tuple[list[str], str | None]:
    """Extract HLS source URLs while tolerating common player-template revisions."""
    paths: list[str] = []
    token: str | None = None
    marker = re.search(r"(?:const|let|var)\s+srcs\s*=\s*", html, re.IGNORECASE)
    if marker:
        start = html.find("[", marker.end())
        if start != -1:
            try:
                data, _ = _json_module.JSONDecoder().raw_decode(html[start:])
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict):
                            val = item.get("file") or item.get("src") or item.get("url")
                            if isinstance(val, str) and val.strip():
                                paths.append(val.strip())
                        elif isinstance(item, str) and item.strip():
                            paths.append(item.strip())
            except Exception:
                pass
    t = re.search(
        r"""(?:const|let|var)\s+streamToken\s*=\s*(['"])(.*?)\1""",
        html,
        re.IGNORECASE | re.DOTALL,
    )
    if t:
        token = t.group(2).strip() or None
    if not paths:
        for match in re.finditer(r"""(?:sources|source|file)\s*[:=]\s*(\[[\s\S]*?\])""", html, re.IGNORECASE):
            try:
                data, _ = _json_module.JSONDecoder().raw_decode(match.group(1))
            except Exception:
                continue
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        val = item.get("file") or item.get("src") or item.get("url")
                        if isinstance(val, str) and val.strip():
                            paths.append(val.strip())
            if paths:
                break
    return list(dict.fromkeys(paths)), token


def _get_title(html: str, fallback: str = "untitled") -> str:
    # FIX: use top-level html module import instead of __import__('html') inline.
    for pat in (
        r"<h1[^>]*class=['\"][^'\"]*epih1[^'\"]*['\"][^>]*>(.*?)</h1>",
        r"<h1[^>]*class=['\"][^'\"]*entry-title[^'\"]*['\"][^>]*>(.*?)</h1>",
    ):
        m = re.search(pat, html, re.DOTALL)
        if m:
            return _html_module.unescape(
                re.sub(r"<[^>]+>", "", m.group(1)).strip()) or fallback
    m = re.search(r"<title>([^<]+)</title>", html)
    if m:
        return _html_module.unescape(
            re.sub(r"\s*[-|–]\s*.*$", "", m.group(1).strip())) or fallback
    return fallback


def _get_og_image(html: str) -> str | None:
    for pat in (
        r'<meta\s+property=["\'"]og:image["\']\s+content=["\'"]([^"\']+)["\'"]',
        r'<meta\s+content=["\'"]([^"\']+)["\']\s+property=["\'"]og:image["\'"]',
        r'<meta\s+name=["\'"]thumbnail["\']\s+content=["\'"]([^"\']+)["\'"]',
    ):
        m = re.search(pat, html, re.IGNORECASE)
        if m:
            url = m.group(1).strip()
            if url.startswith("//"):
                return "https:" + url
            if url.startswith("/"):
                return BASE_URL + url
            return _safe_url(url)
    return None


def _safe_url(url: str | None) -> str | None:
    """Return an absolute public HTTP(S) URL, rejecting local resource URLs."""
    return url if is_safe_http_url(url) else None


def _safe_response_url(response, requested_url: str) -> str | None:
    """Validate the final response URL after automatic redirects."""
    final_url = getattr(response, "url", None) or requested_url
    return _safe_url(final_url)


def _parse_master(text: str, master_url: str) -> list[tuple[int, str, str]]:
    variants, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if lines[i].startswith("#EXT-X-STREAM-INF"):
            bw = re.search(r"BANDWIDTH=(\d+)", lines[i])
            res = re.search(r"RESOLUTION=(\d+x\d+)", lines[i])
            bw = int(bw.group(1)) if bw else 0
            res = res.group(1) if res else "?"
            j = i + 1
            while j < len(lines) and (lines[j].startswith("#") or lines[j].strip() == ""):
                j += 1
            if j < len(lines):
                variants.append((bw, res, urljoin(master_url, lines[j].strip())))
            i = j + 1
        else:
            i += 1
    return variants


def _pick_variant(variants: list[tuple[int, str, str]], quality: str):
    if not variants:
        return None
    variants = sorted(variants, key=lambda x: x[0], reverse=True)
    requested = quality.strip().lower().removeprefix("p")
    if requested in ("best", "auto", "max", "highest", ""):
        return variants[0]
    alias_map = {
        "4k": "2160",
        "uhd": "2160",
        "2k": "1440",
        "qhd": "1440",
        "fhd": "1080",
        "fullhd": "1080",
        "hd": "720",
        "sd": "480",
    }
    requested = alias_map.get(requested, requested)
    for variant in variants:
        match = re.fullmatch(r"\d+x(\d+)", variant[1])
        if match and match.group(1) == requested:
            return variant
    if requested.isdigit():
        target_h = int(requested)
        ranked: list[tuple[int, int, tuple[int, str, str]]] = []
        for idx, variant in enumerate(variants):
            m_wh = re.fullmatch(r"(\d+)x(\d+)", variant[1])
            if not m_wh:
                continue
            w, h = int(m_wh.group(1)), int(m_wh.group(2))
            # Handle 2.39:1 cinemascope crops (e.g. 3840x1606 -> 2160p, 1920x800 -> 1080p, 1280x534 -> 720p)
            effective_h = max(h, round(w * 9 / 16)) if w > h else h
            dist = min(abs(h - target_h), abs(effective_h - target_h))
            ranked.append((dist, idx, variant))
        if ranked:
            ranked.sort(key=lambda item: (item[0], item[1]))
            return ranked[0][2]
    return variants[0]


def resolve_variant_from_master(
    session,
    master_variants: list[tuple[int, str, str]],
    quality: str,
    headers: dict[str, str],
    timeout: int = 25,
) -> dict | None:
    """Fast-path quality switch directly from cached HLS master playlist variants (~150ms)."""
    if not master_variants:
        return None
    picked = _pick_variant(master_variants, quality)
    if not picked:
        return None
    bw, res, media_url = picked
    media_url = _safe_url(media_url)
    if not media_url:
        return None
    try:
        resp = session.get(media_url, headers=headers, timeout=timeout)
    except Exception:
        return None
    if getattr(resp, "status_code", 0) != 200:
        return None
    final_media_url = _safe_response_url(resp, media_url)
    if not final_media_url:
        return None
    media_text = resp.text
    base = final_media_url.rsplit("/", 1)[0] + "/"
    try:
        segments, duration = _media_segments(media_text, base)
    except UnsupportedPlaylistError:
        return None
    if not segments:
        return None
    seg_durations, discontinuities = _parse_playlist_timing(media_text, base)
    avail_qualities = [
        v[1] for v in sorted(master_variants, key=lambda x: x[0], reverse=True) if v[1] and v[1] != "?"
    ]
    return {
        "quality": res,
        "available_qualities": avail_qualities,
        "master_variants": list(master_variants),
        "bandwidth": bw,
        "segments": segments,
        "segment_durations": seg_durations if len(seg_durations) == len(segments) else [],
        "discontinuities": sorted(discontinuities),
        "duration_seconds": duration,
    }


def _parse_playlist_timing(text: str, base: str) -> tuple[list[float], set[int]]:
    """Extract exact per-segment EXTINF durations and discontinuity indices."""
    durations: list[float] = []
    discontinuities: set[int] = set()
    pending_dur = 6.0
    pending_disc = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.upper().startswith("#EXT-X-DISCONTINUITY"):
            pending_disc = True
        elif line.startswith("#EXTINF:"):
            try:
                pending_dur = float(line.split(":", 1)[1].split(",", 1)[0])
            except ValueError:
                pending_dur = 6.0
        elif not line.startswith("#"):
            url = _safe_url(urljoin(base, line))
            if url:
                if pending_disc and durations:
                    discontinuities.add(len(durations))
                durations.append(max(0.1, pending_dur))
                pending_dur = 6.0
                pending_disc = False
    return durations, discontinuities


def _media_segments(text: str, base: str) -> tuple[list[str], float]:
    segments, duration = [], 0.0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("#EXT-X-KEY:"):
            method = re.search(r"METHOD=([^,\s]+)", line, re.IGNORECASE)
            if method and method.group(1).strip('"\'').upper() != "NONE":
                raise UnsupportedPlaylistError(
                    "encrypted HLS playlists are not supported by the segment merger"
                )
        if upper.startswith("#EXT-X-MAP:"):
            raise UnsupportedPlaylistError(
                "fMP4 HLS playlists with EXT-X-MAP are not supported by the segment merger"
            )
        if upper.startswith("#EXT-X-BYTERANGE:"):
            raise UnsupportedPlaylistError(
                "HLS byte-range segments are not supported by the segment downloader"
            )
        if upper.startswith(("#EXT-X-PART:", "#EXT-X-PRELOAD-HINT:")):
            raise UnsupportedPlaylistError(
                "low-latency HLS playlists are not supported"
            )
        if line.startswith("#EXTINF:"):
            try:
                duration += float(line.split(":", 1)[1].split(",", 1)[0])
            except ValueError:
                pass
        elif not line.startswith("#"):
            url = _safe_url(urljoin(base, line))
            if url:
                segments.append(url)
    return segments, duration


class UnsupportedPlaylistError(RuntimeError):
    """The HLS playlist uses features the TS segment merger cannot preserve."""


# ---- episode resolution ----------------------------------------------------


def _raise_for_access(response, *, what: str) -> None:
    """Strict-mode classification of 401/403 into typed, non-retryable errors."""
    code = getattr(response, "status_code", 0)
    if code == 401:
        raise AuthenticationError(f"session not authenticated ({what}: HTTP 401)")
    if code == 403:
        raise EntitlementDeniedError(f"access denied by provider ({what}: HTTP 403)")


_LOGIN_PATH_MARKERS = ("/my-account", "/login", "wp-login")
_PURCHASE_GATE_MARKERS = (
    "ពិនិត្យការបញ្ជាទិញរបស់អ្នក",
    "ទិញម្តង មើលបានរហូត",
    "បញ្ចូលទឹកប្រាក់",
    "ភាពយន្តដែលបានទិញរួចមិនអាចបង្វិល",
)


def _response_rotated_login_cookie(response) -> bool:
    headers = getattr(response, "headers", None)
    if not headers:
        return False
    multi = getattr(headers, "multi_items", None)
    items = multi() if callable(multi) else headers.items()
    for k, v in items:
        if str(k).lower() == "set-cookie" and "khdiamond_rfr_lgck" in str(v):
            return True
    return False


def _looks_like_login_redirect(response, requested_url: str) -> bool:
    final = str(getattr(response, "url", "") or "")
    if not final or final == requested_url:
        return False
    path = urlsplit(final).path.lower()
    return any(m in path for m in _LOGIN_PATH_MARKERS)


def resolve_episode(session, url: str, quality: str = "1080",
                    timeout: int = 60, strict: bool = False) -> dict | None:
    """Resolve a page to a playable HLS source.

    With ``strict=False`` (legacy behavior) every failure returns ``None``.
    With ``strict=True`` an unauthenticated session raises
    :class:`AuthenticationError` and an entitlement refusal raises
    :class:`EntitlementDeniedError`, so callers can classify without retrying.
    """
    # Accept canonical movie, TV-series, and episode page URLs. The page URL is
    # validated against the authorized KhDiamond host before any request.
    if not canonical_media_url(url):
        logger.warning("rejected non-canonical media URL")
        return None
    try:
        r = session.get(url, timeout=timeout, headers={"Referer": BASE_URL + "/"})
    except Exception:
        return None
    if _response_rotated_login_cookie(r):
        # First visit after dooplay_login rotates wordpress_sec_ cookies via khdiamond_rfr_lgck;
        # reload once so dtAjax.nonce matches the rotated cookie jar.
        try:
            r_fresh = session.get(url, timeout=timeout, headers={"Referer": BASE_URL + "/"})
            if getattr(r_fresh, "status_code", 0) == 200:
                r = r_fresh
        except Exception:
            pass
    if strict:
        _raise_for_access(r, what="media page")
        if r.status_code == 200 and _looks_like_login_redirect(r, url):
            raise AuthenticationError("session not authenticated (redirected to login)")
    if r.status_code != 200:
        return None
    try:
        validate_response_url(r, url)
    except UntrustedUrlError as exc:
        logger.warning("rejected movie-page redirect: %s", exc)
        return None
    page_html = r.text
    title = _get_title(page_html)
    nonce = _get_nonce(page_html)
    candidates = _player_candidates(page_html)
    non_trailer_candidates = [
        opt for opt in candidates if opt["nume"].strip().lower() != "trailer"
    ]
    if not (nonce and non_trailer_candidates):
        if strict:
            if "dooplay_login" in page_html:
                raise AuthenticationError("session not authenticated (login form served)")
            if any(m in page_html for m in _PURCHASE_GATE_MARKERS):
                raise EntitlementDeniedError("content requires purchase/entitlement")
        return None

    for opt in candidates:
        if opt["nume"].strip().lower() == "trailer":
            continue
        embed = _get_embed_url(
            session, nonce, opt["post"], opt["nume"], opt["type"], url, timeout
        )
        if not embed:
            continue
        embed_str = str(embed)
        if embed_str.startswith("//"):
            embed_str = "https:" + embed_str
        embed = _safe_url(urljoin(BASE_URL + "/", embed_str))
        if not embed or _is_bad_embed(embed):
            continue
        try:
            e = session.get(embed, timeout=timeout, headers={"Referer": url})
        except Exception:
            continue
        if strict:
            _raise_for_access(e, what="embed")
        if e.status_code != 200:
            continue
        embed_response_url = _safe_response_url(e, embed)
        if not embed_response_url:
            logger.warning("rejected embed redirect to an unsafe destination")
            continue
        embed = embed_response_url
        embed_html = e.text
        paths, token = _parse_embed(embed_html)
        if not paths:
            continue
        stream_hdr = {
            "X-Stream-Token": token or "",
            "Referer": embed or "",
            "Origin": BASE_URL,
            "User-Agent": UA,
        }
        master_text, master_url = None, None
        for p in paths:
            u = _safe_url(urljoin(embed or "", p))
            if not u:
                continue
            try:
                mr = session.get(u, headers=stream_hdr, timeout=timeout)
            except Exception:
                continue
            if strict:
                _raise_for_access(mr, what="master playlist")
            final_master_url = _safe_response_url(mr, u)
            if mr.status_code == 200 and final_master_url and "#EXTM3U" in mr.text:
                master_text, master_url = mr.text, final_master_url
                break
        if not master_text:
            continue
        variants = _parse_master(master_text, master_url)
        direct_media = not variants and "#EXTINF" in master_text
        if direct_media:
            variants = [(0, "?", master_url)]
        picked = _pick_variant(variants, quality)
        if not picked:
            continue
        bw, res, media_url = picked
        media_url = _safe_url(media_url)
        if not media_url:
            continue
        if direct_media:
            media_text = master_text
        else:
            try:
                media = session.get(media_url, headers=stream_hdr, timeout=timeout)
            except Exception:
                continue
            if strict:
                _raise_for_access(media, what="media playlist")
            if media.status_code != 200:
                continue
            final_media_url = _safe_response_url(media, media_url)
            if not final_media_url:
                logger.warning("rejected media-playlist redirect to an unsafe destination")
                continue
            media_url = final_media_url
            media_text = media.text
        base = media_url.rsplit("/", 1)[0] + "/"
        segments, duration = _media_segments(media_text, base)
        if not segments:
            continue
        seg_durations, discontinuities = _parse_playlist_timing(media_text, base)
        sorted_variants = sorted(variants, key=lambda x: x[0], reverse=True)
        avail_qualities = [v[1] for v in sorted_variants if v[1] and v[1] != "?"]
        cached_master_variants = [
            (int(v[0]), str(v[1]), str(v[2]))
            for v in sorted_variants
            if not direct_media and _safe_url(v[2])
        ]
        return {
            "post": opt["post"],
            "title": title,
            "quality": res,
            "available_qualities": avail_qualities,
            "master_variants": cached_master_variants,
            "bandwidth": bw,
            "segments": segments,
            "segment_durations": seg_durations if len(seg_durations) == len(segments) else [],
            "discontinuities": sorted(discontinuities),
            "duration_seconds": duration,
            "stream_token": token,
            "embed_referer": embed or "",
            "poster_url": _get_og_image(embed_html) or _get_og_image(page_html),
        }
    return None
