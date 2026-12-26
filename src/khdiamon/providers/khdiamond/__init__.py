"""KhDiamond metadata provider package."""

from khdiamon.providers.khdiamond.client import (
    FetchError,
    KhDiamondMetadataClient,
    clean_filename,
    detect_content_type,
    download_image,
    fetch_html,
    normalize_url,
    parse_page,
    run_self_test,
    save_result,
)
from khdiamon.providers.khdiamond.episode_parser import parse_episode_page
from khdiamon.providers.khdiamond.movie_parser import parse_movie_page
from khdiamon.providers.khdiamond.series_parser import parse_series_page

__all__ = [
    "FetchError",
    "KhDiamondMetadataClient",
    "clean_filename",
    "detect_content_type",
    "download_image",
    "fetch_html",
    "normalize_url",
    "parse_episode_page",
    "parse_movie_page",
    "parse_page",
    "parse_series_page",
    "run_self_test",
    "save_result",
]
