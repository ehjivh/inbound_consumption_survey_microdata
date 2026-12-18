"""地域定義の検証と保存（仕様書第3.1節）。

定義は名前付きJSONとして利用者環境内（data_local/regions.json）に保存する。
プリセットは読み取り専用であり、編集・削除はできない（複製して編集する）。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .presets import preset_definitions, target_se_rate


class RegionError(ValueError):
    pass


def _clean_codes(values, field: str) -> list[str]:
    out = []
    for v in values or []:
        s = str(v).strip()
        if not s:
            continue
        if s not in out:
            out.append(s)
    return out


def validate_definition(raw: dict, *, keep_id: str | None = None) -> dict:
    """地域定義を検証・正規化する。構成要素が1つもない定義は受け付けない。"""
    if not isinstance(raw, dict):
        raise RegionError("地域定義はオブジェクトである必要がある")
    name = str(raw.get("name") or "").strip()
    if not name:
        raise RegionError("地域名が空である")
    prefecture_nos = []
    for v in raw.get("prefecture_nos") or []:
        try:
            no = int(v)
        except (TypeError, ValueError):
            raise RegionError(f"都道府県番号が不正: {v}") from None
        if not 1 <= no <= 47:
            raise RegionError(f"都道府県番号は1〜47: {no}")
        if no not in prefecture_nos:
            prefecture_nos.append(no)
    places = []
    seen = set()
    for p in raw.get("places") or []:
        if isinstance(p, str):
            p = {"code": p}
        code = str(p.get("code") or "").strip()
        if not code:
            raise RegionError("訪問地コードが空の項目がある")
        if code in seen:
            continue
        seen.add(code)
        pref = p.get("prefecture_no")
        places.append({
            "code": code,
            "name": str(p.get("name") or code),
            "prefecture_no": int(pref) if pref not in (None, "") else None,
        })
    definition = {
        "id": keep_id or raw.get("id") or f"region:{uuid.uuid4().hex[:12]}",
        "name": name,
        "description": str(raw.get("description") or ""),
        "prefecture_nos": sorted(prefecture_nos),
        "places": places,
        "airport_codes": _clean_codes(raw.get("airport_codes"), "airport_codes"),
        "exclude_place_codes": _clean_codes(raw.get("exclude_place_codes"),
                                            "exclude_place_codes"),
        "must_match_airport_codes": _clean_codes(
            raw.get("must_match_airport_codes"), "must_match_airport_codes"),
        "exclude_if_place_codes": _clean_codes(
            raw.get("exclude_if_place_codes"), "exclude_if_place_codes"),
        "preset": False,
    }
    if not (definition["prefecture_nos"] or definition["places"]
            or definition["airport_codes"]
            or definition["must_match_airport_codes"]):
        raise RegionError(
            "都道府県・訪問地・空港のいずれか1つ以上の構成要素が必要である")
    # 対象都道府県の目標標準誤差率区分（表示用、仕様書第7節）
    prefs = set(definition["prefecture_nos"]) | {
        p["prefecture_no"] for p in places if p["prefecture_no"]}
    definition["prefecture_se_rates"] = [
        {"prefecture_no": no, "target_se_rate": target_se_rate(no)}
        for no in sorted(prefs)]
    return definition


def definition_prefectures(definition: dict) -> list[int]:
    """定義が属する都道府県番号（都道府県指定＋訪問地の所属県）。"""
    prefs = set(definition.get("prefecture_nos") or [])
    prefs |= {p["prefecture_no"] for p in definition.get("places") or []
              if p.get("prefecture_no")}
    return sorted(prefs)


def is_single_prefecture_definition(definition: dict) -> bool:
    """単一都道府県そのものの定義か（市区町村・スポット・空港・除外条件を含まない）。"""
    return (
        len(definition.get("prefecture_nos") or []) == 1
        and not (definition.get("places") or [])
        and not (definition.get("airport_codes") or [])
        and not (definition.get("must_match_airport_codes") or [])
        and not (definition.get("exclude_place_codes") or [])
        and not (definition.get("exclude_if_place_codes") or [])
    )


class RegionStore:
    """利用者定義のJSON保存。プリセットは常に先頭に含める。"""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "regions.json"

    def _load_user(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise RegionError(f"regions.json が壊れている: {e}") from e
        return data.get("regions", [])

    def _save_user(self, regions: list[dict]) -> None:
        self.path.write_text(json.dumps(
            {"regions": regions}, ensure_ascii=False, indent=2),
            encoding="utf-8")

    def list_definitions(self) -> list[dict]:
        return preset_definitions() + self._load_user()

    def get(self, region_id: str) -> dict | None:
        for d in self.list_definitions():
            if d["id"] == region_id:
                return d
        return None

    def create(self, raw: dict) -> dict:
        definition = validate_definition(raw)
        if definition["id"].startswith("preset:"):
            definition["id"] = f"region:{uuid.uuid4().hex[:12]}"
        definition["created_at"] = definition["updated_at"] = \
            datetime.now(timezone.utc).isoformat()
        regions = self._load_user()
        if any(r["id"] == definition["id"] for r in regions):
            raise RegionError(f"同じIDの地域定義が既にある: {definition['id']}")
        regions.append(definition)
        self._save_user(regions)
        return definition

    def update(self, region_id: str, raw: dict) -> dict:
        if region_id.startswith("preset:"):
            raise RegionError("プリセットは編集できない。複製して編集すること")
        regions = self._load_user()
        for i, r in enumerate(regions):
            if r["id"] == region_id:
                definition = validate_definition(raw, keep_id=region_id)
                definition["created_at"] = r.get("created_at")
                definition["updated_at"] = datetime.now(timezone.utc).isoformat()
                regions[i] = definition
                self._save_user(regions)
                return definition
        raise RegionError(f"地域定義が見つからない: {region_id}")

    def delete(self, region_id: str) -> None:
        if region_id.startswith("preset:"):
            raise RegionError("プリセットは削除できない")
        regions = self._load_user()
        kept = [r for r in regions if r["id"] != region_id]
        if len(kept) == len(regions):
            raise RegionError(f"地域定義が見つからない: {region_id}")
        self._save_user(kept)
