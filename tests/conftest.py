"""Offline test fixtures.

Everything below runs with no network: the real HTTP backend (curl_cffi) is
replaced by in-process stubs installed into ``sys.modules`` before any
``khdiamon`` module is imported, and network functions that take a ``session``
object accept a small deterministic stub instead of a real HTTP client.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# --------------------------------------------------------------------------- #
# In-process stub of curl_cffi (no network at any point in the suite)
# --------------------------------------------------------------------------- #


class _FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "", content: bytes = b"",
                 json_data: dict[str, Any] | None = None):
        self.status_code = status_code
        self.text = text
        self.content = content
        self.json_data = json_data or {}

    def json(self) -> dict[str, Any]:
        return self.json_data


class _FakeSyncSession:
    def __init__(self, *args, **kwargs):
        self.impersonate = kwargs.get("impersonate")
        self.headers = {}

    def get(self, url, *a, **k):
        return _FakeResponse()

    def post(self, url, *a, **k):
        return _FakeResponse()

    def close(self):
        pass


class _FakeAsyncSession:
    def __init__(self, *args, **kwargs):
        self.impersonate = kwargs.get("impersonate")

    async def get(self, url, *a, **k):
        return _FakeResponse()


_requests_mod = types.ModuleType("curl_cffi.requests")
_requests_mod.Session = _FakeSyncSession
_requests_mod.AsyncSession = _FakeAsyncSession
sys.modules["curl_cffi.requests"] = _requests_mod

_cffi_mod = types.ModuleType("curl_cffi")
_cffi_mod.requests = _requests_mod
_cffi_mod.__version__ = "1.0-stub"
sys.modules["curl_cffi"] = _cffi_mod

from khdiamon.accounts import AccountManager  # noqa: E402

# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #


@pytest.fixture()
def history_db(tmp_path: Path) -> Any:
    """A clean, file-backed History store in a temp directory."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from khdiamon.store import History

    return History(str(tmp_path / "history.db"))


@pytest.fixture()
def accounts_mgr(tmp_path: Path) -> Any:
    """AccountManager backed by a temp store."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

    return AccountManager(tmp_path / "accounts")


@pytest.fixture()
def configured_mgr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """AccountManager with a fake login endpoint (login always succeeds)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from khdiamon import network

    mgr = AccountManager(tmp_path / "accounts")
    monkeypatch.setattr(
        network,
        "_login_cached",
        lambda email, password, timeout=60: True,
    )
    monkeypatch.setattr(
        "khdiamon.accounts._login_cached",
        lambda email, password, timeout=60: True,
    )
    return mgr


@pytest.fixture()
def download_session(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Force the download engine to use an in-process async session."""

    class _ControllableAsyncSession:
        def __init__(self, *args, **kwargs):
            self.impersonate = kwargs.get("impersonate")
            self.responses: dict[str, _FakeResponse] = {}
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def register(self, url: str, response: _FakeResponse) -> None:
            self.responses[url] = response

        def _get(self, url, *a, **k):
            self.calls.append(("GET", {"url": url, **k}))
            return self.responses.get(url, _FakeResponse())

        async def get(self, url, *a, **k):
            return self._get(url, *a, **k)

    fake_session = _ControllableAsyncSession()
    monkeypatch.setattr("khdiamon.download._AsyncSession", _ControllableAsyncSession)
    return fake_session
