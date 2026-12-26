"""Credential-hygiene helpers.

These functions improve *access* hygiene only.  They do not encrypt anything:
credentials remain plaintext on disk unless an encrypted vault is added in a
future release.  ``os.chmod`` is best-effort because shared storage (notably
Android's ``/sdcard`` FUSE mount) may accept the call without enforcing it.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tempfile
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def mask_email(value: str) -> str:
    """Return a display-only identifier that never reveals the full account."""
    value = (value or "").strip()
    if not value:
        return ""
    if "@" in value:
        local, domain = value.split("@", 1)
        return f"{local[:2]}***@{domain}" if local else f"***@{domain}"
    return value[:2] + "***"


def secure_permissions(path: str | Path, mode: int = 0o600) -> bool:
    """Best-effort chmod.  Returns False when the filesystem refuses it.

    Callers must treat False as "not enforced on this filesystem" and must not
    assume the file is protected.  This is not encryption.
    """
    try:
        os.chmod(path, mode)
        return True
    except (OSError, NotImplementedError):
        return False


def atomic_write_text(
    path: str | Path,
    content: str,
    mode: int = 0o600,
    encoding: str = "utf-8",
) -> None:
    """Atomically replace a text file without following a predictable temp path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    temp_path = Path(temp_name)
    try:
        try:
            os.fchmod(fd, mode)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "w", encoding=encoding, newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
        secure_permissions(target, mode)
        # Persist the directory entry where the platform permits it.
        try:
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise



_SENSITIVE_QUERY_KEYS = {
    "token", "access_token", "auth", "authorization", "signature", "sig",
    "key", "api_key", "apikey", "client_secret", "secret", "jwt", "session",
    "password", "passwd", "pwd", "nonce", "streamtoken", "x-stream-token",
    "hdnts", "policy",
}
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\'\"<>]+", re.IGNORECASE)
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|access_token|authorization|token|signature|sig|api[_-]?key|client[_-]?secret|secret|jwt|session|nonce|x-stream-token)\b(\s*[=:]\s*)([^\s,;&]+)"
)


def safe_error_text(value: object, limit: int = 500) -> str:
    """Remove common URL credentials/tokens before storing errors in queue state.

    This is a defensive log-hygiene filter, not a general-purpose secret
    detector. Callers must still avoid logging credentials or raw request
    objects directly.
    """
    message = str(value or "")

    def scrub_url(match: re.Match[str]) -> str:
        raw = match.group(0)
        try:
            parts = urlsplit(raw)
            host = parts.hostname or ""
            if parts.port is not None:
                host = f"{host}:{parts.port}"
            query = [
                (key, "[REDACTED]" if key.casefold() in _SENSITIVE_QUERY_KEYS else item)
                for key, item in parse_qsl(parts.query, keep_blank_values=True)
            ]
            return urlunsplit((parts.scheme, host, parts.path, urlencode(query), ""))
        except ValueError:
            return "[URL REDACTED]"

    message = _URL_IN_TEXT_RE.sub(scrub_url, message)
    message = _SECRET_ASSIGNMENT_RE.sub(r"\1\2[REDACTED]", message)
    return message[:max(0, limit)]


def redact(text: str, secrets: Iterable[str]) -> str:
    """Replace known secrets (length >= 3) with ``***`` in log/report text."""
    cleaned = str(text)
    for secret in sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True):
        cleaned = cleaned.replace(secret, "***")
    return cleaned


def is_safe_http_url(value: str | None) -> bool:
    """Check that a remote media URL is an ordinary, non-local HTTP(S) URL.

    Media URLs are taken from site HTML and HLS manifests, so they are not
    trusted input.  This rejects non-HTTP schemes, URL userinfo, malformed
    ports, whitespace/control characters, localhost-style names and literal
    non-public IP addresses.  Hostname DNS resolution is deliberately not
    performed here; callers must not treat this helper as complete protection
    against DNS rebinding or a compromised public CDN.
    """
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ch == "\\" for ch in value):
        return False
    try:
        parts = urlsplit(value)
        # Accessing .port validates malformed and out-of-range port values.
        _ = parts.port
        host = parts.hostname
    except ValueError:
        return False
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not parts.netloc
        or not host
        or parts.username is not None
        or parts.password is not None
    ):
        return False

    host = host.rstrip(".").lower()
    if "%" in host:
        return False
    if (
        not host
        or host == "localhost"
        or host.endswith((".localhost", ".local", ".internal", ".home"))
    ):
        return False
    # Some HTTP stacks accept legacy integer, shortened and octal/hex IPv4
    # spellings (for example 2130706433 or 127.1) that ipaddress rejects but
    # that can still resolve to loopback/private destinations. Reject these
    # ambiguous numeric forms instead of treating them as public DNS names.
    labels = host.split(".")
    numeric_address_form = (
        bool(re.fullmatch(r"[0-9.]+", host))
        or (len(labels) > 1 and all(
            re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label, re.IGNORECASE)
            for label in labels
        ))
        or bool(re.fullmatch(r"0x[0-9a-f]+", host, re.IGNORECASE))
    )
    if numeric_address_form:
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return address.is_global
