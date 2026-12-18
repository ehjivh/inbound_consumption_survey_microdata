"""Phase 4 時系列分析API。既存APIは変更しない。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..aggregate.core import AggregateSettings
from ..regions.definitions import RegionError, validate_definition
from ..timeseries.service import (TimeSeriesError, analyze_timeseries,
                                  timeseries_catalog)
from .aggregate import SettingsModel

router = APIRouter(prefix="/api/timeseries", tags=["timeseries"])


class TimeSeriesAnalyzeRequest(BaseModel):
    dataset_ids: list[str]
    metrics: list[str] | None = None
    segment: dict[str, list[Any]] = Field(default_factory=dict)
    region_id: str | None = None
    region: dict[str, Any] | None = None
    prefecture_no: int | None = None
    composition_axis: str | None = None
    settings: SettingsModel = Field(default_factory=SettingsModel)


@router.get("/catalog")
def catalog(survey: str = "A1") -> dict:
    """時系列で選択可能な指標・構成軸のカタログ。"""
    return timeseries_catalog(survey=survey)


@router.post("/analyze")
def analyze(request: Request, body: TimeSeriesAnalyzeRequest) -> dict:
    """四半期推移・前年同期比・直前期比（季節性注意）・暦年集計・欠損率推移。"""
    region = None
    if body.region:
        try:
            region = validate_definition(body.region)
        except RegionError as e:
            raise HTTPException(400, str(e)) from e
    elif body.region_id:
        region = request.app.state.region_store.get(body.region_id)
        if not region:
            raise HTTPException(404, f"地域定義が見つからない: {body.region_id}")
    try:
        return analyze_timeseries(
            request.app.state.registry,
            body.dataset_ids,
            metrics=body.metrics,
            segment=body.segment,
            region=region,
            prefecture_no=body.prefecture_no,
            composition_axis=body.composition_axis,
            settings=AggregateSettings(**body.settings.model_dump()),
        )
    except TimeSeriesError as e:
        raise HTTPException(400, str(e)) from e
