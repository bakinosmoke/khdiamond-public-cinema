"""Authorized read-only SabayFlix provider client & metadata normalizer.

Follows the documented SabayFlix HTTPS API contract from the ``sabayflix``
project:
  - Allow-listed HTTPS API bases only (no redirects, TLS verified, 2 MB cap)
  - 5xx / timeout / connection retries only (never retries 4xx or SSL errors)
  - Endpoints: ``POST /auth/login``, ``GET /profile``, ``GET /films``, ``GET /film``
  - Never logs passwords, JWTs, or private user fields.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

from khdiamon.core.models import ContentType

WEB_ORIGIN = "https://www.sabayflix.net"
DEFAULT_API_BASE = "https://www.sabayflix.net/api"
TIMEOUT = 18
MAX_RESPONSE_BYTES = 2_000_000
MAX_RETRIES = 2
RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504})

ALLOWED_BASES = frozenset(
    {
        ("www.sabayflix.net", "/api"),
        ("api.sf-api.net", "/api/v1"),
        ("api-v2.sf-api.net", "/api/v1"),
    }
)

_JWT_RE = re.compile(r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$")
_KHMER_RE = re.compile(r"[\u1780-\u17ff]")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2}|21\d{2})\b")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


class SabayFlixError(RuntimeError):
    """Sanitized SabayFlix API error."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class SabayFlixAuthError(SabayFlixError):
    """Raised when SabayFlix credentials or JWT are rejected."""


class SabayFlixEntitlementError(SabayFlixError):
    """Raised when a SabayFlix account lacks rental/membership entitlement for a stream."""


_SF_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_SF_TOKEN_TTL_SECONDS = 600.0



def validate_sabayflix_base(raw: str) -> str:
    value = (raw or DEFAULT_API_BASE).strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("SabayFlix API base must be HTTPS with a hostname")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("SabayFlix API base must not include credentials or query strings")
    if (parts.hostname.lower(), parts.path.rstrip("/")) not in ALLOWED_BASES:
        raise ValueError("SabayFlix API base is not in the allow-list")
    return value


def _is_jwt(token: Any) -> bool:
    return isinstance(token, str) and bool(_JWT_RE.match(token.strip()))


def _read_bounded(resp: requests.Response, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    try:
        if getattr(resp, "_content_consumed", False) and resp._content is not None:
            data = resp._content
            if len(data) > max_bytes:
                raise SabayFlixError("Response exceeded safety size limit")
            return data
        for chunk in resp.iter_content(chunk_size=16_384):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise SabayFlixError("Response exceeded safety size limit")
            chunks.append(chunk)
    finally:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    return b"".join(chunks)


def _parse_json(raw: bytes) -> Any:
    if not raw or len(raw) > MAX_RESPONSE_BYTES:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _extract_token(payload: Any, session: requests.Session, api_base: str) -> str | None:
    if isinstance(payload, dict):
        candidates = [payload]
        for key in ("data", "result", "user"):
            child = payload.get(key)
            if isinstance(child, dict):
                candidates.append(child)
        for item in candidates:
            for key in ("accessToken", "access_token", "token"):
                val = item.get(key)
                if _is_jwt(val):
                    return str(val).strip()

    expected_host = (urlsplit(api_base).hostname or "").lower()
    for name in ("accessToken", "access_token", "token"):
        for cookie in session.cookies:
            if cookie.name != name:
                continue
            c_dom = (cookie.domain or "").lstrip(".").lower()
            if expected_host and c_dom and expected_host != c_dom and not expected_host.endswith("." + c_dom):
                continue
            if _is_jwt(cookie.value):
                return str(cookie.value).strip()
    return None


def _extract_films_list(payload: Any) -> tuple[list[dict[str, Any]], int | None]:
    total: int | None = None
    raw: list[Any] | None = None
    if isinstance(payload, list):
        raw = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("total"), int) and not isinstance(payload.get("total"), bool):
            total = int(payload["total"])
        for key in ("data", "items", "results", "films", "movies"):
            cand = payload.get(key)
            if isinstance(cand, list):
                raw = cand
                break
            if isinstance(cand, dict):
                if total is None and isinstance(cand.get("total"), int) and not isinstance(cand.get("total"), bool):
                    total = int(cand["total"])
                for nk in ("data", "items", "results", "films", "movies"):
                    nested = cand.get(nk)
                    if isinstance(nested, list):
                        raw = nested
                        break
                if raw is not None:
                    break
    return [x for x in (raw or []) if isinstance(x, dict)], total


class SabayFlixClient:
    """Hardened HTTPS client for authorized SabayFlix account verification & catalogue sync."""

    def __init__(
        self,
        *,
        api_base: str = DEFAULT_API_BASE,
        timeout: int = TIMEOUT,
        session: requests.Session | None = None,
    ) -> None:
        self.api_base = validate_sabayflix_base(api_base)
        self.timeout = max(5, int(timeout))
        self._owns_session = session is None
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Origin": WEB_ORIGIN,
                "Referer": WEB_ORIGIN + "/auth/login",
                "X-Platform": "WEB",
                "User-Agent": "KhDiamond-SabayFlix-Bridge/1.0",
            }
        )

    def close(self) -> None:
        if self._owns_session:
            try:
                self.session.close()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> SabayFlixClient:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        url = self.api_base + path
        attempt = 0
        while True:
            try:
                resp = self.session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=self.timeout,
                    allow_redirects=False,
                    stream=True,
                )
            except requests.exceptions.SSLError as exc:
                raise SabayFlixError("TLS verification failed") from exc
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                if attempt >= MAX_RETRIES:
                    raise SabayFlixError(f"Network error ({type(exc).__name__})") from exc
                time.sleep(0.35 * (2**attempt))
                attempt += 1
                continue

            if resp.status_code in RETRYABLE_STATUS_CODES and attempt < MAX_RETRIES:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.35 * (2**attempt))
                attempt += 1
                continue

            raw = _read_bounded(resp)
            return int(resp.status_code), _parse_json(raw)

    def login(self, username: str, password: str) -> str:
        """Authenticate against ``POST /auth/login`` and return a JWT access token."""
        status, payload = self._request(
            "POST",
            "/auth/login",
            json_body={"username": username, "password": password, "override_session": False},
        )
        if status in (401, 403):
            raise SabayFlixAuthError("Invalid SabayFlix credentials", status=status)
        if status != 200:
            raise SabayFlixAuthError(f"SabayFlix login failed (HTTP {status})", status=status)
        token = _extract_token(payload, self.session, self.api_base)
        if not token:
            raise SabayFlixAuthError("SabayFlix login did not return a valid JWT token", status=status)
        return token

    def get_profile(self, token: str) -> dict[str, Any]:
        """Verify token health via ``GET /profile``."""
        status, payload = self._request(
            "GET",
            "/profile",
            headers={"Authorization": f"Bearer {token}", "X-Platform": "WEB"},
        )
        if status in (401, 403):
            raise SabayFlixAuthError("SabayFlix session expired or unauthorized", status=status)
        if status != 200 or not isinstance(payload, dict):
            raise SabayFlixError(f"Profile check failed (HTTP {status})", status=status)
        for key in ("data", "profile", "user", "result"):
            if isinstance(payload.get(key), dict):
                return payload[key]
        return payload

    def list_films(
        self,
        token: str,
        *,
        skip: int = 0,
        take: int = 20,
        search: str | None = None,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """Fetch one page of SabayFlix catalogue metadata via ``GET /films``."""
        params: dict[str, Any] = {"skip": max(0, int(skip)), "take": max(1, min(int(take), 100))}
        if search and search.strip():
            params["search"] = search.strip()
        status, payload = self._request(
            "GET",
            "/films",
            headers={"Authorization": f"Bearer {token}", "X-Platform": "WEB"},
            params=params,
        )
        if status in (401, 403):
            raise SabayFlixAuthError("SabayFlix token rejected on /films", status=status)
        if status != 200:
            raise SabayFlixError(f"SabayFlix /films failed (HTTP {status})", status=status)
        return _extract_films_list(payload)

    def get_film_detail(self, token: str, film_hash: str) -> dict[str, Any] | None:
        """Fetch detailed metadata for one film via ``GET /film?hash=...``."""
        if not film_hash or not film_hash.strip():
            return None
        status, payload = self._request(
            "GET",
            "/film",
            headers={"Authorization": f"Bearer {token}", "X-Platform": "WEB"},
            params={"hash": film_hash.strip()},
        )
        if status != 200 or not isinstance(payload, dict):
            return None
        for key in ("data", "film", "movie", "result"):
            if isinstance(payload.get(key), dict):
                return payload[key]
        return payload

    def get_stream_url(
        self,
        token: str,
        film_hash: str,
        *,
        media_type: str = "movie",
        season: int | None = None,
        episode: int | None = None,
    ) -> str:
        """Request an authorized playback stream URL via official ``GET /stream``."""
        if not film_hash or not film_hash.strip():
            raise SabayFlixError("Missing SabayFlix film hash")
        params: dict[str, Any] = {
            "film_hash": film_hash.strip(),
            "type": "series" if media_type == "series" else "movie",
        }
        if params["type"] == "series":
            params["season"] = max(1, int(season or 1))
            params["episode"] = max(1, int(episode or 1))
        status, payload = self._request(
            "GET",
            "/stream",
            headers={"Authorization": f"Bearer {token}", "X-Platform": "WEB"},
            params=params,
        )
        if status == 401:
            raise SabayFlixAuthError("SabayFlix session expired or unauthorized", status=status)
        if status in (400, 402, 403, 404):
            raise SabayFlixEntitlementError(
                f"SabayFlix account is not entitled to stream this title (HTTP {status})",
                status=status,
            )
        if status != 200 or not isinstance(payload, dict):
            raise SabayFlixError(f"SabayFlix /stream failed (HTTP {status})", status=status)
        cand = payload.get("url")
        if not cand and isinstance(payload.get("data"), dict):
            cand = payload["data"].get("url")
        if not isinstance(cand, str) or not cand.strip().startswith("https://"):
            raise SabayFlixEntitlementError("SabayFlix did not return an authorized HTTPS stream URL")
        return cand.strip()

    def sync_all_films(
        self,
        token: str,
        *,
        max_pages: int = 45,
        page_size: int = 25,
        max_movies: int = 1000,
    ) -> list[dict[str, Any]]:
        """Paginate ``GET /films`` cleanly up to ``max_pages`` / ``max_movies``."""
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        skip = 0
        for _ in range(max(1, min(max_pages, 60))):
            if len(results) >= max_movies:
                break
            page_items, api_total = self.list_films(token, skip=skip, take=page_size)
            if not page_items:
                break
            for raw in page_items:
                if len(results) >= max_movies:
                    break
                ident = str(
                    raw.get("hash")
                    or raw.get("film_hash")
                    or raw.get("id")
                    or raw.get("slug")
                    or raw.get("title")
                    or ""
                ).strip()
                if ident and ident in seen:
                    continue
                if ident:
                    seen.add(ident)
                results.append(raw)
            if len(page_items) < page_size:
                break
            if api_total is not None and len(results) >= api_total:
                break
            skip += len(page_items)
        return results


def sabayflix_login_verify(username: str, password: str, *, timeout: int = 20) -> bool:
    """Verify SabayFlix credentials against ``POST /auth/login`` + ``GET /profile``."""
    try:
        with SabayFlixClient(timeout=timeout) as client:
            token = client.login(username, password)
            client.get_profile(token)
            return True
    except Exception:  # noqa: BLE001
        return False


def _first_str(d: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _abs_image_url(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    if s.startswith("//"):
        return "https:" + s
    if s.startswith("/"):
        return urljoin(WEB_ORIGIN + "/", s)
    if s.startswith(("http://", "https://")):
        return s
    if s.startswith(("images/", "categories/", "posters/", "covers/")):
        return f"https://cdn-sg.sf-api.net/{s.lstrip('/')}"
    return None


def _extract_year(raw: dict[str, Any]) -> int | None:
    for k in ("release_year", "year", "release_date", "releaseDate"):
        v = raw.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and 1900 <= v <= 2199:
            return v
        if isinstance(v, str):
            m = _YEAR_RE.search(v)
            if m:
                return int(m.group(1))
    return None


def _extract_runtime(raw: dict[str, Any]) -> int | None:
    for k in ("runtime_minutes", "runtime", "duration", "movie_duration"):
        v = raw.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return int(round(v))
        if isinstance(v, str):
            m = _NUM_RE.search(v)
            if m:
                val = float(m.group(0))
                if val > 0:
                    return int(round(val))
    return None


def _extract_rating(raw: dict[str, Any]) -> float | None:
    for k in ("imdb_rating", "rating", "vote_average", "score", "tmdb_rating"):
        v = raw.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < float(v) <= 10:
            return round(float(v), 1)
        if isinstance(v, str):
            m = _NUM_RE.search(v)
            if m:
                val = float(m.group(0))
                if 0 < val <= 10:
                    return round(val, 1)
    return None


def _format_bilingual_genre(label: str) -> str:
    cleaned = label.strip()
    if "||" not in cleaned:
        return cleaned
    parts = [p.strip() for p in cleaned.split("||") if p.strip()]
    if len(parts) >= 2:
        # Put Khmer first when available so genre pills read naturally alongside KhDiamond genres
        if _KHMER_RE.search(parts[1]) and not _KHMER_RE.search(parts[0]):
            return f"{parts[1]} · {parts[0]}"
        return f"{parts[0]} · {parts[1]}"
    return parts[0] if parts else ""


def _extract_genres(raw: dict[str, Any]) -> list[str]:
    out: list[str] = []

    def _collect(val: Any) -> None:
        if not val:
            return
        if isinstance(val, str):
            if "||" in val:
                formatted = _format_bilingual_genre(val)
                if formatted:
                    out.append(formatted)
            else:
                out.extend(p.strip() for p in re.split(r"[,/|;]", val) if p.strip())
        elif isinstance(val, dict):
            name = _first_str(val, ("name", "title", "label", "genre"))
            if name:
                _collect(name)
        elif isinstance(val, list):
            for item in val:
                _collect(item)

    for key in ("inCategory", "movie_genre", "genres", "genre", "categories"):
        _collect(raw.get(key))

    # Drop generic container label 'TV Series' when the item is already typed as TV_SERIES
    filtered = [
        g
        for g in dict.fromkeys(out)
        if g and g.lower() not in ("tv series", "រឿងភាគ · tv series", "tv series · រឿងភាគ")
    ]
    return filtered or list(dict.fromkeys(out))


def _extract_cast(raw: dict[str, Any]) -> list[dict[str, str | None]]:
    actors_raw = raw.get("haveFilmActors") or raw.get("actors") or raw.get("cast")
    if not isinstance(actors_raw, list):
        return []
    cast: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for entry in actors_raw:
        if not isinstance(entry, dict):
            continue
        actor_obj = entry.get("hasActor") if isinstance(entry.get("hasActor"), dict) else entry
        name = _first_str(actor_obj, ("name", "full_name", "actor_name"))
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        cast.append(
            {
                "name": name,
                "profile_url": _abs_image_url(
                    _first_str(actor_obj, ("image_url", "profile_url", "avatar"))
                ),
            }
        )
    return cast


def normalize_sabayflix_film(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Convert a raw SabayFlix ``/films`` or ``/film`` JSON dict into normalized media fields."""
    if not isinstance(raw, dict):
        return None
    title = _first_str(raw, ("title", "film_title", "movie_title", "name", "display_title"))
    khmer_title = _first_str(raw, ("khmer_title", "title_khmer", "title_kh", "name_kh"))
    english_title = _first_str(raw, ("english_title", "title_english", "title_en", "name_en"))
    if not title:
        title = khmer_title or english_title
    if not title:
        return None

    if not khmer_title and _KHMER_RE.search(title):
        khmer_title = title
    elif not english_title and not _KHMER_RE.search(title):
        english_title = title

    source_id = _first_str(raw, ("hash", "film_hash", "slug", "uuid", "id", "film_id"))
    if not source_id:
        raw_id = raw.get("id")
        if raw_id is not None:
            source_id = str(raw_id).strip()
    if not source_id:
        source_id = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "sf-item"

    explicit_type = str(raw.get("type") or raw.get("content_type") or "").strip().lower()
    season_cnt = 0
    if isinstance(raw.get("_count"), dict):
        try:
            season_cnt = int(raw["_count"].get("haveSeasons") or 0)
        except (TypeError, ValueError):
            season_cnt = 0
    has_seasons_list = isinstance(raw.get("haveSeasons"), list) and len(raw["haveSeasons"]) > 0
    cat_name = ""
    if isinstance(raw.get("inCategory"), dict):
        cat_name = str(raw["inCategory"].get("name") or "").lower()
    elif isinstance(raw.get("category"), str):
        cat_name = str(raw.get("category") or "").lower()

    is_series = (
        bool(raw.get("is_series"))
        or season_cnt > 0
        or has_seasons_list
        or "tv series" in cat_name
        or "រឿងភាគ" in cat_name
        or explicit_type in ("series", "tv_series", "tvshow", "tv_show", "show", "episode")
    )
    content_type = ContentType.TV_SERIES if is_series else ContentType.MOVIE

    canonical_url = _first_str(raw, ("page_url", "canonical_url", "url"))
    if not canonical_url or not canonical_url.startswith("https://"):
        kind_seg = "series" if is_series else "film"
        canonical_url = f"{WEB_ORIGIN}/{kind_seg}/{source_id}"

    poster_url = _abs_image_url(
        _first_str(
            raw,
            ("poster_url", "poster", "posterUrl", "image", "image_url", "thumbnail", "thumbnail_url", "cover"),
        )
    )
    backdrop_url = _abs_image_url(
        _first_str(
            raw,
            ("backdrop_url", "backdrop", "cover_url", "banner_url", "banner", "cover_image", "background_image"),
        )
    )
    synopsis = _first_str(raw, ("description", "synopsis", "overview", "plot", "summary"))
    synopsis_khmer = synopsis if (synopsis and _KHMER_RE.search(synopsis)) else None
    synopsis_english = synopsis if (synopsis and not synopsis_khmer) else None

    sub_raw = _first_str(raw, ("subscription",))
    subscription = sub_raw.lower() if sub_raw else None
    rents_by = raw.get("rentsBy")
    is_rented = bool(raw.get("rental_end")) or (isinstance(rents_by, list) and len(rents_by) > 0)

    return {
        "source_site": "sabayflix",
        "source_id": source_id,
        "canonical_url": canonical_url,
        "content_type": content_type,
        "title_khmer": khmer_title,
        "title_english": english_title or (title if not khmer_title else None),
        "title_original": _first_str(raw, ("original_title", "original_name")),
        "synopsis_khmer": synopsis_khmer,
        "synopsis_english": synopsis_english,
        "year": _extract_year(raw),
        "runtime_minutes": _extract_runtime(raw),
        "imdb_rating": _extract_rating(raw),
        "age_rating": _first_str(raw, ("age_rating", "content_rating")),
        "poster_url": poster_url,
        "backdrop_url": backdrop_url,
        "genres": _extract_genres(raw),
        "cast": _extract_cast(raw),
        "subscription": subscription,
        "is_rented": is_rented,
    }


def _extract_m3u8_from_player_html(html: str) -> str | None:
    import base64

    for b64_cand in re.findall(r"['\"]([A-Za-z0-9+/=]{60,})['\"]", html or ""):
        try:
            decoded = base64.b64decode(b64_cand).decode("utf-8", errors="ignore").strip()
            if ".m3u8" in decoded and decoded.startswith("https://"):
                return decoded
        except Exception:  # noqa: BLE001
            continue
    direct = re.findall(r"https://[^\s\"'<>]+\.m3u8[^\s\"'<>]*", html or "")
    return direct[0] if direct else None


def resolve_sabayflix_episode(
    username: str,
    password: str,
    *,
    film_hash: str,
    is_series: bool = False,
    season_number: int | None = None,
    episode_number: int | None = None,
    quality: str = "auto",
    timeout: int = 25,
    cache_key: str | None = None,
    api_base: str = DEFAULT_API_BASE,
) -> dict[str, Any]:
    """Resolve an authorized SabayFlix HLS master + variant playlist into segment descriptors.

    Uses only the official authenticated ``GET /stream`` contract and fails closed
    with ``AuthenticationError`` / ``EntitlementDeniedError`` on 401/403.
    """
    from khdiamon.network import (
        AuthenticationError,
        EntitlementDeniedError,
        UnsupportedPlaylistError,
        _media_segments,
        _parse_master,
        _parse_playlist_timing,
        _pick_variant,
    )
    from khdiamon.security import is_safe_http_url

    eff_key = cache_key or f"sf:{username.strip().casefold()}"
    now = time.monotonic()

    with SabayFlixClient(api_base=api_base, timeout=timeout) as client:
        cached = _SF_TOKEN_CACHE.get(eff_key)
        token = cached[0] if (cached and (now - cached[1]) < _SF_TOKEN_TTL_SECONDS) else None

        stream_target: str | None = None
        for attempt in range(2):
            if not token:
                try:
                    token = client.login(username, password)
                    _SF_TOKEN_CACHE[eff_key] = (token, time.monotonic())
                except SabayFlixAuthError as exc:
                    _SF_TOKEN_CACHE.pop(eff_key, None)
                    raise AuthenticationError(str(exc)) from exc
                except SabayFlixError as exc:
                    raise RuntimeError(str(exc)) from exc

            try:
                stream_target = client.get_stream_url(
                    token,
                    film_hash,
                    media_type="series" if is_series else "movie",
                    season=season_number,
                    episode=episode_number,
                )
                break
            except SabayFlixAuthError as exc:
                _SF_TOKEN_CACHE.pop(eff_key, None)
                token = None
                if attempt == 1:
                    raise AuthenticationError(str(exc)) from exc
            except SabayFlixEntitlementError as exc:
                raise EntitlementDeniedError(str(exc)) from exc

        if not stream_target or not is_safe_http_url(stream_target):
            raise EntitlementDeniedError("SabayFlix did not return a valid stream URL")

        stream_headers = {
            "Referer": WEB_ORIGIN + "/",
            "Origin": WEB_ORIGIN,
            "Accept": "*/*",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
            ),
        }

        resp = client.session.get(stream_target, headers=stream_headers, timeout=timeout)
        if resp.status_code == 401:
            raise AuthenticationError("SabayFlix stream token expired (HTTP 401)")
        if resp.status_code == 403:
            raise EntitlementDeniedError("SabayFlix stream access denied (HTTP 403)")
        if resp.status_code != 200:
            raise RuntimeError(f"SabayFlix stream manifest HTTP {resp.status_code}")

        body_text = resp.text or ""
        master_url = stream_target

        # If /stream returned an HTML player wrapper (player.sf-api.net), extract the embedded .m3u8
        if not body_text.lstrip().startswith("#EXTM3U"):
            extracted = _extract_m3u8_from_player_html(body_text)
            if not extracted or not is_safe_http_url(extracted):
                raise UnsupportedPlaylistError("SabayFlix response did not contain an HLS manifest")
            master_url = extracted
            m_resp = client.session.get(master_url, headers=stream_headers, timeout=timeout)
            if m_resp.status_code != 200 or not (m_resp.text or "").lstrip().startswith("#EXTM3U"):
                raise RuntimeError(f"SabayFlix HLS master HTTP {m_resp.status_code}")
            body_text = m_resp.text

        master_base = master_url.rsplit("/", 1)[0] + "/"
        variants = _parse_master(body_text, master_base)
        avail_qualities: list[str] = []

        if variants:
            avail_qualities = [
                v[1] for v in sorted(variants, key=lambda x: x[0], reverse=True) if v[1] and v[1] != "?"
            ]
            picked = _pick_variant(variants, quality)
            if picked is None:
                raise RuntimeError("No playable HLS variant in SabayFlix master playlist")
            bandwidth, resolved_res, variant_url = picked
            if not is_safe_http_url(variant_url):
                raise UnsupportedPlaylistError("Unsafe HLS variant URL")
            v_resp = client.session.get(variant_url, headers=stream_headers, timeout=timeout)
            if v_resp.status_code != 200:
                raise RuntimeError(f"SabayFlix HLS variant HTTP {v_resp.status_code}")
            media_text = v_resp.text or ""
            media_base = variant_url.rsplit("/", 1)[0] + "/"
        else:
            # Single-rendition media playlist
            media_text = body_text
            media_base = master_base
            bandwidth = 0
            resolved_res = quality or "HD"

        segments, duration = _media_segments(media_text, media_base)
        if not segments:
            raise RuntimeError("SabayFlix HLS playlist contained 0 segments")
        seg_durations, discontinuities = _parse_playlist_timing(media_text, media_base)

        return {
            "post": film_hash,
            "quality": resolved_res,
            "available_qualities": avail_qualities,
            "master_variants": list(variants),
            "bandwidth": bandwidth,
            "segments": segments,
            "segment_durations": seg_durations if len(seg_durations) == len(segments) else [],
            "discontinuities": sorted(discontinuities),
            "duration_seconds": duration,
            "embed_referer": WEB_ORIGIN + "/",
            "origin": WEB_ORIGIN,
        }
