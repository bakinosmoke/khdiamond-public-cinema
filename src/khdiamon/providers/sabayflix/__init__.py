"""SabayFlix provider package for KhDiamond Multi-Platform Cinema."""

from khdiamon.providers.sabayflix.client import (
    DEFAULT_API_BASE,
    SabayFlixAuthError,
    SabayFlixClient,
    SabayFlixEntitlementError,
    SabayFlixError,
    normalize_sabayflix_film,
    resolve_sabayflix_episode,
    sabayflix_login_verify,
)

__all__ = [
    "DEFAULT_API_BASE",
    "SabayFlixAuthError",
    "SabayFlixClient",
    "SabayFlixEntitlementError",
    "SabayFlixError",
    "normalize_sabayflix_film",
    "resolve_sabayflix_episode",
    "sabayflix_login_verify",
]
