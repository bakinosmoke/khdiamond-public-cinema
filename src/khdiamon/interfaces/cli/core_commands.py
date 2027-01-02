"""Unified CLI subcommands backed directly by ``CoreEngine`` (zero HTTP/UI coupling)."""

from __future__ import annotations

import argparse
import json
from getpass import getpass
from pathlib import Path

from khdiamon.core import CoreEngine
from khdiamon.core.models import ContentType, EpisodeGrouping, hash_identifier
from khdiamon.security import mask_email
from khdiamon.storage.migrations import (
    import_legacy_queue_json,
    run_migrations,
)


def _open_engine(base_dir: Path, cfg) -> CoreEngine:
    import os

    db_path = Path(
        os.environ.get("KHDIAMOND_DB_PATH") or (base_dir / "data" / "khdiamond.db")
    ).expanduser()
    vault_path = db_path.parent / "vault.json"
    env_lib = os.environ.get("KHDIAMOND_LIBRARY_ROOT") or os.environ.get(
        "KHDIAMOND_DOWNLOAD_ROOT"
    )
    if env_lib:
        out_path = Path(env_lib).expanduser()
    elif (base_dir / "KhDiamond_Library").is_dir():
        out_path = base_dir / "KhDiamond_Library"
    else:
        out_raw = cfg.get("general", "output_dir", fallback="KhDiamond_Library")
        out_path = Path(out_raw)
        if not out_path.is_absolute():
            out_path = base_dir / out_path
    return CoreEngine(
        db_path=db_path,
        library_root=out_path,
        vault_path=vault_path,
        auto_migrate=True,
    )


def register_core_subparsers(sub) -> None:
    # db
    pdb = sub.add_parser("db", help="Database status, migrations, and backups")
    db_sub = pdb.add_subparsers(dest="db_action", required=True)
    db_sub.add_parser("status", help="Show SQLite schema migration and integrity status")
    db_sub.add_parser("migrate", help="Apply pending SQLite migrations safely")
    p_bak = db_sub.add_parser("backup", help="Create a consistent online SQLite backup")
    p_bak.add_argument("--output", "-o", required=True, metavar="FILE")
    p_imp = db_sub.add_parser(
        "import-legacy-queue",
        help="Non-destructively import legacy queue.json items into SQLite",
    )
    p_imp.add_argument("--file", metavar="FILE", default="queue.json")

    # catalog
    pcat = sub.add_parser("catalog", help="Inspect persisted global catalog and scans")
    cat_sub = pcat.add_subparsers(dest="catalog_action", required=True)
    p_clist = cat_sub.add_parser("list", help="List persisted catalog items")
    p_clist.add_argument("--type", dest="content_type", choices=[c.value for c in ContentType])
    p_clist.add_argument("--query", "-q", default=None)
    p_clist.add_argument("--year", type=int, default=None)
    p_clist.add_argument("--limit", type=int, default=50)
    cat_sub.add_parser("stats", help="Show item counts by content type")
    cat_sub.add_parser("scans", help="Show recent catalog scan checkpoints")

    # metadata
    pmeta = sub.add_parser("metadata", help="Inspect, fetch, or import structured metadata")
    meta_sub = pmeta.add_subparsers(dest="metadata_action", required=True)
    p_mshow = meta_sub.add_parser("show", help="Show media details, seasons, and episodes")
    p_mshow.add_argument("identifier", help="Media ID, source slug, or canonical URL")
    p_mimp = meta_sub.add_parser(
        "import-json", help="Ingest a khdiamond_fetcher metadata.json into SQLite"
    )
    p_mimp.add_argument("file", metavar="FILE")
    p_mfetch = meta_sub.add_parser(
        "fetch", help="Fetch and ingest a KhDiamond movie/series/episode page (or offline HTML)"
    )
    p_mfetch.add_argument("url", help="Canonical KhDiamond page URL")
    p_mfetch.add_argument("--from-html", dest="from_html", default=None, metavar="FILE")
    p_mfetch.add_argument("--save-html", dest="save_html", default=None, metavar="FILE")
    p_mfetch.add_argument("--debug", action="store_true")
    meta_sub.add_parser("self-test", help="Run offline KhDiamond parser self-test")

    # plan
    pplan = sub.add_parser("plan", help="Build a pre-queue download plan")
    pplan.add_argument("--all-movies", action="store_true", help="Select all movies")
    pplan.add_argument("--series", metavar="ID", help="Select episodes from a series")
    pplan.add_argument("--season", type=int, default=None)
    pplan.add_argument("--range", dest="ep_range", metavar="S01E01-S01E12", default=None)
    pplan.add_argument("--specials", action="store_true")
    pplan.add_argument("--ova", action="store_true")
    pplan.add_argument("--missing-only", action="store_true")
    pplan.add_argument("--quality", default="720")
    pplan.add_argument("--enqueue", action="store_true", help="Enqueue ready items")
    pplan.add_argument(
        "--confirm-bulk",
        action="store_true",
        help="Confirm enqueueing large batches (>=10 items)",
    )

    # queue
    pq = sub.add_parser("queue", help="Manage persistent SQLite download queue")
    q_sub = pq.add_subparsers(dest="queue_action", required=True)
    q_sub.add_parser("list", help="List jobs in the persistent SQLite queue")
    q_sub.add_parser("recover", help="Recover interrupted in-flight jobs")
    p_run = q_sub.add_parser("run", help="Run the download worker over queued jobs")
    p_run.add_argument("--once", action="store_true", help="Process a single job and stop")
    for act in ("pause", "resume", "cancel"):
        pa = q_sub.add_parser(act, help=f"{act.title()} a job by ID")
        pa.add_argument("job_id")

    # scan
    pscan = sub.add_parser("scan", help="Run a public catalog scan into SQLite")
    scan_sub = pscan.add_subparsers(dest="scan_scope", required=True)
    for scope in ("movies", "tvshows"):
        ps = scan_sub.add_parser(scope, help=f"Scan public /{scope}/ catalog")
        ps.add_argument("--max-pages", type=int, default=500)
        ps.add_argument("--timeout", type=int, default=30)

    # enroll (vault-backed account enrollment)
    penroll = sub.add_parser("enroll", help="Enroll a KhDiamond or SabayFlix account into the encrypted vault")
    penroll.add_argument("email", help="Account email or SabayFlix username/phone")
    penroll.add_argument("--provider", choices=["khdiamond", "sabayflix"], default="khdiamond")
    penroll.add_argument("--label", default=None)

    # sync (account library -> access map)
    psync = sub.add_parser("sync", help="Sync an account's authorized library")
    psync.add_argument("email", nargs="?", default=None, help="Account email (defaults to the only account)")

    # vault
    pvault = sub.add_parser("vault", help="Inspect the encrypted vault (no secrets)")
    vault_sub = pvault.add_subparsers(dest="vault_action", required=True)
    vault_sub.add_parser("status", help="Show vault path and entry counts")

    # library
    plib = sub.add_parser("library", help="Inspect and reconcile local verified media files")
    lib_sub = plib.add_subparsers(dest="library_action", required=True)
    lib_sub.add_parser("list", help="List tracked local media files")
    p_rec = lib_sub.add_parser("reconcile", help="Reconcile database records against disk")
    p_rec.add_argument("--checksums", action="store_true", help="Re-verify SHA-256 hashes")

    # bot (download-only anonymous Telegram bot)
    pbot = sub.add_parser("bot", help="Run the download-only Telegram cinema bot")
    bot_sub = pbot.add_subparsers(dest="bot_action", required=True)
    p_brun = bot_sub.add_parser("run", help="Start long-polling the Telegram download bot")
    p_brun.add_argument(
        "--public-url",
        default=None,
        help="Public web app base URL for >50MB direct MP4 links (or KHDIAMOND_PUBLIC_BASE_URL)",
    )
    p_brun.add_argument(
        "--max-upload-mb",
        type=int,
        default=None,
        help="Max file size in MB to upload directly into Telegram (default 49; 1950 for local Bot API)",
    )
    p_brun.add_argument("--poll-timeout", type=int, default=25)
    p_brun.add_argument("--once", action="store_true", help="Poll once and exit")


def cmd_db(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    db_path = base_dir / "data" / "khdiamond.db"
    if args.db_action == "migrate":
        with CoreEngine(db_path=db_path, auto_migrate=False) as engine:
            newly = run_migrations(engine.db, backup_dir=base_dir / "data" / "backups")
            print(f"Applied migrations: {newly if newly else '(up to date)'}")
            return 0
    with _open_engine(base_dir, cfg) as engine:
        if args.db_action == "status":
            rep = engine.diagnostics.collect()
            print(f"Database       : {engine.db_path}")
            print(f"Integrity      : {'OK' if rep.db_integrity_ok else 'FAILED'}")
            print(f"Applied        : {', '.join(rep.applied_migration_versions) or '(none)'}")
            print(f"Pending        : {', '.join(rep.pending_migration_versions) or '(none)'}")
            print(f"Secret cols    : {len(rep.secret_column_violations)} violation(s)")
            return 0 if rep.db_integrity_ok and not rep.secret_column_violations else 2
        if args.db_action == "backup":
            dest = engine.db.backup_to(Path(args.output))
            print(f"Backup written : {dest}")
            return 0
        if args.db_action == "import-legacy-queue":
            src = Path(args.file)
            if not src.is_absolute():
                src = base_dir / src
            res = import_legacy_queue_json(engine.db, src)
            print(
                f"Legacy queue import: imported={res['imported']} "
                f"skipped={res['skipped']} rejected={res['rejected']}"
            )
            return 0
    return 1


def cmd_catalog(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    with _open_engine(base_dir, cfg) as engine:
        if args.catalog_action == "stats":
            counts = engine.media.counts()
            for key, value in counts.items():
                print(f"  {key:<12}: {value}")
            return 0
        if args.catalog_action == "scans":
            scans = engine.catalog.recent_scans(limit=20)
            if not scans:
                print("(no catalog scans recorded)")
                return 0
            for sc in scans:
                print(
                    f"  {sc.id[:8]}  {sc.scan_scope:<16} {sc.status.value:<12} "
                    f"page={sc.current_page}/{sc.total_pages or '?'} "
                    f"found={sc.items_discovered} new={sc.items_new}"
                )
            return 0
        if args.catalog_action == "list":
            ct = ContentType(args.content_type) if args.content_type else None
            items = engine.media.list_media(
                content_type=ct, query=args.query, year=args.year, limit=args.limit
            )
            if not items:
                print("(no catalog items)")
                return 0
            for m in items:
                yr = f" ({m.year})" if m.year else ""
                print(
                    f"  {m.id[:8]}  {m.content_type.value:<10} "
                    f"[{m.availability_state.value:<12}] {m.display_title}{yr}"
                )
            return 0
    return 1


def cmd_metadata(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    if args.metadata_action == "self-test":
        from khdiamon.providers.khdiamond import run_self_test

        return run_self_test()
    with _open_engine(base_dir, cfg) as engine:
        if args.metadata_action == "fetch":
            from khdiamon.providers.khdiamond import FetchError

            try:
                if getattr(args, "from_html", None):
                    html_path = Path(args.from_html)
                    if not html_path.is_file():
                        print(f"ERROR: HTML file not found: {html_path}")
                        return 1
                    bundle = engine.metadata.ingest_html_file(
                        html_path, page_url=args.url
                    )
                else:
                    save_to = Path(args.save_html) if getattr(args, "save_html", None) else None
                    bundle = engine.metadata.fetch_and_ingest_url(
                        args.url,
                        save_html_to=save_to,
                        debug=bool(getattr(args, "debug", False)),
                    )
            except (FetchError, ValueError, OSError) as exc:
                print(f"ERROR: {exc}")
                return 1
            print(
                f"Ingested {bundle.media.content_type.value}: "
                f"{bundle.media.display_title} (id={bundle.media.id}, "
                f"synopsis={'yes' if bundle.media.synopsis_khmer else 'no'}, "
                f"episodes={len(bundle.episodes)})"
            )
            return 0
        if args.metadata_action == "import-json":
            path = Path(args.file)
            if not path.is_file():
                print(f"ERROR: file not found: {path}")
                return 1
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                bundle = engine.metadata.ingest_payload(payload)
            except (json.JSONDecodeError, ValueError, OSError) as exc:
                print(f"ERROR: {exc}")
                return 1
            print(
                f"Imported {bundle.media.content_type.value}: "
                f"{bundle.media.display_title} (id={bundle.media.id}, "
                f"episodes={len(bundle.episodes)})"
            )
            return 0
        if args.metadata_action == "show":
            bundle = engine.media.get_detail(args.identifier)
            if bundle is None:
                print(f"Not found: {args.identifier}")
                return 1
            m = bundle.media
            print(f"ID         : {m.id}")
            print(f"Type       : {m.content_type.value}")
            print(f"Khmer      : {m.title_khmer or 'Not available'}")
            print(f"English    : {m.title_english or 'Not available'}")
            print(f"Original   : {m.title_original or 'Not available'}")
            print(f"Year       : {m.year or 'Not available'}")
            print(f"Genres     : {', '.join(g.name for g in bundle.genres) or 'Not available'}")
            print(f"Synopsis   : {m.synopsis_khmer or m.synopsis_english or 'Not available'}")
            if bundle.episodes:
                print(f"Episodes   : {len(bundle.episodes)}")
                for ep in bundle.episodes[:25]:
                    print(f"  - {ep.identity_code:<10} {ep.title or ep.episode_label}")
            return 0
    return 1


def cmd_plan(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    with _open_engine(base_dir, cfg) as engine:
        targets = []
        if args.all_movies:
            targets = engine.selection.select_movies(
                not_downloaded_only=args.missing_only
            )
        elif args.series:
            grouping = None
            if args.specials:
                grouping = EpisodeGrouping.SPECIAL
            elif args.ova:
                grouping = EpisodeGrouping.OVA
            try:
                targets = engine.selection.select_series_episodes(
                    args.series,
                    season_number=args.season,
                    episode_range=args.ep_range,
                    grouping=grouping,
                    missing_only=args.missing_only,
                )
            except ValueError as exc:
                print(f"ERROR: {exc}")
                return 1
        else:
            print("ERROR: specify --all-movies or --series ID")
            return 1

        plan = engine.planner.build_plan(targets, quality=args.quality)
        print(
            f"Plan ({plan.requested_quality}): selected={plan.selected_count} "
            f"ready={plan.ready_count} already_downloaded={plan.already_downloaded_count} "
            f"duplicates={plan.duplicate_job_count} unavailable={plan.unavailable_count} "
            f"needs_reauth={plan.needs_reauth_count}"
        )
        if args.enqueue:
            try:
                created, dupes = engine.queue.enqueue_plan(
                    plan, confirmed_bulk=args.confirm_bulk
                )
            except ValueError as exc:
                print(f"CONFIRMATION REQUIRED: {exc}")
                return 2
            print(f"Enqueued {len(created)} job(s) ({dupes} duplicate(s) skipped)")
        return 0


def cmd_queue(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    with _open_engine(base_dir, cfg) as engine:
        if args.queue_action == "list":
            jobs = engine.queue.list_jobs()
            if not jobs:
                print("(queue is empty)")
                return 0
            for j in jobs:
                print(
                    f"  {j.id[:8]}  {j.status.value:<13} {j.requested_quality:<6} "
                    f"try={j.attempt_count}/{j.max_attempts}  {j.title}"
                )
            return 0
        if args.queue_action == "recover":
            rec = engine.queue.recover_on_startup()
            print(f"Recovered {len(rec)} interrupted job(s)")
            return 0
        if args.queue_action == "run":
            engine.runner.config.parallel = _cfg_int(cfg, "network", "parallel_segments", 8)
            engine.runner.config.retries = _cfg_int(cfg, "network", "retry_attempts", 4)
            engine.runner.config.timeout = _cfg_int(cfg, "network", "timeout_seconds", 60)
            processed = engine.runner.run(once=bool(args.once))
            counts = engine.queue.counts()
            print(
                f"Processed {processed} job(s); "
                f"queued={counts.get('queued', 0)} completed={counts.get('completed', 0)} "
                f"failed={counts.get('failed', 0)} needs_reauth={counts.get('needs_reauth', 0)}"
            )
            return 0
        if args.queue_action == "pause":
            res = engine.queue.pause_job(args.job_id)
            print("Paused" if res else "Not found or not active")
            return 0 if res else 1
        if args.queue_action == "resume":
            res = engine.queue.resume_job(args.job_id)
            print("Resumed" if res else "Not found or not resumable")
            return 0 if res else 1
        if args.queue_action == "cancel":
            res = engine.queue.cancel_job(args.job_id)
            print("Cancelled" if res else "Not found or already terminal")
            return 0 if res else 1
    return 1


def cmd_library(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    with _open_engine(base_dir, cfg) as engine:
        if args.library_action == "list":
            files = engine.library.list_files()
            if not files:
                print("(no tracked local media files)")
                return 0
            for f in files:
                mb = f.file_size_bytes / 1_048_576
                print(
                    f"  {f.id[:8]}  {f.verification_status.value:<10} "
                    f"{mb:>7.1f} MB  {f.file_path}"
                )
            return 0
        if args.library_action == "reconcile":
            summary = engine.library.reconcile_disk(verify_checksums=args.checksums)
            print(
                f"Reconciled {summary.checked} file(s): "
                f"verified={summary.verified} missing={summary.missing} corrupt={summary.corrupt}"
            )
            return 0
    return 1


def _cfg_int(cfg, section: str, key: str, default: int) -> int:
    try:
        return int(cfg.get(section, key, fallback=str(default)))
    except Exception:  # noqa: BLE001
        return default


def cmd_scan(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    from khdiamon.network import make_session

    with _open_engine(base_dir, cfg) as engine:
        session = make_session()
        try:
            if args.scan_scope == "tvshows":
                scan = engine.catalog.scan_public_tvshows(
                    session, max_pages=args.max_pages, timeout=args.timeout
                )
            else:
                scan = engine.catalog.scan_public_movies(
                    session, max_pages=args.max_pages, timeout=args.timeout
                )
        finally:
            close = getattr(session, "close", None)
            if callable(close):
                close()
        print(
            f"Scan {scan.scan_scope}: status={scan.status.value} "
            f"discovered={scan.items_discovered} new={scan.items_new} "
            f"updated={scan.items_updated}"
        )
        if scan.next_cursor_url:
            print(f"Resume checkpoint: {scan.next_cursor_url}")
        return 0 if scan.status.value in ("complete", "capped", "partial") else 1


def cmd_enroll(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    email = (args.email or "").strip()
    provider = getattr(args, "provider", "khdiamond") or "khdiamond"
    if provider == "khdiamond" and (not email or "@" not in email):
        print("ERROR: a valid email is required for KhDiamond")
        return 1
    if not email:
        print("ERROR: a valid username/email is required")
        return 1
    password = getpass(f"Password for {email} ({provider}, not echoed): ").strip()
    if not password:
        print("ERROR: password is required")
        return 1
    with _open_engine(base_dir, cfg) as engine:
        account = engine.accounts.enroll_account(
            email, password, provider=provider, label=args.label
        )
        print(
            f"Enrolled [{account.provider}]: {account.email_masked} "
            f"(vault-ref={'set' if account.vault_ref else 'none'})"
        )
        return 0


def cmd_sync(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    with _open_engine(base_dir, cfg) as engine:
        accounts = engine.accounts.list_accounts()
        if not accounts:
            print("ERROR: no accounts enrolled. Run: kh enroll EMAIL")
            return 1
        target = None
        if args.email:
            target = engine.account_repo.get(args.email) or engine.account_repo.get(
                hash_identifier(args.email)
            )
            if target is None:
                display = mask_email(args.email) if "@" in args.email else args.email
                print(f"ERROR: account not found: {display}")
                return 1
        else:
            target = accounts[0]
        result = engine.library_sync.sync_account(target.id)
        if result.error:
            print(f"Sync failed: {result.error}")
            return 1
        print(
            f"Synced {target.email_masked}: items={result.synced_items} "
            f"access_mappings={result.access_mappings}"
        )
        return 0


def cmd_vault(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    with _open_engine(base_dir, cfg) as engine:
        if args.vault_action == "status":
            vault = engine.vault
            kinds = vault.entry_counts_by_kind()
            total = sum(kinds.values())
            print(f"Vault path : {vault.vault_path}")
            print(f"Key file   : {'present' if vault.key_file.is_file() else 'absent'}")
            print(f"Entries    : {total}")
            for kind, count in sorted(kinds.items()):
                print(f"  {kind:<18}: {count}")
            return 0
    return 1


def cmd_bot(args: argparse.Namespace, cfg, base_dir: Path) -> int:
    from khdiamon.interfaces.telegram import BotConfig, KhDiamondDownloadBot

    if args.bot_action != "run":
        return 1
    try:
        bot_cfg = BotConfig.from_env(
            public_base_url=args.public_url,
            max_upload_mb=args.max_upload_mb,
            poll_timeout=args.poll_timeout,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 1

    with _open_engine(base_dir, cfg) as engine:
        bot = KhDiamondDownloadBot(engine, bot_cfg)
        try:
            if args.once:
                bot.poll_once()
            else:
                bot.run_forever()
        except KeyboardInterrupt:
            pass
        finally:
            bot.stop()
    return 0
