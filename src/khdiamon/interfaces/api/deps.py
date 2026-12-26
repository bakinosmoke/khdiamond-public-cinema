"""Shared FastAPI dependencies for the vNext dashboard API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from khdiamon.core.engine import CoreEngine


@dataclass
class ApiRuntime:
    engine: CoreEngine
    token: str | None = None
    owns_engine: bool = True
    worker: Any = None
    worker_thread: Any = None


_runtime: ApiRuntime | None = None


def init_runtime(
    *,
    engine: CoreEngine,
    token: str | None = None,
    owns_engine: bool = True,
) -> ApiRuntime:
    global _runtime
    _runtime = ApiRuntime(engine=engine, token=token, owns_engine=owns_engine)
    return _runtime


def shutdown_runtime() -> None:
    global _runtime
    if _runtime is not None:
        worker = getattr(_runtime, "worker", None)
        if worker is not None:
            try:
                worker.stop()
            except Exception:  # noqa: BLE001
                pass
        thread = getattr(_runtime, "worker_thread", None)
        if thread is not None:
            try:
                thread.join(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        try:
            if _runtime.owns_engine:
                _runtime.engine.close()
        finally:
            _runtime = None


def get_runtime() -> ApiRuntime:
    if _runtime is None:
        raise RuntimeError("API runtime not initialized")
    return _runtime


def get_engine() -> CoreEngine:
    return get_runtime().engine
