"""Interactive shell for Khdiamon Downloader Premium.

The UI is intentionally plain-console: it works over SSH, on Android/Termux,
and in any terminal.  It never prints credentials; account e-mails are always
masked.  Passwords are only read through :func:`getpass` and handed to the
network layer.

The functions in this module are split into small helpers (selection parsing,
formatting, page slicing) so they can be tested without a terminal.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from khdiamon.catalog import (
    CatalogError,
    Movie,
    fetch_catalog,
    filter_movies,
    movie_from_url,
    search_catalog,
)
from khdiamon.queue import (
    QueueError,
    QueueRunner,
    QueueStore,
    RunSummary,
)
from khdiamon.security import mask_email, safe_error_text
from khdiamon.util import sanitize

PAGE_SIZE = 15
_HELP_WIDTH = 68


class SelectionError(ValueError):
    """The user typed a selection range that is not valid."""


# --------------------------------------------------------------------------- #
# Pure helpers (unit-testable)
# --------------------------------------------------------------------------- #


def parse_selection(spec: str, count: int) -> list[int]:
    """Parse ``1,3-5`` style selections into sorted 1-based positions.

    ``all``/``*`` selects everything; empty/``none`` selects nothing.  Out of
    range or malformed tokens raise :class:`SelectionError` rather than
    silently selecting the wrong movies.
    """
    text = (spec or "").strip().lower()
    if not text or text in ("none", "q", "quit", "back"):
        return []
    if text in ("all", "*"):
        return list(range(1, count + 1))
    chosen = set()
    for token in re.split(r"[,\s]+", text):
        if not token:
            continue
        match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", token)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                raise SelectionError(f"invalid range: {token}")
            for position in range(start, end + 1):
                if position < 1 or position > count:
                    raise SelectionError(
                        f"selection {position} is outside 1-{count}"
                    )
                chosen.add(position)
            continue
        if not token.isdigit():
            raise SelectionError(f"invalid selection: {token}")
        position = int(token)
        if position < 1 or position > count:
            raise SelectionError(f"selection {position} is outside 1-{count}")
        chosen.add(position)
    return sorted(chosen)


def account_line(index: int, account: Any, active_email: str | None = None) -> str:
    """Format one account without exposing its password or full e-mail."""
    mark = "*" if active_email and account.email == active_email else " "
    state = "on " if getattr(account, "enabled", True) else "off"
    status = getattr(account, "status", "unknown") or "unknown"
    masked = mask_email(getattr(account, "email", ""))
    return f"  [{index:>3}]{mark} {masked:<34} pool={state} status={status}"


def movie_line(index: int, movie: Movie) -> str:
    year = f" ({movie.year})" if movie.year else ""
    return f"  [{index:>4}] {sanitize(movie.title, 90)}{year}"


def page_slice(items: Sequence[Any], page: int, page_size: int = PAGE_SIZE) -> tuple[list[Any], int, int]:
    """Return ``(page_items, page, total_pages)`` with page clamped to range."""
    if page_size < 1:
        raise ValueError("page_size must be >= 1")
    total_pages = max(1, (len(items) + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    return list(items[start:start + page_size]), page, total_pages


def help_text() -> str:
    return (
        "\n" + "=" * _HELP_WIDTH + "\n"
        "  KHDIAMON HELP\n" + "=" * _HELP_WIDTH + "\n"
        "Catalog\n"
        "  Browse the complete public /movies/ catalog.  Pages are discovered\n"
        "  dynamically, so new movies appear automatically.  Search uses the\n"
        "  site's own search and local filters work on the downloaded list.\n"
        "\n"
        "Selecting movies\n"
        "  Selections accept: 3   1,4,9   2-6   1 3 7   all\n"
        "  Selected movies are added to a persistent queue; duplicates are\n"
        "  reported and never queued twice.\n"
        "\n"
        "Queue\n"
        "  Movies run one at a time.  Each movie is verified before the next\n"
        "  starts.  Retries are bounded; a permanently failed movie never\n"
        "  blocks the rest.  Pause, resume, cancel, retry and remove are\n"
        "  available in the queue menu.  Segment downloads resume from the\n"
        "  per-account state directory.\n"
        "\n"
        "Accounts\n"
        "  Every enabled account with a credential participates in the pool.\n"
        "  Accounts can be enabled/disabled, verified, switched and removed.\n"
        "  Only configured accounts are used; access controls are never\n"
        "  bypassed.  Account e-mails are masked on screen.\n"
        "\n"
        "Credentials\n"
        "  Passwords are never displayed or logged.  Explicitly added\n"
        "  accounts are stored in plaintext JSON; accounts.txt is attached in\n"
        "  memory.  File permissions are best-effort only (Android shared\n"
        "  storage may ignore them).  An encrypted vault is future work.\n"
        "\n"
        "Commands\n"
        "  /help   show this help        /queue  queue controls\n"
        "  /accounts  account pool      /exit   leave the downloader\n"
        + "=" * _HELP_WIDTH
    )


def urls_to_movies(urls: Iterable[str]) -> tuple[list[Movie], list[str]]:
    """Canonicalize user-supplied URLs; return ``(movies, rejected)``."""
    movies: list[Movie] = []
    rejected: list[str] = []
    seen = set()
    for raw in urls:
        movie = movie_from_url(raw)
        if movie is None:
            rejected.append(raw)
            continue
        if movie.url in seen:
            continue
        seen.add(movie.url)
        movies.append(movie)
    return movies, rejected


# --------------------------------------------------------------------------- #
# Progress / event formatting
# --------------------------------------------------------------------------- #


class ProgressPrinter:
    """Compact, throttled segment progress for the console."""

    def __init__(self, stream=None, interval: float = 0.5):
        self.stream = stream or sys.stdout
        self.interval = max(0.0, interval)
        self._last = 0.0
        self._last_done = -1

    def __call__(self, done: int, total: int) -> None:
        now = time.monotonic()
        finished = done >= total
        if not finished and now - self._last < self.interval:
            return
        if done == self._last_done and not finished:
            return
        self._last = now
        self._last_done = done
        try:
            self.stream.write(f"\r    segments {done}/{total}")
            if finished:
                self.stream.write("\n")
            self.stream.flush()
        except Exception:  # noqa: BLE001 - a closed console must not kill a job
            pass


def queue_event_printer(stream=None) -> Callable[[dict], None]:
    stream = stream or sys.stdout

    def _write(text: str) -> None:
        try:
            stream.write(text + "\n")
            stream.flush()
        except Exception:  # noqa: BLE001
            pass

    def handler(event: dict) -> None:
        kind = event.get("type")
        if kind == "movie_start":
            _write(
                f"\n[{event.get('index')}/{event.get('total')}] "
                f"{event.get('title')}"
            )
        elif kind == "movie_attempt":
            _write(
                f"  attempt {event.get('attempt')}/{event.get('max_attempts')} "
                f"with {event.get('account')}"
            )
        elif kind == "movie_retry":
            _write(f"  retry: {event.get('error')}")
        elif kind == "movie_done":
            _write(
                f"  OK  {event.get('size_mb', 0):.1f} MB -> {event.get('path')}"
            )
        elif kind == "movie_failed":
            _write(f"  FAILED: {event.get('error')}")
        elif kind == "movie_skipped":
            _write("  SKIP (already downloaded)")
        elif kind == "queue_paused":
            _write(f"  PAUSED ({event.get('reason')})")
        elif kind == "queue_cancelled":
            _write("  CANCELLED")
        elif kind == "queue_error":
            _write(f"  ERROR: {event.get('error')}")

    return handler


def summary_text(summary: RunSummary) -> str:
    parts = [
        f"completed={summary.completed}",
        f"failed={summary.failed}",
        f"skipped={summary.skipped}",
        f"cancelled={summary.cancelled}",
        f"remaining={summary.remaining}",
    ]
    if summary.paused:
        parts.append("paused=yes")
    if summary.fatal:
        parts.append(f"fatal={summary.fatal}")
    return "  ".join(parts)


def _cfg_int(cfg, section: str, key: str, default: int) -> int:
    try:
        return int(cfg.get(section, key, fallback=str(default)))
    except Exception:  # noqa: BLE001
        return default


def _cfg_bool(cfg, section: str, key: str, default: bool) -> bool:
    try:
        return cfg.getboolean(section, key, fallback=default)
    except Exception:  # noqa: BLE001 - malformed optional settings use safe defaults
        return default


def build_runner(
    cfg,
    manager,
    history,
    store: QueueStore,
    *,
    cancel_event: threading.Event | None = None,
    output_dir: str | Path | None = None,
    quality: str | None = None,
    on_event: Callable[[dict], None] | None = None,
    session_factory: Callable[[Any], Any] | None = None,
    progress_stream=None,
    skip_existing: bool | None = None,
) -> QueueRunner:
    """Build the sequential queue runner shared by CLI and interactive mode."""
    from khdiamon.download import download_episode
    from khdiamon.network import (
        BASE_URL,
        UA,
        AuthenticationError,
        make_session,
        resolve_episode,
    )

    if cancel_event is None:
        cancel_event = threading.Event()
    accounts = manager.eligible()
    out_dir = Path(output_dir or cfg.get("general", "output_dir", fallback="downloads"))
    video_quality = quality or cfg.get("general", "quality", fallback="720")
    retry_attempts = max(1, _cfg_int(cfg, "network", "retry_attempts", 4))
    parallel = max(1, _cfg_int(cfg, "network", "parallel_segments", 8))
    timeout = max(1, _cfg_int(cfg, "network", "timeout_seconds", 60))
    keep_ts_after_merge = _cfg_bool(cfg, "behaviour", "keep_ts_after_merge", False)
    use_ffmpeg_concat = (
        _cfg_bool(cfg, "ffmpeg", "enabled", True)
        and _cfg_bool(cfg, "behaviour", "use_ffmpeg_concat", True)
    )
    should_skip_existing = (
        _cfg_bool(cfg, "behaviour", "skip_existing", True)
        if skip_existing is None else bool(skip_existing)
    )
    max_attempts = max(1, min(len(accounts) or 1, max(2, retry_attempts)))

    def _account_result(email: str, ok: bool) -> None:
        try:
            manager.mark_auth(email, ok)
        except Exception:  # noqa: BLE001 - health tracking is not critical path
            pass

    def _session(account):
        try:
            if session_factory is not None:
                return session_factory(account)
            return make_session(account.email, account.password)
        except AuthenticationError:
            _account_result(account.email, False)
            raise

    def _download(episode, dest, email):
        # The resolver and the segment transfer must use the same stream
        # authorization context.  Previously the token was extracted but
        # silently dropped before segment requests were made.
        headers = {
            "Referer": episode.get("embed_referer") or BASE_URL + "/",
            "Origin": BASE_URL,
            "User-Agent": UA,
        }
        token = episode.get("stream_token")
        if token:
            headers["X-Stream-Token"] = str(token)
        return download_episode(
            episode,
            dest,
            email,
            headers=headers,
            parallel=parallel,
            retries=retry_attempts,
            timeout=timeout,
            on_seg=ProgressPrinter(progress_stream),
            cancel_event=cancel_event,
            use_ffmpeg_concat=use_ffmpeg_concat,
            keep_segments=keep_ts_after_merge,
        )

    def _already(item) -> bool:
        if history is None:
            return False
        return any(
            history.is_done(item.movie_id, account.email, video_quality)
            for account in accounts
        )

    return QueueRunner(
        store,
        accounts,
        resolve_episode,
        _download,
        output_dir=out_dir,
        quality=video_quality,
        max_attempts=max_attempts,
        retry_delay=1.0,
        session_factory=_session,
        history=history,
        on_event=on_event,
        account_result=_account_result,
        already_done=_already if should_skip_existing else None,
        cancel_event=cancel_event,
    )


# --------------------------------------------------------------------------- #
# Interactive application
# --------------------------------------------------------------------------- #


class InteractiveApp:
    def __init__(
        self,
        cfg,
        manager,
        history,
        *,
        store: QueueStore | None = None,
        session_factory: Callable[[Any], Any] | None = None,
        input_func: Callable[[str], str] = input,
        output: Callable[[str], None] = print,
        page_size: int = PAGE_SIZE,
    ):
        self.cfg = cfg
        self.mgr = manager
        self.history = history
        self.store = (
            store if store is not None
            else QueueStore(Path(manager._path).parent / "queue.json")
        )
        self.session_factory = session_factory
        self.input = input_func
        self.out = output
        self.page_size = max(1, page_size)
        self._catalog_cache: list[Movie] | None = None

    # -- input / display helpers -----------------------------------------
    def ask(self, prompt: str) -> str:
        try:
            return self.input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            return "/exit"

    def line(self, text: str = "") -> None:
        self.out(text)

    def header(self, title: str) -> None:
        self.line("\n" + "=" * _HELP_WIDTH)
        self.line(f"  {title}")
        self.line("=" * _HELP_WIDTH)

    @property
    def active_email(self) -> str | None:
        acc = self.mgr.active()
        return acc.email if acc else None

    # -- session creation -------------------------------------------------
    def _catalog_session(self):
        if self.session_factory is not None:
            active = self.mgr.active()
            if active is not None:
                return self.session_factory(active)
            return self.session_factory(None)
        from khdiamon.network import make_session

        active = self.mgr.active()
        if active is not None and active.password:
            return make_session(active.email, active.password)
        return make_session()

    def _download_session(self, account):
        if self.session_factory is not None:
            return self.session_factory(account)
        from khdiamon.network import make_session

        return make_session(account.email, account.password)

    # -- main loop --------------------------------------------------------
    def run(self) -> int:
        self._attach_credentials()
        while True:
            self._render_home()
            choice = self.ask("Select an option: ")
            if choice in ("1", "browse"):
                self._browse_catalog()
            elif choice in ("2", "search"):
                self._search_catalog()
            elif choice in ("3", "url"):
                self._add_urls()
            elif choice in ("4", "download", "run"):
                self._run_queue()
            elif choice in ("5", "queue"):
                self._queue_menu()
            elif choice in ("6", "accounts"):
                self._accounts_menu()
            elif choice in ("7", "history"):
                self._show_history()
            elif choice in ("8", "/help", "help", "?"):
                self.line(help_text())
            elif choice in ("9", "/exit", "exit", "q", "quit"):
                self.line("Goodbye.")
                return 0
            else:
                self.line("Unknown option. Type /help.")

    def _attach_credentials(self) -> None:
        try:
            rel = self.cfg.get("general", "accounts_file", fallback="accounts.txt")
        except Exception:  # noqa: BLE001
            rel = "accounts.txt"
        candidate = Path(rel)
        if not candidate.is_absolute():
            candidate = Path(self.mgr._path).parent / candidate
        if candidate.exists():
            try:
                self.mgr.attach_credentials_file(candidate)
            except Exception as exc:  # noqa: BLE001
                self.line(f"Could not attach credentials file: {safe_error_text(exc)}")

    def _render_home(self) -> None:
        active = self.mgr.active()
        all_accounts = self.mgr.list()
        enabled = self.mgr.eligible()
        counts = self.store.counts()
        total, ok, fail, mb = self.history.stats()
        self.header(f"KHDIAMON DOWNLOADER PREMIUM  |  v{_version()}")
        self.line(
            f"  Account   : {mask_email(active.email) if active else 'None (add one first)'}"
        )
        self.line(
            f"  Pool      : {len(enabled)} enabled / {len(all_accounts)} configured"
        )
        self.line(
            f"  Queue     : {counts['pending']} pending, {counts['completed']} done, "
            f"{counts['failed']} failed"
        )
        self.line(f"  History   : {total} total, {ok} OK, {fail} FAIL, {mb:.1f} MB")
        self.line("-" * _HELP_WIDTH)
        self.line("[1] Browse complete movie catalog")
        self.line("[2] Search movies")
        self.line("[3] Add movie URL to queue")
        self.line("[4] Download queue (one movie at a time)")
        self.line("[5] Queue preview & controls")
        self.line("[6] Accounts & pool")
        self.line("[7] Download history")
        self.line("[8] /help")
        self.line("[9] Exit")
        self.line("=" * _HELP_WIDTH)

    # -- catalog ----------------------------------------------------------
    def _load_catalog(self, force: bool = False) -> list[Movie] | None:
        if self._catalog_cache is not None and not force:
            return self._catalog_cache
        self.line("\nDiscovering the complete catalog (dynamic pagination)...")
        session = None
        last = {"page": 0, "total": None}

        def on_page(number, _movies, pagination):
            last["page"] = number
            last["total"] = pagination.total
            total = f"/{pagination.total}" if pagination.total else ""
            self.line(f"  page {number}{total}")

        try:
            session = self._catalog_session()
            movies = fetch_catalog(
                session,
                timeout=self._timeout(),
                delay=0.05,
                on_page=on_page,
            )
        except CatalogError as exc:
            self.line(f"Catalog error: {safe_error_text(exc)}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.line(f"Catalog error: {safe_error_text(exc)}")
            return None
        finally:
            close = getattr(session, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        self.line(f"  {len(movies)} movies found.")
        self._catalog_cache = movies
        return movies

    def _browse_catalog(self) -> None:
        movies = self._load_catalog()
        if movies is None:
            return
        self._pick_and_enqueue(movies, title="Browse catalog")

    def _search_catalog(self) -> None:
        query = self.ask("Search query: ")
        if not query:
            return
        self.line(f"Searching for '{query}' ...")
        session = None
        try:
            session = self._catalog_session()
            movies = search_catalog(session, query, timeout=self._timeout())
        except CatalogError as exc:
            self.line(f"Search error: {safe_error_text(exc)}")
            return
        except Exception as exc:  # noqa: BLE001
            self.line(f"Search error: {safe_error_text(exc)}")
            return
        finally:
            close = getattr(session, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        if not movies:
            self.line("No movies found.")
            return
        self._pick_and_enqueue(
            movies, title=f"Search results for '{query}'", allow_filter=False
        )

    def _pick_and_enqueue(
        self, movies: list[Movie], title: str, allow_filter: bool = True
    ) -> None:
        if not movies:
            self.line("Nothing to show.")
            return
        filtered = list(movies)
        query = ""
        page = 1
        while True:
            items, page, pages = page_slice(filtered, page, self.page_size)
            self.header(f"{title}  |  {len(filtered)} movies  |  page {page}/{pages}")
            for offset, movie in enumerate(items, 1):
                position = (page - 1) * self.page_size + offset
                self.line(movie_line(position, movie))
            self.line("-" * _HELP_WIDTH)
            self.line(
                "  n=next  p=prev  g N=goto  s SPEC=queue selection  "
                "v=queue preview" + ("  f TEXT=filter" if allow_filter else "") + "  q=back"
            )
            command = self.ask("Catalog> ")
            if command in ("q", "quit", "back", ""):
                return
            if command in ("n", "next"):
                page += 1
                continue
            if command in ("p", "prev"):
                page -= 1
                continue
            if command in ("v", "view"):
                self._show_queue()
                continue
            if command.startswith("g "):
                target = command[2:].strip()
                if target.isdigit():
                    page = int(target)
                continue
            if allow_filter and command.startswith("f"):
                query = command[1:].strip()
                filtered = filter_movies(movies, query)
                page = 1
                self.line(f"  filter: {len(filtered)} match(es)")
                continue
            if command.startswith("s"):
                spec = command[1:].strip()
                try:
                    chosen = parse_selection(spec, len(filtered))
                except SelectionError as exc:
                    self.line(f"  {exc}")
                    continue
                if not chosen:
                    self.line("  nothing selected")
                    continue
                selected = [filtered[i - 1] for i in chosen]
                self._enqueue(selected)
                continue
            # A bare selection such as "1,3-5" is accepted too.
            try:
                chosen = parse_selection(command, len(filtered))
            except SelectionError as exc:
                self.line(f"  {exc}")
                continue
            if chosen:
                self._enqueue([filtered[i - 1] for i in chosen])

    # -- queue ------------------------------------------------------------
    def _enqueue(self, movies: Iterable[Movie]) -> None:
        added, duplicates = self.store.add_many(movies)
        self.line(
            f"  queued {len(added)} movie(s)"
            + (f"; {duplicates} duplicate(s) ignored" if duplicates else "")
        )
        if added:
            self.line("  Use [5] to preview, then [4] to download.")

    def _add_urls(self) -> None:
        raw = self.ask("Movie URL(s), comma-separated: ")
        if not raw:
            return
        movies, rejected = urls_to_movies(re.split(r"[,\s]+", raw))
        if rejected:
            self.line(f"  rejected {len(rejected)} unauthorized/invalid URL(s):")
            for url in rejected[:5]:
                self.line(f"    {url}")
        if movies:
            self._enqueue(movies)
        self._show_queue()

    def _show_queue(self) -> None:
        self.header("QUEUE PREVIEW")
        if not self.store.items:
            self.line("  (queue is empty)")
            return
        self.line(
            f"  paused={self.store.paused}  "
            f"{self.store.counts()['total']} item(s)"
        )
        for index, item in enumerate(self.store.items, 1):
            account = mask_email(item.account) if item.account else "-"
            extra = ""
            if item.error:
                extra = f"  {sanitize(item.error, 60)}"
            self.line(
                f"  [{index:>3}] {item.status:<10} try={item.attempts} "
                f"{account:<26} {sanitize(item.title, 60)}{extra}"
            )

    def _queue_menu(self) -> None:
        while True:
            self._show_queue()
            self.line("-" * _HELP_WIDTH)
            self.line(
                "  r=run  p=pause  u=resume  c=cancel pending  t=retry failed  "
                "x N=remove  C=clear done  b=back"
            )
            command = self.ask("Queue> ")
            if command in ("b", "back", "q", ""):
                return
            if command in ("r", "run"):
                self._run_queue()
            elif command in ("p", "pause"):
                self.store.pause()
                self.line("  Queue paused. A running movie stops after the current segment batch.")
            elif command in ("u", "resume"):
                self.store.resume()
                self.line("  Queue resumed.")
            elif command in ("c", "cancel"):
                confirm = self.ask("Cancel all pending movies? [y/N]: ").lower()
                if confirm == "y":
                    count = self.store.cancel_pending()
                    self.line(f"  cancelled {count} pending movie(s)")
            elif command in ("t", "retry"):
                count = self.store.reset_failed()
                self.line(f"  retry queued for {count} movie(s)")
            elif command in ("C", "clear"):
                count = self.store.clear_completed()
                self.line(f"  removed {count} completed/skipped item(s)")
            elif command.startswith("x "):
                target = command[2:].strip()
                if target.isdigit() and 1 <= int(target) <= len(self.store.items):
                    item = self.store.items[int(target) - 1]
                    self.store.remove(item.movie_id)
                    self.line(f"  removed {sanitize(item.title, 60)}")
                else:
                    self.line("  invalid queue position")
            else:
                self.line("  unknown queue command")

    def _build_runner(self, cancel_event: threading.Event) -> QueueRunner:
        return build_runner(
            self.cfg,
            self.mgr,
            self.history,
            self.store,
            cancel_event=cancel_event,
            on_event=queue_event_printer(),
            session_factory=self._download_session if self.session_factory else None,
        )

    def _run_queue(self) -> None:
        if not self.store.items:
            self.line("Queue is empty. Browse or search to add movies.")
            return
        if self.store.paused:
            self.store.resume()
            self.line("  Queue was paused; resuming.")
        accounts = self.mgr.eligible()
        if not accounts:
            self.line("ERROR: no enabled account with credentials in the pool.")
            return
        self.line(
            f"\nRunning queue with {len(accounts)} enabled account(s), "
            "one movie at a time..."
        )
        cancel_event = threading.Event()
        runner = self._build_runner(cancel_event)
        try:
            summary = runner.run()
        except KeyboardInterrupt:
            self.store.pause()
            self.line("\n  Interrupted. Queue paused; resume from the queue menu.")
            return
        except QueueError as exc:
            self.line(f"\n  Queue error: {exc}")
            return
        self.line("\nFinal: " + summary_text(summary))
        if self.store.counts()["pending"]:
            self.line("  Pending items remain; run again or inspect the queue.")

    # -- accounts ---------------------------------------------------------
    def _accounts_menu(self) -> None:
        while True:
            accounts = self.mgr.list()
            active = self.active_email
            self.header("ACCOUNT POOL")
            if not accounts:
                self.line("  (no accounts configured)")
            for index, account in enumerate(accounts, 1):
                self.line(account_line(index, account, active))
            self.line("-" * _HELP_WIDTH)
            self.line(
                "  [1] add  [2] switch active  [3] enable/disable  "
                "[4] verify active  [5] verify enabled  [6] remove  [7] back"
            )
            choice = self.ask("Accounts> ")
            if choice in ("7", "b", "back", "q", ""):
                return
            if choice == "1":
                email = self.ask("E-mail/username: ")
                if not email:
                    continue
                import getpass

                password = getpass.getpass("Password (not echoed): ").strip()
                if password:
                    self.mgr.add(email, password)
                    self.mgr.use_account(email)
                    self.line(f"  Added and activated {mask_email(email)}")
            elif choice == "2":
                index = self._pick_index(len(accounts), "Switch to account")
                if index is not None:
                    account = accounts[index - 1]
                    self.mgr.use_account(account.email)
                    self.line(f"  Active account: {mask_email(account.email)}")
            elif choice == "3":
                spec = self.ask("Toggle pool participation for (numbers/all): ")
                try:
                    chosen = parse_selection(spec, len(accounts))
                except SelectionError as exc:
                    self.line(f"  {exc}")
                    continue
                for index in chosen:
                    account = accounts[index - 1]
                    self.mgr.set_enabled(account.email, not account.enabled)
            elif choice == "4":
                active = self.mgr.active()
                if active is None:
                    self.line("  No active account.")
                    continue
                result = self.mgr.validate_account(active.email)
                self.line(f"  {mask_email(result.email)}: {result.status}")
            elif choice == "5":
                enabled = self.mgr.eligible()
                if not enabled:
                    self.line("  No enabled accounts with credentials.")
                    continue
                self.line(f"  Verifying {len(enabled)} account(s); this may take a while...")
                for index, account in enumerate(enabled, 1):
                    result = self.mgr.validate_account(account.email)
                    self.line(
                        f"  [{index}/{len(enabled)}] {mask_email(result.email)}: "
                        f"{result.status}"
                    )
            elif choice == "6":
                index = self._pick_index(len(accounts), "Remove account")
                if index is not None:
                    account = accounts[index - 1]
                    confirm = self.ask(
                        f"Remove {mask_email(account.email)}? [y/N]: "
                    ).lower()
                    if confirm == "y":
                        self.mgr.remove(account.email)
                        self.line("  Removed.")
            else:
                self.line("  unknown account command")

    def _pick_index(self, count: int, label: str) -> int | None:
        if count < 1:
            return None
        raw = self.ask(f"{label} [1-{count}]: ")
        return int(raw) if raw.isdigit() and 1 <= int(raw) <= count else None

    # -- history ----------------------------------------------------------
    def _show_history(self) -> None:
        rows = self.history.recent(20)
        self.header("DOWNLOAD HISTORY")
        if not rows:
            self.line("  (no history)")
            return
        for date, status, title, quality, size_mb, account, _uploaded in rows:
            self.line(
                f"  {date:<19} {status:<5} {quality:<5} "
                f"{(size_mb or 0):>7.1f} MB  {mask_email(account):<26} "
                f"{sanitize(title, 50)}"
            )

    # -- config helpers ---------------------------------------------------
    def _timeout(self) -> int:
        return self._int_config("network", "timeout_seconds", 60)

    def _int_config(self, section: str, key: str, default: int) -> int:
        try:
            return int(self.cfg.get(section, key, fallback=str(default)))
        except Exception:  # noqa: BLE001
            return default


def _version() -> str:
    from khdiamon import __version__

    return __version__


def interactive_ui(
    cfg,
    mgr,
    history,
    *,
    session_factory: Callable[[Any], Any] | None = None,
) -> int:
    """Entry point used by the CLI module and tests."""
    return InteractiveApp(
        cfg,
        mgr,
        history,
        session_factory=session_factory,
    ).run()
