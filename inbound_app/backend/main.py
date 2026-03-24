"""
main.py
=======
FastAPI アプリケーション エントリポイント。

起動方法::

    uvicorn main:app --reload --port 8000

"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from routers import analysis, overview, settings, upload

# ── ロガー設定 ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)

# ── FastAPI アプリ ──────────────────────────────────────────
app = FastAPI(
    title="インバウンド消費動向 可視化システム API",
    description=(
        "観光庁「インバウンド消費動向調査」個票データの高速集計・"
        "セグメンテーション API。DuckDB によるウエイトバック集計を提供する。"
    ),
    version="1.0.0",
)

# ── CORS（開発時は全許可、本番は Electron origin に絞る） ──
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── ルーター登録 ────────────────────────────────────────────
app.include_router(upload.router)
app.include_router(settings.router)
app.include_router(analysis.router)
app.include_router(overview.router)


@app.get("/api/health")
def health_check():
    """ヘルスチェックエンドポイント。"""
    return {"status": "ok", "version": "1.0.0"}


# ── フロントエンド静的ファイルの配信 ────────────────────────
FRONTEND_DIST = Path(__file__).parent.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
    logger.info("フロントエンド配信: %s", FRONTEND_DIST)
else:
    logger.warning(
        "frontend/dist が存在しません。"
        "'cd frontend && npm run build' を実行してください。"
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
