"""Regression tests for CLI command dispatch, error handling, and secret masking."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from khdiamon.cli import main as cli_main
from khdiamon.core import CoreEngine


def test_cli_api_command_is_dispatched_and_not_dead_code(capsys):
    # `kh api` without subcommand must hit cmd_api and return 1 (not print top-level help & return 0)
    rc = cli_main.main(["api"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "Usage: kh api serve" in captured.out

    # `kh api serve` must invoke uvicorn.run with the FastAPI app
    called = {}

    def fake_run(app, host, port, **kwargs):
        called["app"] = app
        called["host"] = host
        called["port"] = port

    with patch("uvicorn.run", side_effect=fake_run):
        rc2 = cli_main.main(["api", "serve", "--host", "127.0.0.1", "--port", "18799"])
    assert rc2 == 0
    assert called["host"] == "127.0.0.1"
    assert called["port"] == 18799
    assert getattr(called["app"], "title", "") == "KhDiamond Premium vNext"


def test_cli_metadata_fetch_missing_html_file_returns_clean_error(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "BASE_DIR", tmp_path)
    rc = cli_main.main(
        [
            "metadata",
            "fetch",
            "https://khdiamond.net/movies/example/",
            "--from-html",
            str(tmp_path / "does_not_exist.html"),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "ERROR:" in out


def test_cli_plan_invalid_range_returns_clean_error(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "BASE_DIR", tmp_path)
    fixture = Path(__file__).resolve().parent.parent / "fixtures" / "dooplay_series_variants.html"
    with CoreEngine(db_path=tmp_path / "data" / "khdiamond.db", library_root=tmp_path / "lib") as eng:
        bundle = eng.metadata.ingest_html_file(
            fixture, page_url="https://khdiamond.net/tvshows/qjbehr68s1gebux/"
        )
        series_id = bundle.media.id

    rc = cli_main.main(["plan", "--series", series_id, "--range", "NOT-A-RANGE"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "ERROR:" in out


def test_cli_sync_masks_unknown_email_and_vault_status_works(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "BASE_DIR", tmp_path)
    with CoreEngine(
        db_path=tmp_path / "data" / "khdiamond.db",
        library_root=tmp_path / "lib",
        vault_path=tmp_path / "data" / "vault.json",
    ) as eng:
        eng.accounts.enroll_account("owner@example.com", "pw-secret-123", label="Owner")

    rc = cli_main.main(["sync", "missing.user@example.com"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "missing.user@example.com" not in out
    assert "ERROR: account not found:" in out

    rc_v = cli_main.main(["vault", "status"])
    out_v = capsys.readouterr().out
    assert rc_v == 0
    assert "Entries    : 1" in out_v
    assert "credentials" in out_v
    assert "pw-secret-123" not in out_v
