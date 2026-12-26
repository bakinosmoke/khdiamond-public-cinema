"""Regression tests for EncryptedVault master key stability and batch writes."""

from __future__ import annotations

from pathlib import Path

from khdiamon.storage.vault import EncryptedVault


def test_vault_master_key_with_whitespace_bytes_never_rotates(tmp_path: Path):
    """A 32-byte raw master key starting/ending with whitespace must not be stripped or overwritten."""
    vault_path = tmp_path / "vault.json"
    key_file = tmp_path / ".vault_master.key"
    # 32 raw bytes with leading newline (0x0a) and trailing space (0x20)
    raw_key = b"\n" + (b"K" * 30) + b" "
    assert len(raw_key) == 32
    key_file.write_bytes(raw_key)

    vault = EncryptedVault(vault_path, key_file=key_file)
    vault.store_credentials_batch([
        ("acct:1", "user1@example.com", "Secret1!"),
        ("acct:2", "user2@example.com", "Secret2!"),
    ])

    # Key file must remain untouched and both entries must decrypt cleanly across reopen
    assert key_file.read_bytes() == raw_key
    reopened = EncryptedVault(vault_path, key_file=key_file)
    assert reopened.get_credentials("acct:1") == ("user1@example.com", "Secret1!")
    assert reopened.get_credentials("acct:2") == ("user2@example.com", "Secret2!")


def test_vault_newly_generated_master_key_is_ascii_hex(tmp_path: Path):
    """Newly generated master keys use 64 ASCII hex bytes (256-bit entropy, zero whitespace)."""
    vault_path = tmp_path / "vault.json"
    vault = EncryptedVault(vault_path)
    vault.store_credentials("acct:hex", "hex@example.com", "PassHex123!")

    key_bytes = vault.key_file.read_bytes()
    assert len(key_bytes) == 64
    assert key_bytes == key_bytes.strip()
    assert EncryptedVault(vault_path).get_credentials("acct:hex") == (
        "hex@example.com",
        "PassHex123!",
    )
