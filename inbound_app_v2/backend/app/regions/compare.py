"""地域比較（仕様書第3.3節・第4節）: 対比表・特色ランキング・周遊構造。

強み・弱みの自動文章化は行わず、差の大きさと標本の確からしさ
（有効n、欠損率、両群の欠損率差）を並べた根拠表までとする。
"""
from __future__ import annotations

import polars as pl

from ..aggregate.core import AggregateSettings
from ..aggregate.indicators import (PREFECTURE_NAMES, DatasetContext,
                                    compute_indicators)
from ..aggregate.service import _needed_columns
from ..ingest.registry import SOURCE_CREDIT, DatasetRegistry
from .definitions import RegionError, definition_prefectures
from .membership import (METHOD_NOTES, PREF_COLUMNS, code_columns,
                         region_columns, region_mask, visited_prefecture_mask,
                         _code_series)

COMPARISON_MODES = ["outside", "nationwide", "other_region", "same_prefecture_other"]

INDICATOR_LABELS = {
    "visitors": "訪問者数（推計母数）", "visit_rate": "訪問率",
    "prefecture_visitors": "都道府県訪問者数",
    "avg_nights": "平均泊数", "avg_stay_days": "平均滞在日数",
    "avg_nights_prefecture": "当該都道府県での平均泊数",
    "spending_total_per_person": "1人当たり旅行支出",
    "spending_travel_per_person": "1人当たり旅行中支出（配分前）",
    "spending_per_night": "1泊当たり支出", "spending_per_day": "1日当たり支出",
    "repeater_rate": "リピーター率",
}
COMPOSITION_LABELS = {
    "composition_nationality": "国籍・地域構成",
    "composition_purpose": "来訪目的構成",
    "composition_companion": "同行者構成",
    "composition_arrangement": "手配方法構成",
    "composition_visit_count": "来訪回数構成",
    "composition_f1": "一番満足した購入商品の構成",
    "composition_f2": "一番満足した飲食の構成",
}


def _is_cell(v) -> bool:
    return isinstance(v, dict) and "value" in v and "n_valid" in v


def _flatten(indicators: dict) -> list[dict]:
    """指標辞書を対比可能な行へ平坦化する。"""
    rows = []
    for key, v in indicators.items():
        if _is_cell(v):
            rows.append({"key": key, "label": INDICATOR_LABELS.get(key, key),
                         "kind": "indicator", "cell": v})
        elif key == "spending_by_category" and isinstance(v, dict):
            for cat_key, entry in v.items():
                if not isinstance(entry, dict):
                    continue
                label = entry.get("label", cat_key)
                for variant in ("package_allocated", "travel_spending"):
                    sub = entry.get(variant)
                    if isinstance(sub, dict):
                        for metric, cell in sub.items():
                            if _is_cell(cell):
                                rows.append({
                                    "key": f"spending.{cat_key}.{variant}.{metric}",
                                    "label": f"{label}（{variant}）{metric}",
                                    "kind": "spending", "cell": cell})
                for metric in ("purchase_rate", "purchaser_unit_price", "mean_all"):
                    if _is_cell(entry.get(metric)):
                        rows.append({"key": f"spending.{cat_key}.{metric}",
                                     "label": f"{label} {metric}",
                                     "kind": "spending", "cell": entry[metric]})
        elif isinstance(v, dict) and v.get("calculable") and "items" in v:
            for item in v["items"]:
                rows.append({
                    "key": f"{key}.{item['code']}",
                    "label": f"{COMPOSITION_LABELS.get(key, key)}: {item['label']}",
                    "kind": "composition", "cell": item["cell"]})
        elif isinstance(v, dict) and v.get("calculable") and "distribution" in v:
            for item in v["distribution"]:
                rows.append({"key": f"{key}.{item['code']}",
                             "label": f"{key}: {item['label']}",
                             "kind": "composition", "cell": item["cell"]})
            for metric in ("top2_rate", "mean_score"):
                if _is_cell(v.get(metric)):
                    rows.append({"key": f"{key}.{metric}", "label": f"{key} {metric}",
                                 "kind": "indicator", "cell": v[metric]})
    return rows


def contrast_rows(target_ind: dict, comparison_ind: dict,
                  settings: AggregateSettings) -> tuple[list[dict], list[dict]]:
    """対比表と特色ランキング（構成比差の絶対値順）を作る。"""
    t_rows = {r["key"]: r for r in _flatten(target_ind)}
    c_rows = {r["key"]: r for r in _flatten(comparison_ind)}
    rows, ranking, ranking_low_n = [], [], []
    for key in sorted(set(t_rows) | set(c_rows)):
        t = t_rows.get(key, {}).get("cell")
        c = c_rows.get(key, {}).get("cell")
        label = (t_rows.get(key) or c_rows.get(key))["label"]
        kind = (t_rows.get(key) or c_rows.get(key))["kind"]
        row = {"key": key, "label": label, "kind": kind,
               "target": t, "comparison": c,
               "diff": None, "ratio": None, "share_diff_points": None,
               "missing_rate_diff": None, "flags": []}
        if t and c:
            if t["value"] is not None and c["value"] is not None:
                row["diff"] = t["value"] - c["value"]
                row["ratio"] = t["value"] / c["value"] if c["value"] else None
                if t.get("unit") == "割合":
                    row["share_diff_points"] = (t["value"] - c["value"]) * 100
            if t.get("missing_rate") is not None and c.get("missing_rate") is not None:
                row["missing_rate_diff"] = t["missing_rate"] - c["missing_rate"]
                if abs(row["missing_rate_diff"]) > settings.missing_rate_threshold:
                    row["flags"].append("両群の欠損率差が大きい（解釈に注意）")
            for cell in (t, c):
                for f in cell.get("flags") or []:
                    if f not in row["flags"]:
                        row["flags"].append(f)
        rows.append(row)
        # 特色ランキング: 構成比・購入率等の割合指標の差で順位付けする
        if row["share_diff_points"] is not None and t and c:
            entry = {
                "key": key, "label": label,
                "target_value": t["value"], "comparison_value": c["value"],
                "share_diff_points": row["share_diff_points"],
                "target_n_valid": t["n_valid"], "comparison_n_valid": c["n_valid"],
                # 順位付けの小標本判定はカテゴリ件数でなく分母の有効nで行う
                "target_denominator_n": t["n_total"] - t["n_unknown"]
                - t["n_not_applicable"] - t["n_blank"],
                "comparison_denominator_n": c["n_total"] - c["n_unknown"]
                - c["n_not_applicable"] - c["n_blank"],
                "target_missing_rate": t.get("missing_rate"),
                "comparison_missing_rate": c.get("missing_rate"),
                "missing_rate_diff": row["missing_rate_diff"],
                "flags": row["flags"],
            }
            if (entry["target_denominator_n"] >= settings.small_n_threshold
                    and entry["comparison_denominator_n"]
                    >= settings.small_n_threshold):
                ranking.append(entry)
            else:
                entry["flags"] = entry["flags"] + ["小標本のため順位付け対象外"]
                ranking_low_n.append(entry)
    ranking.sort(key=lambda e: -abs(e["share_diff_points"]))
    ranking_low_n.sort(key=lambda e: -abs(e["share_diff_points"]))
    for i, e in enumerate(ranking, start=1):
        e["rank"] = i
    return rows, ranking + ranking_low_n


def _weight_values(df: pl.DataFrame, survey: str,
                   settings: AggregateSettings) -> list[float]:
    col = "WEIGHT" if survey == "A1" else "WEIGHT_PH1_CALIB"
    if not settings.weighted or col not in df.columns:
        return [1.0] * df.height
    return df[col].cast(pl.Float64, strict=False).fill_null(0.0).to_list()


def itinerary(df: pl.DataFrame, survey: str, definition: dict,
              target_mask: pl.Series, places: list[dict],
              settings: AggregateSettings, top_n: int = 20) -> dict:
    """周遊構造: 併訪先、前後の訪問地、出入国港、地域内訳。"""
    place_name = {str(p["place_code"]): p.get("place_name")
                  for p in places if p.get("place_code")}
    place_pref = {str(p["place_code"]): p.get("prefecture_no")
                  for p in places if p.get("place_code")}
    target_codes = {p["code"] for p in definition.get("places") or []}
    target_prefs = set(definition_prefectures(definition))
    weights = _weight_values(df, survey, settings)
    code_cols = code_columns(survey, df.columns)
    pref_cols = [c for c in PREF_COLUMNS.get(survey, []) if c in df.columns]
    sequences: list[list[tuple[str | None, int | None]]] = []
    code_series = {c: _code_series(df, c).to_list() for c in code_cols}
    pref_series = {c: df[c].cast(pl.Float64, strict=False).to_list()
                   for c in pref_cols}
    for i in range(df.height):
        seq = []
        for j, c in enumerate(code_cols):
            code = code_series[c][i]
            pref = None
            if j < len(pref_cols):
                pv = pref_series[pref_cols[j]][i]
                pref = int(pv) if pv is not None and pv > 0 else None
            if code or pref:
                seq.append((code, pref if pref is not None
                            else place_pref.get(code or "")))
        sequences.append(seq)

    def is_target(code, pref) -> bool:
        return (code in target_codes) or (pref in target_prefs and bool(target_prefs)
                                          and not target_codes)

    co_visit: dict[str, dict] = {}
    co_pref: dict[int, dict] = {}
    prev_places: dict[str, dict] = {}
    next_places: dict[str, dict] = {}
    internal: dict[str, dict] = {}
    target_idx = [i for i, m in enumerate(target_mask.to_list()) if m]
    total_w = sum(weights[i] for i in target_idx)

    def add(store, key, label, i):
        e = store.setdefault(key, {"key": key, "label": label, "n": 0,
                                   "weighted": 0.0})
        e["n"] += 1
        e["weighted"] += weights[i]

    for i in target_idx:
        seq = sequences[i]
        seen_codes, seen_prefs = set(), set()
        for pos, (code, pref) in enumerate(seq):
            if code and code in target_codes and code not in seen_codes:
                add(internal, code, place_name.get(code, code), i)
            if code and not is_target(code, pref) and code not in seen_codes:
                add(co_visit, code, place_name.get(code, code), i)
            if code:
                seen_codes.add(code)
            if pref and pref not in target_prefs and pref not in seen_prefs:
                add(co_pref, pref, PREFECTURE_NAMES[pref - 1], i)
            if pref:
                seen_prefs.add(pref)
            if is_target(code, pref):
                if pos > 0 and seq[pos - 1][0]:
                    pc = seq[pos - 1][0]
                    add(prev_places, pc, place_name.get(pc, pc), i)
                if pos + 1 < len(seq) and seq[pos + 1][0]:
                    nc = seq[pos + 1][0]
                    add(next_places, nc, place_name.get(nc, nc), i)

    def ranking(store: dict) -> list[dict]:
        out = sorted(store.values(), key=lambda e: -e["weighted"])[:top_n]
        for e in out:
            e["share_of_target"] = e["weighted"] / total_w if total_w else None
            e["small_n"] = e["n"] < settings.small_n_threshold
        return out

    ports = {}
    for key, col in [("exit_port", "FS1"), ("entry_port", "A2_2")]:
        if col in df.columns:
            store: dict[str, dict] = {}
            values = df[col].cast(pl.Utf8, strict=False).to_list()
            for i in target_idx:
                if values[i]:
                    add(store, values[i], values[i], i)
            ports[key] = ranking(store)
    return {
        "target_n": len(target_idx),
        "target_weighted": total_w,
        "co_visited_places": ranking(co_visit),
        "co_visited_prefectures": ranking(co_pref),
        "previous_places": ranking(prev_places),
        "next_places": ranking(next_places),
        "internal_places": ranking(internal),
        "ports": ports,
        "note": "併訪・前後は訪問地コード列の出現順による。同一回答者の重複出現は1回に数える"
                "（前後訪問地は出現位置ごとに数える）。",
    }


def compare_region(registry: DatasetRegistry, dataset_ids: list[str],
                   target: dict, comparison_mode: str = "outside",
                   other_region: dict | None = None,
                   settings: AggregateSettings | None = None,
                   filters: dict[str, list] | None = None) -> dict:
    """対象地域と比較対象の対比（複数期は同調査種別のみ結合する）。"""
    settings = settings or AggregateSettings()
    filters = filters or {}
    if comparison_mode not in COMPARISON_MODES:
        raise RegionError(f"comparison_mode が不正: {comparison_mode}")
    if comparison_mode == "other_region" and not other_region:
        raise RegionError("other_region モードでは比較地域の定義が必要である")
    if not dataset_ids:
        raise RegionError("dataset_ids が空")

    frames, ctx, survey, places = [], None, None, []
    meta = []
    for dataset_id in dataset_ids:
        entry = registry.get(dataset_id)
        if not entry:
            raise RegionError(f"未取り込みのデータセット: {dataset_id}")
        ds_survey = entry["identity"]["survey"]
        if survey is None:
            survey = ds_survey
        elif ds_survey != survey:
            raise RegionError("調査種別が異なるデータセットは合算しない（仕様書第2.1節）")
        schema = registry.load_schema(dataset_id)
        ctx = DatasetContext(ds_survey, schema)
        places = schema.get("places") or places
        lf = registry.scan_dataset(dataset_id)
        all_columns = lf.collect_schema().names()
        target_prefs = definition_prefectures(target)
        pref_no = target_prefs[0] if len(target_prefs) == 1 else None
        needed = set(_needed_columns(
            ctx, all_columns, pref_no, "prefecture" if ds_survey == "B1" else "none",
            {ctx.resolve_alias(k) or k: v for k, v in filters.items()}))
        needed |= set(region_columns(ds_survey, target))
        if other_region:
            needed |= set(region_columns(ds_survey, other_region))
        needed |= {"FS1", "A2_2"}
        df = lf.select([c for c in sorted(needed) if c in all_columns]).collect()
        # フィルタ適用（集計サービスと同じ別名解決）
        from ..aggregate.service import _apply_filters, AggregateError
        try:
            df, applied = _apply_filters(df, ctx, filters)
        except AggregateError as e:
            raise RegionError(str(e)) from e
        frames.append(df)
        meta.append({"dataset_id": dataset_id, "survey": ds_survey,
                     "identity": entry["identity"], "rows_filtered": df.height,
                     "applied_filters": applied})
    df = pl.concat(frames, how="diagonal_relaxed") if len(frames) > 1 else frames[0]

    target_mask = region_mask(df, survey, target)
    if comparison_mode == "outside":
        comparison_mask = ~target_mask
        comparison_label = "対象地域以外"
    elif comparison_mode == "nationwide":
        comparison_mask = pl.Series([True] * df.height, dtype=pl.Boolean)
        comparison_label = "全国（対象地域を含む）"
    elif comparison_mode == "other_region":
        comparison_mask = region_mask(df, survey, other_region)
        comparison_label = other_region["name"]
    else:  # same_prefecture_other
        prefs = definition_prefectures(target)
        if not prefs:
            raise RegionError(
                "同じ都道府県内の他地域比較には、対象地域の所属都道府県が必要である")
        comparison_mask = visited_prefecture_mask(df, survey, prefs) & ~target_mask
        comparison_label = "同じ都道府県内の他地域"
    overlap_n = int((target_mask & comparison_mask).sum())

    target_prefs = definition_prefectures(target)
    pref_no = target_prefs[0] if len(target_prefs) == 1 else None
    target_ind = compute_indicators(ctx, df.filter(target_mask), settings, pref_no)
    comparison_ind = compute_indicators(
        ctx, df.filter(comparison_mask), settings, pref_no)
    rows, ranking = contrast_rows(target_ind, comparison_ind, settings)

    notes = [METHOD_NOTES.get(survey, "")]
    if survey == "B1" and pref_no is None:
        notes.append("B1の支出指標は都道府県単位（第2相）のため、単一都道府県でない"
                     "対象地域では算出不能として表示する")
    if survey == "B1" and pref_no is not None:
        notes.append("B1の支出は対象都道府県での支出であり、比較群（当該県の非訪問者等）は"
                     "当該県支出を持たないため対比は算出不能になる場合がある")
    return {
        "source_credit": SOURCE_CREDIT,
        "settings": settings.to_dict(),
        "weighted_label": "ウェイトバック集計" if settings.weighted else "非加重（参考）",
        "survey": survey,
        "datasets": meta,
        "target": target,
        "comparison_mode": comparison_mode,
        "comparison_label": comparison_label,
        "comparison_region": other_region,
        "counts": {
            "n_total": df.height,
            "n_target": int(target_mask.sum()),
            "n_comparison": int(comparison_mask.sum()),
            "n_overlap": overlap_n,
            "exclusive": overlap_n == 0,
        },
        "target_indicators": target_ind,
        "comparison_indicators": comparison_ind,
        "contrast": rows,
        "feature_ranking": ranking,
        "itinerary": itinerary(df, survey, target, target_mask, places, settings),
        "notes": [n for n in notes if n],
    }
