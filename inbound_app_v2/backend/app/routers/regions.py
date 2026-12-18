"""Phase 3 地域定義と比較API。既存APIは変更しない。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..aggregate.indicators import PREFECTURE_NAMES
from ..ingest.registry import SOURCE_CREDIT
from ..regions.compare import COMPARISON_MODES, compare_region
from ..regions.definitions import RegionError
from ..regions.presets import target_se_rate
from .aggregate import SettingsModel, resolve_settings

router = APIRouter(prefix="/api/regions", tags=["regions"])


class CompareRequest(BaseModel):
    dataset_ids: list[str]
    target_id: str | None = None
    target: dict[str, Any] | None = None
    comparison_mode: str = "outside"
    other_region_id: str | None = None
    other_region: dict[str, Any] | None = None
    filters: dict[str, list[Any]] = Field(default_factory=dict)
    settings: SettingsModel | None = None


def _store(request: Request):
    return request.app.state.region_store


def _resolve(request: Request, region_id: str | None,
             inline: dict | None, label: str) -> dict:
    from ..regions.definitions import validate_definition
    if inline:
        return validate_definition(inline)
    if region_id:
        definition = _store(request).get(region_id)
        if definition:
            return definition
        raise HTTPException(404, f"{label}の地域定義が見つからない: {region_id}")
    raise HTTPException(400, f"{label}の地域定義（IDまたは定義本体）が必要である")


@router.get("")
def list_regions(request: Request) -> dict:
    """プリセット＋利用者定義の一覧。都道府県の目標標準誤差率区分を含む。"""
    return {
        "regions": _store(request).list_definitions(),
        "prefectures": [
            {"no": no, "name": name, "target_se_rate": target_se_rate(no)}
            for no, name in enumerate(PREFECTURE_NAMES, start=1)],
        "comparison_modes": COMPARISON_MODES,
        "source_credit": SOURCE_CREDIT,
    }


@router.post("", status_code=201)
def create_region(request: Request, body: dict[str, Any]) -> dict:
    try:
        res = dict(_store(request).create(body))
        res["source_credit"] = SOURCE_CREDIT
        return res
    except RegionError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/import", status_code=201)
def import_region(request: Request, body: dict[str, Any]) -> dict:
    """名前付きJSON（エクスポート形式）の読み込み。IDは新規採番する。"""
    body = dict(body)
    body.pop("id", None)
    body.pop("preset", None)
    try:
        res = dict(_store(request).create(body))
        res["source_credit"] = SOURCE_CREDIT
        return res
    except RegionError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/places")
def search_places(request: Request, q: str = "", prefecture_no: int | None = None,
                  limit: int = 50) -> dict:
    """訪問地リスト（変数リスト由来）から検索する。取り込み済みデータセットの辞書を使う。"""
    registry = request.app.state.registry
    places: list[dict] = []
    source_dataset = None
    for entry in registry.list_datasets():
        schema = registry.load_schema(entry["dataset_id"])
        if schema.get("places"):
            places = schema["places"]
            source_dataset = entry["dataset_id"]
            break
    query = q.strip()
    out = []
    for p in places:
        if prefecture_no and p.get("prefecture_no") != prefecture_no:
            continue
        if query and query not in str(p.get("place_name") or "") \
                and query not in str(p.get("place_code") or ""):
            continue
        out.append(p)
        if len(out) >= max(1, min(limit, 500)):
            break
    return {"places": out, "total_in_dictionary": len(places),
            "source_dataset": source_dataset,
            "note": "" if places else "取り込み済みデータセットがないため訪問地辞書が空である",
            "source_credit": SOURCE_CREDIT}


@router.get("/{region_id}")
def get_region(request: Request, region_id: str) -> dict:
    definition = _store(request).get(region_id)
    if not definition:
        raise HTTPException(404, f"地域定義が見つからない: {region_id}")
    res = dict(definition)
    res["source_credit"] = SOURCE_CREDIT
    return res


@router.get("/{region_id}/export")
def export_region(request: Request, region_id: str) -> dict:
    """名前付きJSONとして書き出す（保存・共有用。個票は含まない）。"""
    definition = _store(request).get(region_id)
    if not definition:
        raise HTTPException(404, f"地域定義が見つからない: {region_id}")
    res = dict(definition)
    res["source_credit"] = SOURCE_CREDIT
    return res


@router.put("/{region_id}")
def update_region(request: Request, region_id: str, body: dict[str, Any]) -> dict:
    try:
        res = dict(_store(request).update(region_id, body))
        res["source_credit"] = SOURCE_CREDIT
        return res
    except RegionError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/{region_id}")
def delete_region(request: Request, region_id: str) -> dict:
    try:
        _store(request).delete(region_id)
    except RegionError as e:
        raise HTTPException(400, str(e)) from e
    return {"deleted": region_id, "source_credit": SOURCE_CREDIT}


@router.post("/compare")
def compare(request: Request, body: CompareRequest) -> dict:
    """対象地域と比較対象の対比表・特色ランキング・周遊構造。"""
    target = _resolve(request, body.target_id, body.target, "対象地域")
    other = None
    if body.comparison_mode == "other_region":
        other = _resolve(request, body.other_region_id, body.other_region, "比較地域")
    settings = resolve_settings(request, body.settings)
    try:
        return compare_region(
            request.app.state.registry, body.dataset_ids, target,
            comparison_mode=body.comparison_mode, other_region=other,
            settings=settings,
            filters=body.filters)
    except RegionError as e:
        raise HTTPException(400, str(e)) from e
