"""Phase 4 人ベース分析API。既存APIは変更しない。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..aggregate.core import AggregateSettings
from ..people.segments import (PeopleError, analyze_person, axis_catalog,
                               compare_people)
from .aggregate import SettingsModel

router = APIRouter(prefix="/api/people", tags=["people"])


class PersonProfileRequest(BaseModel):
    dataset_ids: list[str]
    segment: dict[str, list[Any]] = Field(default_factory=dict)
    label: str | None = None
    prefecture_no: int | None = None
    settings: SettingsModel = Field(default_factory=SettingsModel)


class PersonCompareRequest(BaseModel):
    dataset_ids: list[str]
    segment_a: dict[str, list[Any]] = Field(default_factory=dict)
    segment_b: dict[str, list[Any]] = Field(default_factory=dict)
    label_a: str | None = None
    label_b: str | None = None
    prefecture_no: int | None = None
    settings: SettingsModel = Field(default_factory=SettingsModel)


@router.get("/axes")
def get_axes(request: Request, dataset_id: str | None = None,
             survey: str | None = None) -> dict:
    """セグメント軸のカタログ（軸名・日本語ラベル・選択肢一覧）。"""
    try:
        return axis_catalog(request.app.state.registry,
                            dataset_id=dataset_id, survey=survey)
    except PeopleError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/profile")
def profile(request: Request, body: PersonProfileRequest) -> dict:
    """単一セグメントの人ベース集計（基本指標・費目・買物16区分・娯楽12区分・訪問先・満足度）。"""
    try:
        return analyze_person(
            request.app.state.registry,
            body.dataset_ids,
            segment=body.segment,
            label=body.label,
            prefecture_no=body.prefecture_no,
            settings=AggregateSettings(**body.settings.model_dump()),
        )
    except PeopleError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/compare")
def compare(request: Request, body: PersonCompareRequest) -> dict:
    """2セグメント間の比較（差・比・構成比差pt・欠損率差・警告フラグ）。"""
    try:
        return compare_people(
            request.app.state.registry,
            body.dataset_ids,
            segment_a=body.segment_a,
            segment_b=body.segment_b,
            label_a=body.label_a,
            label_b=body.label_b,
            prefecture_no=body.prefecture_no,
            settings=AggregateSettings(**body.settings.model_dump()),
        )
    except PeopleError as e:
        raise HTTPException(400, str(e)) from e
