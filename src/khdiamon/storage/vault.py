"""EncryptedVault — AES-256-GCM authenticated encryption at rest for credentials & cookies.

Secrets (passwords and session cookies) are never stored in SQLite tables.
SQLite stores only opaque reference keys (``vault_ref`` and ``vault_key_ref``)
pointing into this encrypted vault file.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from khdiamon.core.models import utc_now

VAULT_SCHEMA_VERSION = 1


class VaultError(RuntimeError):
    """Raised when the encrypted vault cannot be unlocked or an entry fails authentication."""


def _restrict_file_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _restrict_dir_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


class EncryptedVault:
    """AES-256-GCM encrypted secret store with Scrypt key derivation and atomic writes."""

    def __init__(
        self,
        vault_path: Path | str,
        *,
        passphrase: str | None = None,
        key_file: Path | str | None = None,
    ):
        self.vault_path = Path(vault_path)
        self.vault_dir = self.vault_path.parent
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        _restrict_dir_permissions(self.vault_dir)

        self.key_file = (
            Path(key_file)
            if key_file is not None
            else (self.vault_dir / ".vault_master.key")
        )
        self._passphrase = passphrase or os.environ.get("KHDIAMON_VAULT_PASSPHRASE")

    def __repr__(self) -> str:
        return f"<EncryptedVault path={str(self.vault_path)!r}>"

    def _get_or_create_master_secret(self) -> bytes:
        if self._passphrase:
            return self._passphrase.encode("utf-8")
        if self.key_file.is_file():
            raw = self.key_file.read_bytes()
            if len(raw) == 32:
                return raw
            stripped = raw.strip()
            if len(stripped) >= 32:
                return stripped
        secret_bytes = secrets.token_hex(32).encode("ascii")
        tmp = self.key_file.with_suffix(".key.tmp")
        tmp.write_bytes(secret_bytes)
        _restrict_file_permissions(tmp)
        os.replace(tmp, self.key_file)
        _restrict_file_permissions(self.key_file)
        return secret_bytes

    def _derive_key(self, salt: bytes) -> bytes:
        master = self._get_or_create_master_secret()
        kdf = Scrypt(salt=salt, length=32, n=2**14, r=8, p=1)
        return kdf.derive(master)

    def _load_envelope(self) -> dict[str, Any]:
        if not self.vault_path.is_file():
            salt = secrets.token_bytes(16)
            return {
                "schema_version": VAULT_SCHEMA_VERSION,
                "cipher": "AES-256-GCM",
                "kdf": "scrypt-n16384-r8-p1",
                "salt_b64": base64.b64encode(salt).decode("ascii"),
                "updated_at": utc_now(),
                "entries": {},
            }
        try:
            data = json.loads(self.vault_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "salt_b64" not in data or "entries" not in data:
                raise VaultError("Vault file is malformed.")
            return data
        except json.JSONDecodeError as exc:
            raise VaultError("Vault file is not valid JSON.") from exc

    def _save_envelope(self, envelope: dict[str, Any]) -> None:
        envelope["updated_at"] = utc_now()
        tmp = self.vault_path.with_suffix(self.vault_path.suffix + ".tmp")
        serialized = json.dumps(envelope, indent=2, sort_keys=True)
        tmp.write_text(serialized, encoding="utf-8")
        _restrict_file_permissions(tmp)
        os.replace(tmp, self.vault_path)
        _restrict_file_permissions(self.vault_path)

    def put_secret(self, ref: str, kind: str, payload: dict[str, Any]) -> str:
        """Encrypt and persist a secret dictionary under ``ref`` with authenticated AAD."""
        ref = (ref or "").strip()
        if not ref:
            raise VaultError("Vault reference key cannot be empty.")

        envelope = self._load_envelope()
        salt = base64.b64decode(envelope["salt_b64"])
        key = self._derive_key(salt)
        aesgcm = AESGCM(key)
        nonce = secrets.token_bytes(12)
        aad = f"{VAULT_SCHEMA_VERSION}:{kind}:{ref}".encode()
        plaintext = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ciphertext = aesgcm.encrypt(nonce, plaintext, aad)

        envelope["entries"][ref] = {
            "kind": kind,
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
            "updated_at": utc_now(),
        }
        self._save_envelope(envelope)
        return ref

    def get_secret(self, ref: str, expected_kind: str | None = None) -> dict[str, Any] | None:
        """Decrypt and authenticate the secret stored at ``ref``."""
        ref = (ref or "").strip()
        if not ref or not self.vault_path.is_file():
            return None

        envelope = self._load_envelope()
        record = envelope.get("entries", {}).get(ref)
        if not isinstance(record, dict):
            return None

        kind = str(record.get("kind") or "")
        if expected_kind and kind != expected_kind:
            raise VaultError(f"Vault entry kind mismatch for {ref!r}: expected {expected_kind!r}")

        salt = base64.b64decode(envelope["salt_b64"])
        key = self._derive_key(salt)
        aesgcm = AESGCM(key)
        nonce = base64.b64decode(record["nonce_b64"])
        ciphertext = base64.b64decode(record["ciphertext_b64"])
        aad = f"{VAULT_SCHEMA_VERSION}:{kind}:{ref}".encode()
        try:
            plaintext = aesgcm.decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise VaultError(
                f"Vault authentication failed for entry {ref!r} (wrong key or tampered ciphertext)."
            ) from exc

        return json.loads(plaintext.decode("utf-8"))

    def store_credentials(self, vault_ref: str, email: str, password: str) -> str:
        if not email or not password:
            raise VaultError("Email and password are required to store credentials.")
        return self.put_secret(
            vault_ref,
            "credentials",
            {"email": email.strip(), "password": password},
        )

    def store_credentials_batch(
        self, items: list[tuple[str, str, str]]
    ) -> int:
        """Encrypt and persist many ``(vault_ref, email, password)`` entries in one Scrypt + atomic write."""
        if not items:
            return 0
        envelope = self._load_envelope()
        salt = base64.b64decode(envelope["salt_b64"])
        key = self._derive_key(salt)
        aesgcm = AESGCM(key)
        now = utc_now()
        stored = 0
        for vault_ref, email, password in items:
            ref = (vault_ref or "").strip()
            clean_email = (email or "").strip()
            if not ref or not clean_email or not password:
                continue
            nonce = secrets.token_bytes(12)
            aad = f"{VAULT_SCHEMA_VERSION}:credentials:{ref}".encode("utf-8")
            plaintext = json.dumps(
                {"email": clean_email, "password": password},
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
            ciphertext = aesgcm.encrypt(nonce, plaintext, aad)
            envelope["entries"][ref] = {
                "kind": "credentials",
                "nonce_b64": base64.b64encode(nonce).decode("ascii"),
                "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
                "updated_at": now,
            }
            stored += 1
        if stored:
            self._save_envelope(envelope)
        return stored

    def get_credentials(self, vault_ref: str) -> tuple[str, str] | None:
        data = self.get_secret(vault_ref, expected_kind="credentials")
        if not data:
            return None
        email = str(data.get("email") or "")
        password = str(data.get("password") or "")
        if not email or not password:
            return None
        return email, password

    def store_cookies(self, vault_key_ref: str, cookies: dict[str, str]) -> str:
        clean_cookies = {str(k): str(v) for k, v in (cookies or {}).items() if k and v is not None}
        return self.put_secret(
            vault_key_ref,
            "session_cookies",
            {"cookies": clean_cookies},
        )

    def get_cookies(self, vault_key_ref: str) -> dict[str, str] | None:
        data = self.get_secret(vault_key_ref, expected_kind="session_cookies")
        if not data:
            return None
        cookies = data.get("cookies")
        if not isinstance(cookies, dict):
            return None
        return {str(k): str(v) for k, v in cookies.items()}

    def delete_entry(self, ref: str) -> bool:
        if not self.vault_path.is_file():
            return False
        envelope = self._load_envelope()
        entries = envelope.get("entries", {})
        if ref not in entries:
            return False
        del entries[ref]
        self._save_envelope(envelope)
        return True

    def has_entry(self, ref: str) -> bool:
        if not ref or not self.vault_path.is_file():
            return False
        envelope = self._load_envelope()
        return ref in envelope.get("entries", {})

    def list_refs(self, kind: str | None = None) -> list[str]:
        if not self.vault_path.is_file():
            return []
        envelope = self._load_envelope()
        entries = envelope.get("entries", {})
        if kind is None:
            return sorted(entries.keys())
        return sorted(k for k, v in entries.items() if isinstance(v, dict) and v.get("kind") == kind)

    def entry_counts_by_kind(self) -> dict[str, int]:
        """Return non-secret entry counts grouped by kind in a single read."""
        if not self.vault_path.is_file():
            return {}
        envelope = self._load_envelope()
        counts: dict[str, int] = {}
        for entry in envelope.get("entries", {}).values():
            kind = entry.get("kind", "unknown") if isinstance(entry, dict) else "unknown"
            counts[kind] = counts.get(kind, 0) + 1
        return counts
