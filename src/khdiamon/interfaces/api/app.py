"""FastAPI app factory for the KhDiamond Premium vNext dashboard & public movie app."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from khdiamon import BASE_DIR, __version__
from khdiamon.core.engine import CoreEngine
from khdiamon.interfaces.api.auth import require_auth
from khdiamon.interfaces.api.deps import init_runtime, shutdown_runtime
from khdiamon.interfaces.api.routes import (
    accounts,
    catalog,
    diagnostics,
    health,
    library,
    media,
    plan,
    queue,
    streaming,
)
from khdiamon.interfaces.api.routes import auth as auth_routes

logger = logging.getLogger("khdiamon.interfaces.api.app")

DEFAULT_DB_PATH = Path(BASE_DIR) / "data" / "khdiamond.db"
DEFAULT_DOWNLOAD_ROOT = Path(BASE_DIR) / "KhDiamond_Library"


def _resolve_token(token: str | None) -> str | None:
    for candidate in (
        token,
        os.environ.get("KHDIAMOND_API_TOKEN"),
        os.environ.get("KHDIAMON_API_TOKEN"),
        os.environ.get("KHD_API_TOKEN"),
    ):
        if candidate and candidate.strip():
            return candidate.strip()
    return None


def _env_truthy(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def create_app(
    *,
    db_path: Path | str | None = None,
    library_root: Path | str | None = None,
    download_root: Path | str | None = None,
    vault_path: Path | str | None = None,
    token: str | None = None,
    engine: CoreEngine | None = None,
    frontend_dist: Path | str | None = None,
) -> FastAPI:
    """Build the dashboard & public movie API application."""
    env_db = os.environ.get("KHDIAMOND_DB_PATH") or os.environ.get("KHDIAMON_DB_PATH")
    env_lib = (
        os.environ.get("KHDIAMOND_LIBRARY_ROOT")
        or os.environ.get("KHDIAMOND_DOWNLOAD_ROOT")
        or os.environ.get("KHDIAMON_LIBRARY_ROOT")
    )
    resolved_db_path = Path(db_path or env_db or str(DEFAULT_DB_PATH)).expanduser()
    resolved_download_root = Path(
        library_root or download_root or env_lib or str(DEFAULT_DOWNLOAD_ROOT)
    ).expanduser()

    if vault_path is not None:
        resolved_vault_path: Path | None = Path(vault_path).expanduser()
    elif db_path is not None or env_db:
        resolved_vault_path = resolved_db_path.parent / "vault.json"
    else:
        resolved_vault_path = None

    resolved_token = _resolve_token(token)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if engine is not None:
            active_engine = engine
            init_runtime(engine=active_engine, token=resolved_token, owns_engine=False)
        else:
            resolved_db_path.parent.mkdir(parents=True, exist_ok=True)
            resolved_download_root.mkdir(parents=True, exist_ok=True)
            backup_dir = resolved_db_path.parent / "backups"
            active_engine = CoreEngine(
                db_path=resolved_db_path,
                library_root=resolved_download_root,
                vault_path=resolved_vault_path,
                backup_dir=backup_dir,
            )
            init_runtime(engine=active_engine, token=resolved_token, owns_engine=True)
            # Recover interrupted in-flight jobs automatically on real server boot
            try:
                recovered = active_engine.queue.recover_on_startup()
                if recovered:
                    logger.info("recovered %d interrupted job(s) on startup", recovered)
            except Exception:  # noqa: BLE001
                logger.warning("startup queue recovery skipped", exc_info=True)

            if _env_truthy("KHDIAMOND_AUTO_WORKER", default=False):
                try:
                    active_engine.runner.start(once=False)
                except Exception:  # noqa: BLE001
                    logger.warning("auto-worker start failed", exc_info=True)
        try:
            yield
        finally:
            shutdown_runtime()

    enable_docs = _env_truthy("KHDIAMOND_ENABLE_API_DOCS", default=False)
    app = FastAPI(
        title="KhDiamond Premium vNext",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )

    @app.middleware("http")
    async def security_and_anonymity_headers(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001
            logger.exception("unhandled request error on %s", request.url.path)
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error"},
            )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), interest-cohort=()",
        )
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        if "server" in response.headers:
            del response.headers["server"]
        if "x-powered-by" in response.headers:
            del response.headers["x-powered-by"]
        return response

    cors_origins_env = os.environ.get("KHDIAMOND_CORS_ORIGINS", "").strip()
    if cors_origins_env:
        allow_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]
        allow_origin_regex = None
    else:
        allow_origins = [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:4173",
            "http://localhost:4173",
            "http://127.0.0.1:8790",
            "http://localhost:8790",
            "http://127.0.0.1:8791",
            "http://localhost:8791",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ]
        # Allow phones/tablets on local Termux Wi-Fi / hotspot LAN seamlessly
        allow_origin_regex = (
            r"^https?://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|"
            r"192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$"
        )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_origin_regex=allow_origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Range", "If-None-Match"],
        expose_headers=[
            "Content-Range",
            "Accept-Ranges",
            "Content-Disposition",
            "Content-Length",
            "ETag",
            "X-KhDiamond-Resolved-Quality",
            "X-KhDiamond-Available-Qualities",
            "X-KhDiamond-Stream-Cache",
        ],
    )

    # Unauthenticated health endpoint at both /health (contract) and /api/v1/health (compat)
    app.include_router(health.router)
    app.include_router(health.router, prefix="/api/v1")

    # Public routes (browsing, watching, streaming, fast downloads, admin unlock check)
    # Mutations inside catalog/media/library enforce require_auth per-endpoint.
    app.include_router(auth_routes.router, prefix="/api/v1")
    app.include_router(streaming.router, prefix="/api/v1")
    app.include_router(catalog.router, prefix="/api/v1")
    app.include_router(media.router, prefix="/api/v1")
    app.include_router(library.router, prefix="/api/v1")

    # Admin-protected routes (require password 1122 unlock token OR API bearer token)
    protected = [Depends(require_auth)]
    app.include_router(diagnostics.router, prefix="/api/v1", dependencies=protected)
    app.include_router(accounts.router, prefix="/api/v1", dependencies=protected)
    app.include_router(plan.router, prefix="/api/v1", dependencies=protected)
    app.include_router(queue.router, prefix="/api/v1", dependencies=protected)

    dist_dir: Path | None = None
    if frontend_dist is not None:
        cand = Path(frontend_dist).expanduser()
        if (cand / "index.html").is_file():
            dist_dir = cand

    if dist_dir is not None:
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        _html_headers = {"Cache-Control": "no-cache, must-revalidate"}

        @app.get("/", include_in_schema=False)
        def spa_root():
            return FileResponse(dist_dir / "index.html", headers=_html_headers)

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str):
            from fastapi import HTTPException

            if full_path.startswith("api/") or full_path == "api" or full_path == "health":
                raise HTTPException(status_code=404, detail="Not found")
            candidate_file = (dist_dir / full_path).resolve()
            try:
                candidate_file.relative_to(dist_dir.resolve())
            except ValueError as exc:
                raise HTTPException(status_code=404, detail="Not found") from exc
            if candidate_file.is_file():
                hdrs = (
                    _html_headers
                    if candidate_file.name == "index.html"
                    else {"Cache-Control": "public, max-age=86400"}
                )
                return FileResponse(candidate_file, headers=hdrs)
            return FileResponse(dist_dir / "index.html", headers=_html_headers)
    else:

        @app.get("/")
        def root() -> dict:
            return {
                "service": "khdiamond-vnext",
                "version": __version__,
                "health": "/health",
                "api_prefix": "/api/v1",
            }

    return app
