"""
routers/settings.py
===================
segment_rules.json の読み書き（GET / PUT）エンドポイント。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

import duckdb
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from database import A1_PARQUET, B1_PARQUET, B2_PARQUET, BACKEND_DIR
from sql_generator import RULES_PATH, build_case_when, load_rules, save_rules

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/settings", tags=["settings"])

# places.json のパス（ワークスペースルート data/metadata/ または inbound_app/data/metadata/）
_PLACES_CANDIDATES = [
    BACKEND_DIR.parent.parent / "data" / "metadata" / "places.json",  # workspace root
    BACKEND_DIR.parent / "data" / "metadata" / "places.json",          # inbound_app/data
]


# ── Pydantic モデル ──────────────────────────────────────────

class Condition(BaseModel):
    variable: str
    operator: str = "eq"
    value: Any   = ""


class Segment(BaseModel):
    name:       str
    logic:      str                  = "AND"
    conditions: list[Condition]      = Field(default_factory=list)
    color:      Optional[str]           = None


class SegmentRules(BaseModel):
    dmo_name: str                    = "DMO"
    segments: list[Segment]          = Field(default_factory=list)


# ── エンドポイント ───────────────────────────────────────────

@router.get("", response_model=SegmentRules)
def get_settings():
    """現在の segment_rules.json を返す。"""
    return load_rules()


@router.put("", response_model=dict)
def update_settings(rules: SegmentRules):
    """segment_rules.json を更新する。"""
    try:
        save_rules(rules.model_dump())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "ok", "path": str(RULES_PATH)}


@router.get("/places")
def get_places():
    """
    places.json を読み込み、都道府県グループ付きの市区町村一覧を返す。
    セグメント条件の訪問地選択（D1_* 列など）に使用する。
    戻り値:
      {
        "prefectures": [{"id": "1", "name": "北海道", "places": [{"id": "110001", "name": "札幌市"}, ...]}, ...],
        "flat": [{"id": "110001", "name": "札幌市", "prefecture": "北海道", "prefecture_id": "1"}, ...]
      }
    """
    places_path: Optional[Path] = None
    for candidate in _PLACES_CANDIDATES:
        if candidate.exists():
            places_path = candidate
            break

    if places_path is None:
        raise HTTPException(status_code=404, detail="places.json が見つかりません。")

    with places_path.open(encoding="utf-8") as f:
        raw: dict[str, dict] = json.load(f)

    # 都道府県ごとにグループ化
    pref_map: dict[str, dict] = {}  # prefecture_id -> {id, name, places: []}
    flat: list[dict] = []

    for place_id, info in raw.items():
        pref_id   = info.get("prefecture_id", "")
        pref_name = info.get("prefecture", "")
        name      = info.get("name", place_id)

        flat.append({"id": place_id, "name": name, "prefecture": pref_name, "prefecture_id": pref_id})

        if pref_id not in pref_map:
            pref_map[pref_id] = {"id": pref_id, "name": pref_name, "places": []}
        pref_map[pref_id]["places"].append({"id": place_id, "name": name})

    # prefecture_id の数値順にソート
    prefectures = sorted(pref_map.values(), key=lambda p: int(p["id"]) if p["id"].isdigit() else 9999)

    return {"prefectures": prefectures, "flat": flat}
    """現在のルールを基に生成する CASE WHEN SQL を返す（デバッグ用）。"""
    rules = load_rules()
    sql   = build_case_when(rules)
    return {"sql": sql, "dmo_name": rules.get("dmo_name")}


@router.get("/columns")
def get_columns():
    """
    アップロード済み Parquet ファイルの列名一覧を返す。
    セグメント条件の変数名選択に使用する。
    戻り値: { "A1": [...], "B1": [...], "B2": [...], "all": [...] }
    """
    result: dict[str, list[str]] = {}
    # メタ列（自動付与した列）は除外する
    META_COLS = {"survey_year", "survey_quarter", "survey_type", "itinerary_path"}

    for name, path in [("A1", A1_PARQUET), ("B1", B1_PARQUET), ("B2", B2_PARQUET)]:
        if not path.exists():
            result[name] = []
            continue
        try:
            con = duckdb.connect()
            cols = con.execute(
                f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet('{path}') LIMIT 0)"
            ).fetchall()
            result[name] = sorted(
                [c[0] for c in cols if c[0] not in META_COLS],
                key=lambda x: x.lower(),
            )
        except Exception as e:
            logger.warning("列名取得失敗 %s: %s", name, e)
            result[name] = []

    # 全種別の和集合
    all_cols = sorted(
        {c for cols in result.values() for c in cols},
        key=lambda x: x.lower(),
    )
    result["all"] = all_cols
    return result
