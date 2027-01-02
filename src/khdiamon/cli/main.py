"""CLI entry point for Khdiamon Downloader Premium.

Commands:
  status    — show the active account, pool, and history stats
  accounts  — list / add / remove / use / import accounts
  verify    — validate the active account's session
  download  — enqueue movie URLs and run the sequential queue
  history   — show recent download history
  diag      — network/environment diagnostics (offline-safe)

Run without a command for the interactive catalog/queue/account shell.
No Telegram dependencies.  Passwords are never printed.
"""

from __future__ import annotations

import argparse
import logging
import sys
from getpass import getpass
from pathlib import Path

from khdiamon import BASE_DIR, __version__
from khdiamon.accounts import AccountManager, load_accounts_file
from khdiamon.config import load_config
from khdiamon.queue import QueueStore
from khdiamon.security import mask_email
from khdiamon.store import History

logger = logging.getLogger("khdiamon.cli")


def _accounts_file(cfg=None) -> Path:
    cfg = cfg or load_config()
    raw = cfg.get("general", "accounts_file", fallback="accounts.txt")
    path = Path(raw)
    if not path.is_absolute():
        path = Path(BASE_DIR) / path
    return path


def _mgr() -> AccountManager:
    """Load managed accounts and attach the plaintext credentials source.

    External passwords stay in memory; only metadata is written to the
    account store.  Failure to read the source must not break the CLI.
    """
    manager = AccountManager(Path(BASE_DIR) / ".accounts")
    try:
        source = _accounts_file()
        if source.exists():
            manager.attach_credentials_file(source)
    except Exception as exc:  # noqa: BLE001 - never leak credential contents
        logger.warning("could not attach the credentials file: %s", exc)
    return manager


def cmd_status(args, cfg) -> int:
    mgr = _mgr()
    acc = mgr.active()
    h = History(Path(BASE_DIR) / "history.db")
    total, ok, fail, mb = h.stats()
    h.close()
    print(f"Khdiamon Downloader Premium v{__version__}")
    print(f"Active account : {mask_email(acc.email) if acc else '(none)'}")
    print(f"History        : {total} total, {ok} OK, {fail} FAIL, {mb:.1f} MB")
    recs = mgr.list()
    enabled = mgr.eligible()
    print(f"Accounts       : {len(recs)} configured, {len(enabled)} enabled in pool")
    for a in recs:
        mark = "*" if acc and a.email == acc.email else " "
        state = "on " if a.enabled else "off"
        print(
            f"  {mark} {mask_email(a.email):<34} pool={state} "
            f"status={a.status:<10} ratio={a.ratio():.2f}"
        )
    return 0


def cmd_accounts(args, cfg) -> int:
    mgr = _mgr()
    if args.add is not None:
        email, sep, password = args.add.partition(":")
        email = email.strip()
        if not email:
            print("ERROR: e-mail/username is required")
            return 1
        if not sep or not password:
            password = getpass("Password (not echoed): ").strip()
        if not password:
            print("ERROR: password is required")
            return 1
        mgr.add(email, password)
        print(f"Added: {mask_email(email)}")
    elif args.remove:
        mgr.remove(args.remove)
        print(f"Removed: {mask_email(args.remove)}")
    elif args.use:
        ok = mgr.use_account(args.use)
        print(
            f"Switched to: {mask_email(args.use)}"
            if ok
            else f"Not found: {mask_email(args.use)}"
        )
    elif args.import_file:
        pairs = load_accounts_file(Path(args.import_file))
        imported = 0
        for email, password in pairs:
            mgr.add(email, password)
            imported += 1
        print(f"Imported {imported} account(s) from {args.import_file}")
    else:
        active = mgr.active()
        for a in mgr.list():
            mark = "*" if active and a.email == active.email else " "
            state = "on " if a.enabled else "off"
            print(
                f"  {mark} {mask_email(a.email):<34} pool={state} "
                f"{a.status:12s} auths={a.total_auths} "
                f"failures={a.consecutive_failures}"
            )
    return 0


def cmd_verify(args, cfg) -> int:
    mgr = _mgr()
    acc = mgr.active()
    if not acc:
        print("ERROR: no account configured. Run: kh accounts --add EMAIL")
        return 1
    print(f"Validating {mask_email(acc.email)} ...")
    try:
        result = mgr.validate_account(acc.email)
        print(f"Result: {result.status}")
        return 0 if result.validated else 2
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1


def cmd_history(args, cfg) -> int:
    h = History(Path(BASE_DIR) / "history.db")
    rows = h.recent(args.limit)
    h.close()
    if not rows:
        print("(no history)")
        return 0
    print(f"{'Date':<24} {'St':<6} {'Quality':<8} {'MB':>7}  {'Account':<30}  Title")
    print("-" * 100)
    for date, status, title, quality, size_mb, account, uploaded in rows:
        up = "U" if uploaded == "yes" else " "
        print(
            f"{date:<24} {status:<6} {quality:<8} {(size_mb or 0):>7.1f}  "
            f"{mask_email(account):<30}  {title} {up}"
        )
    return 0


def _collect_urls(args) -> list[str]:
    urls: list[str] = []
    if args.url:
        urls.extend(args.url)
    if args.file:
        path = Path(args.file)
        if not path.exists():
            print(f"ERROR: file not found: {path}")
            return []
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls


def cmd_download(args, cfg) -> int:
    """Enqueue authorized movie URLs and run the sequential queue."""
    mgr = _mgr()
    accounts = mgr.eligible()
    if not accounts:
        print("ERROR: no account configured. Run: kh accounts --add EMAIL")
        return 1

    urls = _collect_urls(args)
    if not urls:
        print("ERROR: provide --url URL or --file FILE")
        return 1

    from khdiamon.cli.interactive import (
        build_runner,
        queue_event_printer,
        urls_to_movies,
    )

    movies, rejected = urls_to_movies(urls)
    if rejected:
        print(f"ERROR: rejected {len(rejected)} unauthorized/invalid URL(s):")
        for url in rejected[:10]:
            print(f"  {url}")
        if not movies:
            return 1

    store = QueueStore(Path(BASE_DIR) / "queue.json")
    if getattr(args, "force", False):
        for item in store.items:
            if item.url in {movie.url for movie in movies} and item.status != "running":
                store.update(item, status="pending", attempts=0, error=None, account=None)
    added, duplicates = store.add_many(movies)
    print(
        f"Queue: {len(added)} added"
        + (f", {duplicates} duplicate(s) ignored" if duplicates else "")
    )

    output_dir = Path(
        args.output
        or cfg.get("general", "output_dir", fallback="downloads")
    )
    quality = args.quality or cfg.get("general", "quality", fallback="720")
    history = History(Path(BASE_DIR) / "history.db")
    try:
        runner = build_runner(
            cfg,
            mgr,
            history,
            store,
            output_dir=output_dir,
            quality=quality,
            on_event=queue_event_printer(),
            skip_existing=not getattr(args, "force", False),
        )
        print(
            f"Running queue with {len(accounts)} enabled account(s), "
            "one movie at a time..."
        )
        try:
            summary = runner.run()
        except KeyboardInterrupt:
            store.pause()
            print("\nInterrupted. Queue paused; run again to resume.")
            return 2
        print(
            f"Final: completed={summary.completed} failed={summary.failed} "
            f"skipped={summary.skipped} cancelled={summary.cancelled} "
            f"remaining={summary.remaining}"
            + (f" fatal={summary.fatal}" if summary.fatal else "")
        )
        if summary.fatal:
            return 3
        if summary.paused:
            return 2
        return 0 if summary.failed == 0 else 3
    finally:
        history.close()


def cmd_diag(args, cfg) -> int:
    """Offline-safe diagnostics: config, accounts, ffmpeg, Python version."""
    import platform
    import shutil

    print(f"Python         : {platform.python_version()}")
    print(f"Platform       : {platform.system()} {platform.release()}")
    print(f"Package ver    : {__version__}")
    print(f"Config file    : {'OK' if (Path(BASE_DIR) / 'config.ini').exists() else 'MISSING'}")
    source = _accounts_file(cfg)
    print(f"Accounts file  : {'OK' if source.exists() else 'MISSING'}")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    print(f"ffmpeg         : {ffmpeg or 'NOT FOUND'}")
    print(f"ffprobe        : {ffprobe or 'NOT FOUND'}")
    try:
        import curl_cffi

        print(f"curl_cffi      : {getattr(curl_cffi, '__version__', 'installed')}")
    except ImportError:
        print("curl_cffi      : NOT INSTALLED")
    mgr = _mgr()
    accs = mgr.list()
    print(f"Accounts       : {len(accs)} configured, {len(mgr.eligible())} enabled")
    rec = mgr.recommendation()
    print(f"Recommended    : {mask_email(rec.email) if rec else '(none)'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kh",
        description="Khdiamon Downloader Premium",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("status", help="Show active account, pool, and history stats")

    pa = sub.add_parser("accounts", help="Manage accounts")
    pa.add_argument(
        "--add", metavar="EMAIL[:PASS]",
        help="Add account (omit password to be prompted securely)",
    )
    pa.add_argument("--remove", metavar="EMAIL", help="Remove account")
    pa.add_argument("--use", metavar="EMAIL", help="Switch active account")
    pa.add_argument(
        "--import-file", dest="import_file", metavar="FILE",
        help="Import accounts from file (email:pass per line)",
    )

    sub.add_parser("verify", help="Validate active account credentials")

    ph = sub.add_parser("history", help="Show download history")
    ph.add_argument("-n", "--limit", type=int, default=20)

    pd = sub.add_parser("download", help="Enqueue and download movies")
    pd.add_argument("--url", action="append", metavar="URL")
    pd.add_argument("--file", metavar="FILE", help="File with URLs (one per line)")
    pd.add_argument("--quality", metavar="Q", help="Video quality, e.g. 720 or 1080")
    pd.add_argument("--output", "-o", metavar="DIR")
    pd.add_argument("--force", action="store_true", help="Re-download even if in history")

    sub.add_parser("diag", help="Environment diagnostics")

    from khdiamon.interfaces.cli.core_commands import register_core_subparsers

    register_core_subparsers(sub)

    # api command group
    api_parser = sub.add_parser("api", help="API server commands")
    api_sub = api_parser.add_subparsers(dest="api_command")
    serve_p = api_sub.add_parser("serve", help="Run the dashboard API server (FastAPI/uvicorn)")
    serve_p.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    serve_p.add_argument("--port", type=int, default=8790, help="Port to bind (default: 8790)")
    serve_p.add_argument("--db", dest="db_path", default=None, metavar="FILE", help="SQLite DB path override")
    serve_p.add_argument("--library", dest="library_root", default=None, metavar="DIR", help="Library root directory override")
    serve_p.add_argument("--token", default=None, help="Bearer API token override")
    serve_p.add_argument("--serve-frontend", dest="serve_frontend", action="store_true", help="Serve built frontend/dist SPA if present")
    serve_p.add_argument("--reload", action="store_true", help="Enable auto-reload (dev only)")

    return p


def interactive_ui(cfg, mgr, history_db_path: Path | None = None) -> int:
    """Run the interactive catalog/queue/account shell."""
    from khdiamon.cli.interactive import InteractiveApp

    history = History(history_db_path or (Path(BASE_DIR) / "history.db"))
    try:
        return InteractiveApp(cfg, mgr, history).run()
    finally:
        history.close()


def cmd_api(args, cfg) -> int:
    """Run the dashboard API server."""
    import os

    api_cmd = getattr(args, "api_command", None)
    if api_cmd != "serve":
        print("Usage: kh api serve [--host HOST] [--port PORT] [--db FILE] [--library DIR] [--token TOKEN] [--reload]")
        return 1
    try:
        import uvicorn
    except ImportError:
        print("uvicorn is not installed. Install: pip install uvicorn fastapi")
        return 1
    host = getattr(args, "host", "127.0.0.1")
    port = int(getattr(args, "port", 8790))
    reload = bool(getattr(args, "reload", False))
    db_path = getattr(args, "db_path", None)
    library_root = getattr(args, "library_root", None)
    token = getattr(args, "token", None)
    serve_frontend = bool(getattr(args, "serve_frontend", False))

    frontend_dist: Path | None = None
    if serve_frontend:
        candidate = Path(BASE_DIR) / "frontend" / "dist"
        if (candidate / "index.html").is_file():
            frontend_dist = candidate

    print(f"Starting KhDiamond dashboard API at http://{host}:{port}")
    if reload:
        if db_path:
            os.environ["KHDIAMOND_DB_PATH"] = str(db_path)
        if library_root:
            os.environ["KHDIAMOND_LIBRARY_ROOT"] = str(library_root)
        if token:
            os.environ["KHDIAMOND_API_TOKEN"] = str(token)
        uvicorn.run(
            "khdiamon.interfaces.api.app:create_app",
            host=host,
            port=port,
            reload=True,
            factory=True,
        )
    else:
        from khdiamon.interfaces.api.app import create_app

        app = create_app(
            db_path=db_path,
            library_root=library_root,
            token=token,
            frontend_dist=frontend_dist,
        )
        uvicorn.run(app, host=host, port=port)
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.WARNING
    logging.basicConfig(level=level, format="[%(name)s] %(levelname)s %(message)s")

    cfg = load_config()

    from khdiamon.interfaces.cli.core_commands import (
        cmd_bot,
        cmd_catalog,
        cmd_db,
        cmd_enroll,
        cmd_library,
        cmd_metadata,
        cmd_plan,
        cmd_queue,
        cmd_scan,
        cmd_sync,
        cmd_vault,
    )

    dispatch = {
        "status": cmd_status,
        "accounts": cmd_accounts,
        "verify": cmd_verify,
        "history": cmd_history,
        "download": cmd_download,
        "diag": cmd_diag,
        "api": cmd_api,
        "bot": lambda a, c: cmd_bot(a, c, Path(BASE_DIR)),
        "db": lambda a, c: cmd_db(a, c, Path(BASE_DIR)),
        "catalog": lambda a, c: cmd_catalog(a, c, Path(BASE_DIR)),
        "metadata": lambda a, c: cmd_metadata(a, c, Path(BASE_DIR)),
        "plan": lambda a, c: cmd_plan(a, c, Path(BASE_DIR)),
        "queue": lambda a, c: cmd_queue(a, c, Path(BASE_DIR)),
        "library": lambda a, c: cmd_library(a, c, Path(BASE_DIR)),
        "scan": lambda a, c: cmd_scan(a, c, Path(BASE_DIR)),
        "enroll": lambda a, c: cmd_enroll(a, c, Path(BASE_DIR)),
        "sync": lambda a, c: cmd_sync(a, c, Path(BASE_DIR)),
        "vault": lambda a, c: cmd_vault(a, c, Path(BASE_DIR)),
    }
    if args.command is None:
        return interactive_ui(cfg, _mgr())
    fn = dispatch.get(args.command)
    if fn is None:
        parser.print_help()
        return 0
    return fn(args, cfg)


if __name__ == "__main__":
    sys.exit(main())
