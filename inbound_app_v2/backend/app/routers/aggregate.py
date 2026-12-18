"""Phase 2 集計API。既存 /api/analysis 系とは独立し、既存APIを壊さない。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..aggregate.core import AggregateSettings
from ..aggregate.indicators import indicator_catalog
from ..aggregate.service import GROUP_BY_CHOICES, AggregateError, aggregate_indicators
from ..ingest.registry import SOURCE_CREDIT
from ..settings import SettingsError, validate_settings

router = APIRouter(prefix="/api/aggregate", tags=["aggregate"])


class SettingsModel(BaseModel):
    """リクエスト上書き用設定。省略された項目は永続化設定を引き継ぐ。"""
    weighted: bool | None = None
    small_n_threshold: int | None = None
    small_n_mode: Literal["warn", "suppress"] | None = None
    missing_rate_threshold: float | None = None


def resolve_settings(request: Request,
                     override: SettingsModel | None) -> AggregateSettings:
    """リクエストに settings が無ければ永続化設定を使い、指定項目のみ上書き検証する。"""
    base = request.app.state.settings_store.load()
    if override is None:
        return base
    raw = override.model_dump(exclude_none=True)
    if not raw:
        return base
    try:
        return validate_settings(raw, base=base)
    except SettingsError as e:
        raise HTTPException(400, str(e)) from e


class IndicatorsRequest(BaseModel):
    dataset_ids: list[str]
    filters: dict[str, list[Any]] = Field(default_factory=dict)
    group_by: str = "none"
    prefecture_no: int | None = None
    settings: SettingsModel | None = None


@router.get("/catalog")
def catalog(survey: str = "A1") -> dict:
    """指標カタログ（算出可能／不能と理由）。"""
    return {"survey": survey, "indicators": indicator_catalog(survey),
            "group_by_choices": GROUP_BY_CHOICES, "source_credit": SOURCE_CREDIT}


@router.post("/indicators")
def indicators(request: Request, body: IndicatorsRequest) -> dict:
    """基本指標セット。全セルに欠損内訳・n・フラグを併記する。"""
    settings = resolve_settings(request, body.settings)
    try:
        return aggregate_indicators(
            request.app.state.registry, body.dataset_ids, filters=body.filters,
            group_by=body.group_by, prefecture_no=body.prefecture_no,
            settings=settings)
    except AggregateError as e:
        raise HTTPException(400, str(e)) from e
