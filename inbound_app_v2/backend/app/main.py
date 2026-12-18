from __future__ import annotations

import hmac
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .datastore import DataStore
from .ingest.registry import SOURCE_CREDIT, DatasetRegistry
from .regions.definitions import RegionStore
from .routers.aggregate import router as aggregate_router
from .routers.analysis import router as analysis_router
from .routers.datasets import router as datasets_router
from .routers.exports import router as exports_router
from .routers.ingest import router as ingest_router
from .routers.people import router as people_router
from .routers.regions import router as regions_router
from .routers.settings import router as settings_router
from .routers.system import router as system_router
from .routers.timeseries import router as timeseries_router
from .settings import SettingsStore

TAURI_ALLOWED_ORIGINS: list[str] = [
    "tauri://localhost",
    "https://tauri.localhost",
    "http://tauri.localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def _resolve_project_root() -> Path:
    """Resolve resource root (handles PyInstaller frozen bundles via sys._MEIPASS)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[2]


def _resolve_data_dir(project_root: Path, data_dir: str | Path | None = None) -> Path:
    """Resolve writable data directory (INBOUND_DATA_DIR overrides default data_local)."""
    if data_dir is not None and str(data_dir).strip():
        return Path(data_dir)
    env_dir = os.environ.get("INBOUND_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return project_root / "data_local"


def _extract_request_token(request: Request) -> str | None:
    """Extract token from X-API-Token header or Authorization: Bearer header."""
    header_token = request.headers.get("X-API-Token")
    if header_token:
        return header_token.strip()
    auth = request.headers.get("Authorization", "")
    if auth:
        parts = auth.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    return None


class ApiTokenAuthMiddleware(BaseHTTPMiddleware):
    """Reject /api/ requests without a matching token when INBOUND_API_TOKEN is set."""

    def __init__(self, app, expected_token: str) -> None:
        super().__init__(app)
        self.expected_token = expected_token

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if request.method != "OPTIONS" and (path == "/api" or path.startswith("/api/")):
            provided = _extract_request_token(request)
            if not provided or not hmac.compare_digest(provided, self.expected_token):
                return JSONResponse(
                    status_code=401,
                    content={
                        "detail": "APIトークンが無効または未指定です。",
                        "source_credit": SOURCE_CREDIT,
                    },
                )
        return await call_next(request)


def create_app(
    *,
    api_token: str | None = None,
    data_dir: str | Path | None = None,
) -> FastAPI:
    app = FastAPI(
        title="インバウンド消費動向調査 可視化API",
        version="0.1.0",
        description="ローカル完結型のCSV統合・分析API",
    )

    resolved_token = (
        api_token if api_token is not None else os.environ.get("INBOUND_API_TOKEN", "")
    ).strip()

    # Starlette executes the last-added middleware outermost, so add auth first
    # and CORSMiddleware second to ensure preflight and 401 responses get CORS headers.
    if resolved_token:
        app.add_middleware(ApiTokenAuthMiddleware, expected_token=resolved_token)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=TAURI_ALLOWED_ORIGINS,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-API-Token", "Authorization", "Accept"],
        )
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    project_root = _resolve_project_root()
    resolved_data_dir = _resolve_data_dir(project_root, data_dir=data_dir)
    app.state.data_dir = resolved_data_dir
    app.state.store = DataStore(project_root=project_root)
    app.state.registry = DatasetRegistry(
        resolved_data_dir,
        respect_env=(data_dir is None),
    )
    app.state.region_store = RegionStore(app.state.registry.root)
    app.state.settings_store = SettingsStore(app.state.registry.root)

    app.include_router(system_router)
    app.include_router(datasets_router)
    app.include_router(analysis_router)
    app.include_router(exports_router)
    app.include_router(ingest_router)
    app.include_router(aggregate_router)
    app.include_router(regions_router)
    app.include_router(people_router)
    app.include_router(timeseries_router)
    app.include_router(settings_router)

    @app.get("/")
    def root() -> dict[str, str]:
        return {
            "message": "インバウンド可視化APIが起動中です",
            "source_credit": SOURCE_CREDIT,
        }

    return app


app = create_app()
