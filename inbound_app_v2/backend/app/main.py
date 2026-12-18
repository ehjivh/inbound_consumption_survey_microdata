from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .datastore import DataStore
from .ingest.registry import SOURCE_CREDIT, DatasetRegistry
from .routers.aggregate import router as aggregate_router
from .routers.analysis import router as analysis_router
from .routers.datasets import router as datasets_router
from .routers.exports import router as exports_router
from .regions.definitions import RegionStore
from .routers.ingest import router as ingest_router
from .routers.people import router as people_router
from .routers.regions import router as regions_router
from .routers.settings import router as settings_router
from .routers.system import router as system_router
from .routers.timeseries import router as timeseries_router
from .settings import SettingsStore


def create_app() -> FastAPI:
    app = FastAPI(
        title="インバウンド消費動向調査 可視化API",
        version="0.1.0",
        description="ローカル完結型のCSV統合・分析API",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    project_root = Path(__file__).resolve().parents[2]
    app.state.store = DataStore(project_root=project_root)
    app.state.registry = DatasetRegistry(project_root / "data_local")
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
