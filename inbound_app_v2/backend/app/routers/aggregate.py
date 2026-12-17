"""Phase 2 集計API。既存 /api/analysis 系とは独立し、既存APIを壊さない。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..aggregate.core import AggregateSettings
from ..aggregate.indicators import indicator_catalog
from ..aggregate.service import GROUP_BY_CHOICES, AggregateError, aggregate_indicators
from ..ingest.registry import SOURCE_CREDIT

router = APIRouter(prefix="/api/aggregate", tags=["aggregate"])


class SettingsModel(BaseModel):
    weighted: bool = True
    small_n_threshold: int = 30
    small_n_mode: Literal["warn", "suppress"] = "warn"
    missing_rate_threshold: float = 0.10


class IndicatorsRequest(BaseModel):
    dataset_ids: list[str]
    filters: dict[str, list[Any]] = Field(default_factory=dict)
    group_by: str = "none"
    prefecture_no: int | None = None
    settings: SettingsModel = Field(default_factory=SettingsModel)


@router.get("/catalog")
def catalog(survey: str = "A1") -> dict:
    """指標カタログ（算出可能／不能と理由）。"""
    return {"survey": survey, "indicators": indicator_catalog(survey),
            "group_by_choices": GROUP_BY_CHOICES, "source_credit": SOURCE_CREDIT}


@router.post("/indicators")
def indicators(request: Request, body: IndicatorsRequest) -> dict:
    """基本指標セット。全セルに欠損内訳・n・フラグを併記する。"""
    try:
        return aggregate_indicators(
            request.app.state.registry, body.dataset_ids, filters=body.filters,
            group_by=body.group_by, prefecture_no=body.prefecture_no,
            settings=AggregateSettings(**body.settings.model_dump()))
    except AggregateError as e:
        raise HTTPException(400, str(e)) from e
