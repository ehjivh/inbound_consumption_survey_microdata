"""Phase 5 設定API（GET / PUT /api/settings）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..ingest.registry import SOURCE_CREDIT
from ..settings import SettingsError, default_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _store(request: Request):
    return request.app.state.settings_store


@router.get("")
def get_settings(request: Request) -> dict:
    """現在の永続化設定と既定値を返す。"""
    current = _store(request).load()
    return {
        "settings": current.to_dict(),
        "defaults": default_settings().to_dict(),
        "source_credit": SOURCE_CREDIT,
    }


@router.put("")
def put_settings(request: Request, body: dict[str, Any]) -> dict:
    """設定を検証して data_local/settings.json へ永続化する。範囲外は400。"""
    try:
        saved = _store(request).save(body)
    except SettingsError as e:
        raise HTTPException(400, str(e)) from e
    return {
        "settings": saved.to_dict(),
        "defaults": default_settings().to_dict(),
        "source_credit": SOURCE_CREDIT,
    }
