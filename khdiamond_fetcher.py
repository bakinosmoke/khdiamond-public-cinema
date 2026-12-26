#!/usr/bin/env python3
"""
KhDiamond Metadata Fetcher (vNext Repaired Edition)
===================================================

Fetch public metadata from one KhDiamond movie, TV-show, or episode detail page.
This tool does NOT log in, access private accounts, resolve video streams,
or download movie/episode video files. It only fetches page metadata and
optionally poster/backdrop/gallery images.

Supports:
    python khdiamond_fetcher.py "https://khdiamond.net/movies/example/"
    python khdiamond_fetcher.py "https://khdiamond.net/tvshows/example/"
    python khdiamond_fetcher.py URL --output ./KhDiamond_Metadata
    python khdiamond_fetcher.py URL --no-images
    python khdiamond_fetcher.py URL --save-html ./debug_snapshot.html --debug
    python khdiamond_fetcher.py --from-html ./saved.html --url "https://khdiamond.net/movies/example/"
    python khdiamond_fetcher.py --self-test
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict

# Ensure local src/ is importable when invoked directly as a standalone script
_HERE = Path(__file__).resolve().parent
_CANDIDATE_SRC = [
    _HERE / "src",
    _HERE / "khdiamond-vnext" / "src",
]
for _p in _CANDIDATE_SRC:
    if (_p / "khdiamon").is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from khdiamon.providers.khdiamond.client import (  # noqa: E402
    TIMEOUT_SECONDS,
    FetchError,
    clean_filename,
    detect_content_type,
    download_image,
    extension_from_url,
    fetch_html,
    normalize_url,
    parse_page,
    run_self_test,
    save_result,
)
from khdiamon.providers.khdiamond.movie_parser import (  # noqa: E402
    extract_genres_and_countries,
    extract_images,
    extract_people,
    extract_rating_fields,
    extract_release_date,
    extract_runtime,
    extract_synopsis,
    extract_title_variants,
    first_meta,
    parse_json_ld,
    select_jsonld,
    utc_now,
)
from khdiamon.providers.khdiamond.selectors import (  # noqa: E402
    SITE_HOST,
    USER_AGENT,
    extract_synopsis_from_dom as node_text_after_heading,
    redact_html_for_debug,
    safe_public_http_url,
    text_of,
)
from khdiamon.providers.khdiamond.series_parser import (  # noqa: E402
    parse_episode_text_lines,
)


def print_summary(data: Dict[str, Any], json_path: Path) -> None:
    content = data.get("content") or {}
    titles = content.get("titles") or {}
    synopsis = content.get("synopsis") or {}
    artwork = content.get("artwork") or {}
    rating = content.get("rating") or {}

    print("\n========== KhDiamond Metadata ==========")
    print(f"Type:         {content.get('type') or 'Unknown'}")
    print(f"Khmer title:  {titles.get('khmer') or 'Not found'}")
    print(f"English:      {titles.get('english') or 'Not found'}")
    print(f"Original:     {titles.get('original') or 'Not found'}")
    print(f"Release:      {content.get('release_date') or 'Not found'}")

    runtime = content.get("runtime_minutes")
    print(f"Runtime:      {runtime if runtime else 'Not found'} minutes")
    print(f"KhDiamond:    {rating.get('site_rating') or 'N/A'} ({rating.get('site_vote_count') or 0} votes)")
    print(f"IMDb:         {rating.get('imdb_rating') or 'N/A'} ({rating.get('imdb_vote_count') or 0} votes)")
    print(f"TMDb:         {rating.get('tmdb_rating') or 'N/A'} ({rating.get('tmdb_vote_count') or 0} votes)")
    print(f"Poster:       {artwork.get('poster_url') or 'Not found'}")

    print("\n========== MOVIE DESCRIPTION ==========")
    print("Khmer / Page:")
    print(synopsis.get("khmer_or_page") or "Not available")

    print("\nEnglish / Structured:")
    print(synopsis.get("structured_description") or "Not available")
    print("=======================================")

    if data.get("series"):
        series = data["series"]
        print(f"\nSeasons:      {series.get('season_count', 0)}")
        print(f"Episodes:     {series.get('episode_count', 0)}")

    print(f"\nSaved JSON:   {json_path.resolve()}")
    print("========================================\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch Movie or TV Series metadata and artwork from KhDiamond."
    )
    parser.add_argument("url", nargs="?", help="Public KhDiamond movie or TV-show detail URL")
    parser.add_argument("--url", dest="url_flag", default=None, help="Explicit page URL when using --from-html")
    parser.add_argument("--output", default="KhDiamond_Metadata", help="Output directory")
    parser.add_argument("--no-images", action="store_true", help="Save image URLs but do not download images")
    parser.add_argument("--timeout", type=int, default=TIMEOUT_SECONDS, help="HTTP timeout in seconds")
    parser.add_argument("--from-html", dest="from_html", default=None, help="Parse a local HTML snapshot file")
    parser.add_argument("--save-html", dest="save_html", default=None, help="Save a sanitized HTML snapshot")
    parser.add_argument("--debug", action="store_true", help="Include parser diagnostics in output")
    parser.add_argument("--self-test", action="store_true", help="Run offline parser tests without network")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    target_url = args.url or args.url_flag
    if not target_url and not args.from_html:
        parser.error("Provide a KhDiamond detail URL, --from-html FILE, or use --self-test.")

    try:
        if args.from_html:
            html_file = Path(args.from_html)
            if not html_file.is_file():
                raise FetchError(f"HTML file not found: {html_file}")
            html = html_file.read_text(encoding="utf-8")
            final_url = normalize_url(target_url or "https://khdiamond.net/movies/offline-snapshot/")
        else:
            print(f"[INFO] Fetching: {target_url}")
            html, final_url = fetch_html(target_url, timeout=max(5, min(args.timeout, 120)))

        if args.save_html:
            snap_path = Path(args.save_html)
            snap_path.parent.mkdir(parents=True, exist_ok=True)
            snap_path.write_text(redact_html_for_debug(html), encoding="utf-8")
            if args.debug:
                print(f"[DEBUG] Saved sanitized HTML snapshot to {snap_path.resolve()}")

        data = parse_page(html, final_url)
        if args.debug:
            data["debug"] = {
                "html_bytes": len(html.encode("utf-8")),
                "final_url": final_url,
                "synopsis_found": bool(
                    (data.get("content", {}).get("synopsis") or {}).get("khmer_or_page")
                ),
            }

        if data["content"]["type"] == "UNKNOWN":
            print("[WARN] Could not confidently identify Movie vs TV Series.", file=sys.stderr)
        if not data["content"]["titles"].get("khmer") and not data["content"]["titles"].get("english"):
            raise FetchError("The page was fetched, but no usable title was found.")

        output_path = save_result(
            data,
            Path(args.output),
            download_artwork=not args.no_images,
        )
        print_summary(data, output_path)
        return 0

    except (FetchError, OSError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
