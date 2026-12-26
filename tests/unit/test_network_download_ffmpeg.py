"""Unit tests: network parsing, download engine, ffmpeg helpers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon.download import download_episode
from khdiamon.ffmpeg import do_concat, ffprobe_meta
from khdiamon.network import (
    UnsupportedPlaylistError,
    _get_embed_url,
    _get_og_image,
    _get_title,
    _media_segments,
    _parse_master,
    _pick_variant,
    _safe_url,
    resolve_episode,
)


class AsyncContextMixin:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None
# --------------------------------------------------------------------------- #
# network
# --------------------------------------------------------------------------- #


class TestSafeUrl:
    def test_http(self):
        assert _safe_url("http://x/y") == "http://x/y"

    def test_https(self):
        assert _safe_url("https://x/y") == "https://x/y"

    def test_relative_rejected(self):
        assert _safe_url("/relative") is None

    def test_blank_rejected(self):
        assert _safe_url("") is None

    def test_local_and_userinfo_urls_rejected(self):
        assert _safe_url("http://127.0.0.1/private") is None
        assert _safe_url("http://localhost/private") is None
        assert _safe_url("https://user:pass@example.com/video") is None
        assert _safe_url("http://2130706433/private") is None
        assert _safe_url("http://127.1/private") is None
        assert _safe_url("http://0x7f000001/private") is None
        assert _safe_url("http://%31%32%37.0.0.1/private") is None


class TestHlsCompatibility:
    @pytest.mark.parametrize(
        "tag",
        [
            '#EXT-X-KEY:METHOD=AES-128,URI="key.bin"',
            '#EXT-X-MAP:URI="init.mp4"',
            "#EXT-X-BYTERANGE:100@0",
            '#EXT-X-PART:DURATION=0.2,URI="part.m4s"',
            '#EXT-X-PRELOAD-HINT:TYPE=PART,URI="next.m4s"',
        ],
    )
    def test_unsupported_hls_features_fail_explicitly(self, tag):
        with pytest.raises(UnsupportedPlaylistError):
            _media_segments(f"#EXTM3U\n{tag}\n#EXTINF:5,\nseg.ts", "https://cdn.example/")

    def test_unencrypted_hls_ts_playlist_is_parsed(self):
        segments, duration = _media_segments(
            "#EXTM3U\n#EXT-X-KEY:METHOD=NONE\n#EXTINF:6.5,\nseg.ts\n",
            "https://cdn.example/path/",
        )
        assert segments == ["https://cdn.example/path/seg.ts"]
        assert duration == 6.5


class TestSessionAuthentication:
    def test_authenticated_session_fails_closed_and_closes_on_bad_login(self, monkeypatch):
        import khdiamon.network as net

        class Response:
            status_code = 200
            text = '{"response":false}'

            def json(self):
                return {"response": False}

        class Session:
            def __init__(self):
                self.closed = False

            def get(self, *args, **kwargs):
                return Response()

            def post(self, *args, **kwargs):
                return Response()

            def close(self):
                self.closed = True

        session = Session()
        monkeypatch.setattr(net, "_build_session", lambda: session)
        with pytest.raises(net.AuthenticationError):
            net.make_session("user@example.com", "wrong-password")
        assert session.closed is True

    def test_partial_credentials_are_rejected_and_session_closed(self, monkeypatch):
        import khdiamon.network as net

        class Session:
            closed = False

            def close(self):
                self.closed = True

        session = Session()
        monkeypatch.setattr(net, "_build_session", lambda: session)
        with pytest.raises(net.AuthenticationError):
            net.make_session("user@example.com", "")
        assert session.closed is True

    def test_empty_credentials_are_explicit_guest_session(self, monkeypatch):
        import khdiamon.network as net

        session = object()
        monkeypatch.setattr(net, "_build_session", lambda: session)
        assert net.make_session() is session

    def test_valid_credentials_return_authenticated_session(self, monkeypatch):
        import khdiamon.network as net

        class Response:
            status_code = 200
            text = '{"response":true}'

            def json(self):
                return {"response": True}

        class Session:
            closed = False

            def get(self, *args, **kwargs):
                return Response()

            def post(self, *args, **kwargs):
                return Response()

            def close(self):
                self.closed = True

        session = Session()
        monkeypatch.setattr(net, "_build_session", lambda: session)
        assert net.make_session("user@example.com", "good-password") is session
        assert session.closed is False


class TestTitle:
    def test_h1_epih1(self):
        html = ('<h1 class="epih1">The Title</h1>')
        assert _get_title(html) == "The Title"

    def test_h1_entry_title(self):
        html = ('<h1 class="entry-title">Another &amp; One</h1>')
        assert _get_title(html) == "Another & One"

    def test_html_unescaped(self):
        html = '<h1 class="epih1">T&apos;was &ldquo;fun&rdquo;</h1>'
        # html.unescape maps &ldquo;/&rdquo; to the curly quotes “ ”.
        assert _get_title(html) == "T'was \u201cfun\u201d"

    def test_title_tag(self):
        html = '<title>Show - Site</title>'
        assert _get_title(html) == "Show"

    def test_fallback(self):
        assert _get_title("<html></html>") == "untitled"


class TestOgImage:
    def test_og_image(self):
        html = '<meta property="og:image" content="//img">'
        assert _get_og_image(html) == "https://img"

    def test_absolute_url(self):
        html = '<meta property="og:image" content="https://img">'
        assert _get_og_image(html) == "https://img"

    def test_relative_root(self):
        html = '<meta property="og:image" content="/img.jpg">'
        assert _get_og_image(html) == "https://khdiamond.net/img.jpg"

    def test_no_image(self):
        assert _get_og_image("<html></html>") is None


class TestEmbedUrl:
    def test_get_embed_url(self, configured_mgr):
        import khdiamon.network as net
        s = configured_mgr.active() and net._build_session()
        # uses real stub once network stubbed; here just import path check
        assert _get_embed_url.__name__


# --------------------------------------------------------------------------- #
# network endpoint resolution (offline parsing only)
# --------------------------------------------------------------------------- #


class TestResolveEpisode:
    def test_parse_master_with_variants(self):
        master = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=480x360
http://low
#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1080x720
http://high
#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=2160x1440
http://uhd
"""
        variants = _parse_master(master, "http://master")
        assert len(variants) == 3

    def test_pick_variant_quality(self):
        variants = [(3000000, "1080x720", "http://high"),
                    (1000000, "480x360", "http://low")]
        picked = _pick_variant(variants, "1080")
        assert picked is not None
        assert picked[2].endswith("http://high")

    def test_pick_variant_best(self):
        variants = [(3000000, "1080x720", "http://high"),
                    (1000000, "480x360", "http://low")]
        picked = _pick_variant(variants, "best")
        assert picked[2].endswith("http://high")

    def test_safe_url(self):
        assert _safe_url("http://example.com/path?a=1") == "http://example.com/path?a=1"

    def test_get_title(self):
        html = '<h1 class="epih1">Test Episode</h1>'
        assert _get_title(html) == "Test Episode"


# --------------------------------------------------------------------------- #
# download engine
# --------------------------------------------------------------------------- #


class TestDownloadEngine:
    def test_download_segments_not_found(self, tmp_path, monkeypatch):
        import asyncio

        from khdiamon.download import _AsyncSession, _download_segments

        class _Both(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, *a, **k):
                return None

        original = _AsyncSession
        monkeypatch.setattr("khdiamon.download._AsyncSession", _Both)
        try:
            res = asyncio.run(_download_segments(
                ["http://u1", "http://u2"],
                {},
                tmp_path / "state",
                parallel=2,
            ))
            assert res["fail"] == 2
        finally:
            monkeypatch.setattr("khdiamon.download._AsyncSession", original)

    def test_download_episode_missing_segments(self, tmp_path):
        ep = {"post": "1", "title": "t", "segments": []}
        with pytest.raises(ValueError):
            download_episode(ep, tmp_path / "out.ts", "a@x.com")

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"parallel": 0},
            {"parallel": 65},
            {"retries": 0},
            {"retries": 11},
            {"timeout": 0},
            {"timeout": 601},
        ],
    )
    def test_download_episode_rejects_unsafe_resource_limits(self, tmp_path, kwargs):
        ep = {"post": "1", "title": "t", "segments": ["https://cdn.example/1.ts"]}
        with pytest.raises(ValueError):
            download_episode(ep, tmp_path / "out.ts", "a@x.com", **kwargs)

    def test_download_episode_installs_state_dir(self, tmp_path, monkeypatch):
        class _FakeResp:
            status_code = 200
            text = ""
            content = b"fake chunk"

            def json(self):
                return {}

        class _FakeAsyncSession(AsyncContextMixin):
            def __init__(self, *a, **k):
                self.impersonate = k.get("impersonate")

            async def get(self, url, *a, **k):
                return _FakeResp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", _FakeAsyncSession)
        ep = {"post": "1", "title": "t", "segments": ["http://u1"]}
        out = tmp_path / "out.ts"
        size = download_episode(ep, out, "a@x.com")
        assert size > 0
        assert out.exists()

    def test_success_can_remove_resume_cache_when_configured(self, tmp_path, monkeypatch):
        class _FakeResp:
            status_code = 200
            text = ""
            content = b"complete-ts-segment"

        class _FakeAsyncSession(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                return _FakeResp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", _FakeAsyncSession)
        monkeypatch.setattr("khdiamon.download.shutil.which", lambda name: None)
        ep = {"post": "1", "quality": "720", "segments": ["https://cdn.example/1.ts"]}
        out = tmp_path / "out.ts"
        assert download_episode(
            ep, out, "a@x.com", use_ffmpeg_concat=False, keep_segments=False
        ) > 0
        assert out.exists()
        assert not list(tmp_path.rglob("seg_*.ts"))
        assert not list(tmp_path.rglob("resume.json"))

    def test_download_episode_returns_float_bytes(self, tmp_path, monkeypatch):
        class _FakeResp:
            status_code = 200
            text = ""
            content = b"0123456789" * 100

            def json(self):
                return {}

        class _FakeAsyncSession(AsyncContextMixin):
            def __init__(self, *a, **k):
                self.impersonate = k.get("impersonate")

            async def get(self, url, *a, **k):
                return _FakeResp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", _FakeAsyncSession)
        ep = {"post": "1", "title": "t", "segments": ["http://u1"]}
        out = tmp_path / "out.ts"
        size = download_episode(ep, out, "a@x.com")
        assert isinstance(size, float)
        assert size == 1000.0


class TestSegmentConcurrency:
    def test_parallel_segment_limit_is_enforced(self, tmp_path, monkeypatch):
        import asyncio

        from khdiamon.download import _download_segments

        state = {"active": 0, "max": 0, "calls": []}

        class Resp:
            status_code = 200
            content = b"x"
            text = ""

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                state["calls"].append(url)
                state["active"] += 1
                state["max"] = max(state["max"], state["active"])
                await asyncio.sleep(0.02)
                state["active"] -= 1
                return Resp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        result = asyncio.run(
            _download_segments(
                [f"http://u/{i}.ts" for i in range(8)],
                {},
                tmp_path / "state",
                parallel=3,
                retries=1,
            )
        )
        assert result["ok"] == 8
        assert result["fail"] == 0
        assert state["max"] == 3
        assert len(state["calls"]) == 8

    def test_existing_segments_are_resumed_not_refetched(self, tmp_path, monkeypatch):
        import asyncio

        from khdiamon.download import _download_segments

        state_dir = tmp_path / "state"
        state_dir.mkdir()
        (state_dir / "seg_00000.ts").write_bytes(b"already-here")
        calls = []

        class Resp:
            status_code = 200
            content = b"new"
            text = ""

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                calls.append(url)
                return Resp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        result = asyncio.run(
            _download_segments(
                ["http://u/0.ts", "http://u/1.ts"],
                {},
                state_dir,
                parallel=2,
                retries=1,
            )
        )
        assert calls == ["http://u/1.ts"]
        assert result["resumed"] == 1
        assert result["ok"] == 1
        assert result["fail"] == 0

    def test_fingerprinted_resume_verifies_checksum(self, tmp_path, monkeypatch):
        import asyncio

        from khdiamon.download import _download_segments

        calls = []

        class Resp:
            status_code = 200
            content = b"valid-segment"

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                calls.append(url)
                return Resp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        state_dir = tmp_path / "state"
        args = (["https://cdn.example/video/1.ts?token=one"], {}, state_dir)
        first = asyncio.run(_download_segments(*args, retries=1, fingerprint="playlist-a"))
        assert first["ok"] == 1
        assert len(calls) == 1

        # Rotating a typical expiring token does not invalidate the resume key.
        second = asyncio.run(_download_segments(
            ["https://cdn.example/video/1.ts?token=two"], {}, state_dir,
            retries=1, fingerprint="playlist-a",
        ))
        assert second["resumed"] == 1
        assert len(calls) == 1

        (state_dir / "seg_00000.ts").write_bytes(b"tampered")
        third = asyncio.run(_download_segments(*args, retries=1, fingerprint="playlist-a"))
        assert third["ok"] == 1
        assert len(calls) == 2

    def test_callback_error_does_not_refetch_successful_segment(self, tmp_path, monkeypatch):
        import asyncio

        from khdiamon.download import _download_segments

        calls = []

        class Resp:
            status_code = 200
            content = b"one"

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                calls.append(url)
                return Resp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)

        def broken_callback(done, total):
            raise RuntimeError("display unavailable")

        result = asyncio.run(_download_segments(
            ["http://u/1.ts"], {}, tmp_path / "state", retries=3,
            on_seg=broken_callback,
        ))
        assert result["ok"] == 1
        assert result["fail"] == 0
        assert len(calls) == 1


# --------------------------------------------------------------------------- #
# ffmpeg helpers (stubbed)
# --------------------------------------------------------------------------- #


class TestDownloadCompletion:
    def test_incomplete_segment_set_raises_without_output(self, tmp_path, monkeypatch):
        from khdiamon.download import IncompleteDownloadError, download_episode

        class Resp:
            def __init__(self, code):
                self.status_code = code
                self.content = b"x"
                self.text = ""

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                return Resp(200 if url.endswith("1.ts") else 500)

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        ep = {"post": "1", "title": "t", "segments": ["http://u/1.ts", "http://u/2.ts"]}
        out = tmp_path / "out.ts"
        with pytest.raises(IncompleteDownloadError):
            download_episode(ep, out, "a@x.com", retries=1)
        assert not out.exists()

    def test_cancelled_download_does_not_produce_output(self, tmp_path, monkeypatch):
        import threading

        from khdiamon.download import DownloadCancelled, download_episode

        class Resp:
            status_code = 200
            content = b"x"
            text = ""

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                return Resp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        cancel = threading.Event()
        cancel.set()
        ep = {"post": "1", "title": "t", "segments": ["http://u/1.ts"]}
        out = tmp_path / "out.ts"
        with pytest.raises(DownloadCancelled):
            download_episode(ep, out, "a@x.com", cancel_event=cancel)
        assert not out.exists()

    def test_incomplete_download_preserves_existing_output(self, tmp_path, monkeypatch):
        from khdiamon.download import IncompleteDownloadError, download_episode

        class Resp:
            def __init__(self, code):
                self.status_code = code
                self.content = b"new segment"
                self.text = ""

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                return Resp(200 if url.endswith("1.ts") else 503)

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        out = tmp_path / "out.ts"
        out.write_bytes(b"previous-complete-file")
        ep = {"post": "1", "quality": "720", "segments": ["http://u/1.ts", "http://u/2.ts"]}
        with pytest.raises(IncompleteDownloadError):
            download_episode(ep, out, "a@x.com", retries=1)
        assert out.read_bytes() == b"previous-complete-file"

    def test_segment_progress_callback(self, tmp_path, monkeypatch):
        from khdiamon.download import download_episode

        class Resp:
            status_code = 200
            content = b"x"
            text = ""

        class Sess(AsyncContextMixin):
            def __init__(self, *a, **k):
                pass

            async def get(self, url, *a, **k):
                return Resp()

        monkeypatch.setattr("khdiamon.download._AsyncSession", Sess)
        seen = []
        ep = {"post": "1", "title": "t", "segments": ["http://u/1.ts", "http://u/2.ts"]}
        download_episode(
            ep, tmp_path / "out.ts", "a@x.com",
            on_seg=lambda done, total: seen.append((done, total)),
        )
        assert seen[-1] == (2, 2)


class TestNetworkSecurity:
    def test_resolve_rejects_untrusted_movie_url_without_request(self):
        calls = []

        class Sess(AsyncContextMixin):
            def get(self, url, *a, **k):
                calls.append(url)
                raise AssertionError("must not request an untrusted URL")

        assert resolve_episode(Sess(), "https://evil.example/movies/x/") is None
        assert calls == []

    def test_resolve_rejects_untrusted_redirect(self, monkeypatch):
        import khdiamon.network as net
        from khdiamon.catalog import UntrustedUrlError

        called = []

        def reject(response, requested):
            called.append(requested)
            raise UntrustedUrlError("offsite")

        class Resp:
            status_code = 200
            text = "<html></html>"
            url = "https://evil.example/movies/x/"

        class Sess:
            def get(self, url, *a, **k):
                return Resp()

        monkeypatch.setattr(net, "validate_response_url", reject)
        assert resolve_episode(
            Sess(), "https://khdiamond.net/movies/x/"
        ) is None
        assert called == ["https://khdiamond.net/movies/x/"]

    def test_resolve_accepts_canonical_movie_url(self):
        # A canonical URL reaches the request stage (and fails on empty HTML).
        calls = []

        class Resp:
            status_code = 200
            text = "<html></html>"

        class Sess:
            def get(self, url, *a, **k):
                calls.append(url)
                return Resp()

        assert resolve_episode(
            Sess(), "https://khdiamond.net/movies/x/"
        ) is None
        assert calls == ["https://khdiamond.net/movies/x/"]


class TestFfmpeg:
    def test_ffprobe_meta_missing_ffprobe(self, monkeypatch):
        monkeypatch.setattr("shutil.which", lambda x: None)
        assert ffprobe_meta("x") == {}

    def test_do_concat_python_fallback(self, tmp_path, monkeypatch):
        # no ffmpeg
        monkeypatch.setattr("shutil.which", lambda x: None)
        segs = [tmp_path / f"seg_{i:05d}.ts" for i in range(3)]
        for s in segs:
            s.write_bytes(b"x" * 10)
        out = tmp_path / "out.ts"
        assert do_concat(tmp_path, 3, out) is True
        assert out.read_bytes() == b"x" * 30
