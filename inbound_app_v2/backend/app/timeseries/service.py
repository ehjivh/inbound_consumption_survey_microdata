"""時系列分析（仕様書第6節・第1.3節・第2.2節・付記2-6）。

- 四半期推移: 期（dataset_id）ごとに基本指標を算出し、時系列（year, quarter昇順）で並べる。
- 変化指標: 季節性が強い調査のため前年同期比（同一四半期の前年比較）を既定とする。
  直前期比も参考として返すが、季節性の注意書きを必ず付ける。
- 暦年集計: 4四半期（Q1〜Q4）がそろった年のみ四半期データの結合（行の合算）で算出する。
  そろっていない年は「部分年」として明示し、年次値と混ぜない。
- 欠損率推移: 主要指標の欠損率（非加重・加重）の期別推移を返す。
- 区分変更への備え: 軸・選択肢が期によって異なる場合、共通区分にない項目を系列から外し、
  その旨を注記する。集約マッピング定義の受け皿（CATEGORY_AGGREGATION_MAPS）を備える。
"""
from __future__ import annotations

from collections import defaultdict

import polars as pl

from ..aggregate.core import AggregateSettings, not_calculable
from ..aggregate.harmonize import (analyze_axis_alignment,
                                   apply_nationality_harmonization,
                                   harmonize_nationality_frames,
                                   resolve_period_filters)
from ..aggregate.indicators import (PREFECTURE_NAMES, DatasetContext,
                                    compute_indicators)
from ..aggregate.service import _needed_columns
from ..ingest.registry import SOURCE_CREDIT, DatasetRegistry
from ..people.segments import PeopleError, segment_mask
from ..regions.definitions import is_single_prefecture_definition
from ..regions.membership import region_columns, region_mask

QUARTER_LABELS: dict[int, str] = {
    1: "1-3月期",
    2: "4-6月期",
    3: "7-9月期",
    4: "10-12月期",
}

# 区分変更時の共通区分への集約マッピング受け皿（例: 2026年改訂26区分→21区分など）。
# 形式: {axis_key: {new_code: common_code}}
CATEGORY_AGGREGATION_MAPS: dict[str, dict[str, str]] = {}

# 時系列指標カタログ: (key, label, unit, a1_available, b1_available, note)
TIMESERIES_METRICS: list[tuple[str, str, str, bool, bool, str]] = [
    ("visitors", "訪問者数（推計母数）", "人", True, True, ""),
    ("avg_nights", "平均泊数", "泊", True, True, ""),
    ("avg_stay_days", "平均滞在日数", "日", True, True, ""),
    ("repeater_rate", "リピーター率", "割合", True, True, ""),
    ("spending_total_per_person", "1人当たり旅行支出", "円/人", True, True,
     "A1はパッケージ配分加算後総額、B1は単一都道府県指定時の第2相単価"),
    ("spending_travel_per_person", "1人当たり旅行中支出（配分前）", "円/人", True, False,
     "A1のみ"),
    ("spending_per_night", "1泊当たり支出", "円/人泊", True, True,
     "平均同士の比（公表値の定義）。B1は単一都道府県指定時のみ"),
    ("spending_per_day", "1日当たり支出", "円/人日", True, True,
     "平均同士の比。B1は単一都道府県指定時のみ"),
    ("visit_rate", "都道府県訪問率", "割合", True, True, "prefecture_no指定時のみ"),
    ("satisfaction_top2_rate", "訪日満足度・上位2区分計", "割合", True, False, "A1のみ（設問H）"),
    ("satisfaction_mean_score", "訪日満足度・平均スコア", "点", True, False,
     "A1のみ（7段階、小さいほど高評価）"),
    ("revisit_top2_rate", "再訪意向・上位2区分計", "割合", True, False, "A1のみ（設問H）"),
    ("spending_cat_accommodation", "宿泊費・全員平均", "円/人", True, True,
     "A1は配分加算後、B1は単一都道府県指定時のみ"),
    ("spending_cat_food", "飲食費・全員平均", "円/人", True, True,
     "A1は配分加算後、B1は単一都道府県指定時のみ"),
    ("spending_cat_transport", "交通費・全員平均", "円/人", True, True,
     "A1は交通費（配分加算後）、B1は単一都道府県指定時の都道府県内交通費"),
    ("spending_cat_entertainment", "娯楽等サービス費・全員平均", "円/人", True, True,
     "A1は配分加算後、B1は単一都道府県指定時のみ"),
    ("spending_cat_shopping", "買物代・全員平均", "円/人", True, True,
     "B1は単一都道府県指定時のみ"),
    ("spending_cat_other", "その他・全員平均", "円/人", True, True,
     "B1は単一都道府県指定時のみ"),
]
METRIC_INFO: dict[str, tuple[str, str, str, bool, bool, str]] = {
    m[0]: m for m in TIMESERIES_METRICS
}
DEFAULT_METRICS: list[str] = [
    "visitors",
    "avg_nights",
    "spending_total_per_person",
    "spending_per_night",
    "repeater_rate",
    "satisfaction_top2_rate",
]

COMPOSITION_AXES: list[tuple[str, str]] = [
    ("nationality", "国籍・地域構成"),
    ("purpose", "来訪目的構成"),
    ("companion", "同行者構成"),
    ("arrangement", "手配方法構成"),
    ("visit_count", "訪日回数構成"),
]
COMPOSITION_AXIS_LABELS: dict[str, str] = dict(COMPOSITION_AXES)

SEASONALITY_NOTE = (
    "季節性の強い調査のため、直前期比は季節変動の影響を受ける。"
    "原則として前年同期比を参照すること。"
)
SEASONALITY_GAP_NOTE = (
    "季節性の強い調査のため、直前期比は季節変動の影響を受ける"
    "（さらに直前の四半期が欠けており連続する四半期ではない）。"
    "原則として前年同期比を参照すること。"
)


class TimeSeriesError(ValueError):
    pass


def timeseries_catalog(survey: str = "A1") -> dict:
    """時系列で選択可能な指標・構成軸のカタログ。"""
    metrics = []
    for key, label, unit, a1_ok, b1_ok, note in TIMESERIES_METRICS:
        calculable = a1_ok if survey == "A1" else (b1_ok if survey == "B1" else False)
        metrics.append({
            "key": key,
            "label": label,
            "unit": unit,
            "calculable": calculable,
            "note": note,
            "default_selected": key in DEFAULT_METRICS and calculable,
        })
    return {
        "source_credit": SOURCE_CREDIT,
        "survey": survey,
        "metrics": metrics,
        "composition_axes": [
            {"key": k, "label": label} for k, label in COMPOSITION_AXES
        ],
    }


def _period_label(identity: dict) -> str:
    if identity.get("period_label"):
        return str(identity["period_label"])
    y = identity.get("year")
    q = identity.get("quarter")
    return f"{y}年{QUARTER_LABELS.get(q, f'Q{q}')}"


def _extract_metric_cell(indicators: dict, metric_key: str, survey: str) -> dict:
    """compute_indicators の結果から指定指標の Cell 辞書を取り出す。"""
    if metric_key in (
        "visitors", "avg_nights", "avg_stay_days", "repeater_rate",
        "spending_total_per_person", "spending_travel_per_person",
        "spending_per_night", "spending_per_day", "visit_rate",
    ):
        cell = indicators.get(metric_key)
        if isinstance(cell, dict) and "value" in cell:
            return cell
        unit = METRIC_INFO[metric_key][2]
        return not_calculable(f"{survey}では{METRIC_INFO[metric_key][1]}を算出できない", unit).to_dict()

    if metric_key in ("satisfaction_top2_rate", "satisfaction_mean_score"):
        sat = indicators.get("satisfaction") or {}
        if not sat.get("calculable"):
            unit = METRIC_INFO[metric_key][2]
            return not_calculable(sat.get("reason") or "満足度を算出不能", unit).to_dict()
        field = "top2_rate" if metric_key == "satisfaction_top2_rate" else "mean_score"
        return sat[field]

    if metric_key == "revisit_top2_rate":
        rev = indicators.get("revisit_intention") or {}
        if not rev.get("calculable"):
            return not_calculable(rev.get("reason") or "再訪意向を算出不能", "割合").to_dict()
        return rev["top2_rate"]

    if metric_key.startswith("spending_cat_"):
        cat_raw = metric_key.replace("spending_cat_", "")
        cats = indicators.get("spending_by_category")
        if not isinstance(cats, dict) or cats.get("calculable") is False:
            reason = cats.get("reason") if isinstance(cats, dict) else "費目別支出を算出不能"
            return not_calculable(reason or "費目別支出を算出不能", "円/人").to_dict()
        cat_key = "transport_intra" if (survey == "B1" and cat_raw == "transport") else cat_raw
        entry = cats.get(cat_key)
        if not isinstance(entry, dict) or entry.get("calculable") is False:
            reason = entry.get("reason") if isinstance(entry, dict) else f"{cat_key}を算出不能"
            return not_calculable(reason or "算出不能", "円/人").to_dict()
        if "package_allocated" in entry and isinstance(entry["package_allocated"], dict):
            return entry["package_allocated"]["mean_all"]
        if "mean_all" in entry and isinstance(entry["mean_all"], dict):
            return entry["mean_all"]
        return not_calculable("費目平均が取得できない", "円/人").to_dict()

    raise TimeSeriesError(f"未定義の指標キー: {metric_key}")


def _compute_change(cur_cell: dict, prev_cell: dict | None,
                    baseline_id: str | None, baseline_label: str | None,
                    settings: AggregateSettings,
                    missing_reason: str,
                    extra_note: str = "") -> dict:
    """2つの時点セル間の変化指標（差・比・変化率・構成比差pt・欠損率差）を算出する。"""
    if prev_cell is None:
        return {
            "calculable": False,
            "reason": missing_reason,
            "baseline_dataset_id": None,
            "baseline_period_label": None,
            "diff": None,
            "ratio": None,
            "pct_change": None,
            "share_diff_points": None,
            "missing_rate_diff": None,
            "missing_rate_weighted_diff": None,
            "flags": [],
            "note": extra_note,
        }
    cur_v = cur_cell.get("value")
    prev_v = prev_cell.get("value")
    unit = cur_cell.get("unit", "")
    flags: list[str] = []

    mr_diff = None
    wmr_diff = None
    mr_abs: list[float] = []
    if cur_cell.get("missing_rate") is not None and prev_cell.get("missing_rate") is not None:
        mr_diff = cur_cell["missing_rate"] - prev_cell["missing_rate"]
        mr_abs.append(abs(mr_diff))
    if (cur_cell.get("missing_rate_weighted") is not None
            and prev_cell.get("missing_rate_weighted") is not None):
        wmr_diff = cur_cell["missing_rate_weighted"] - prev_cell["missing_rate_weighted"]
        mr_abs.append(abs(wmr_diff))
    if mr_abs and max(mr_abs) > settings.missing_rate_threshold:
        flags.append("比較期との欠損率差が大きい（解釈に注意）")

    if cur_v is None or prev_v is None:
        return {
            "calculable": False,
            "reason": "当期または比較期の値が算出不能（または表示抑制）",
            "baseline_dataset_id": baseline_id,
            "baseline_period_label": baseline_label,
            "diff": None,
            "ratio": None,
            "pct_change": None,
            "share_diff_points": None,
            "missing_rate_diff": mr_diff,
            "missing_rate_weighted_diff": wmr_diff,
            "flags": flags,
            "note": extra_note,
        }
    diff = cur_v - prev_v
    ratio = cur_v / prev_v if prev_v != 0 else None
    pct_change = (diff / prev_v) if prev_v != 0 else None
    share_diff_points = diff * 100.0 if unit == "割合" else None
    return {
        "calculable": True,
        "reason": "",
        "baseline_dataset_id": baseline_id,
        "baseline_period_label": baseline_label,
        "diff": diff,
        "ratio": ratio,
        "pct_change": pct_change,
        "share_diff_points": share_diff_points,
        "missing_rate_diff": mr_diff,
        "missing_rate_weighted_diff": wmr_diff,
        "flags": flags,
        "note": extra_note,
    }


def _is_consecutive(prev_y: int, prev_q: int, cur_y: int, cur_q: int) -> bool:
    return (cur_y * 4 + cur_q) - (prev_y * 4 + prev_q) == 1


def _detect_axis_changes(period_schemas: list[tuple[str, str, DatasetContext]],
                         axis: str) -> dict:
    """複数期間で軸の選択肢区分が一致しているかを検査し、共通区分と除外項目を返す。"""
    return analyze_axis_alignment(
        period_schemas,
        axis,
        axis_label=COMPOSITION_AXIS_LABELS.get(axis, axis),
        agg_map=CATEGORY_AGGREGATION_MAPS.get(axis, {}),
    )


def _code_sort_key(code: str) -> tuple[int, float, str]:
    try:
        return (0, float(code), code)
    except (TypeError, ValueError):
        return (1, 0.0, str(code))


def _build_composition_series(
    period_records: list[dict],
    period_schemas: list[tuple[str, str, DatasetContext]],
    axis: str,
    settings: AggregateSettings,
) -> dict:
    """属性構成比の期別推移（共通区分のみ。国籍・地域はラベル対応付け）。"""
    comp_key = f"composition_{axis}"
    change_info = _detect_axis_changes(period_schemas, axis)
    match_by: str = change_info.get("match_by", "code")
    common_codes: set[str] | None = change_info["common_codes"]
    common_labels: set[str] | None = change_info.get("common_labels")
    canonical_codes: dict[str, str] = change_info.get("canonical_codes") or {}
    code_changes: list[dict] = change_info.get("code_changes") or []
    scope_changed_labels: list[str] = change_info.get("scope_changed_labels") or []
    code_changes_by_label = {cc["label"]: cc for cc in code_changes}
    scope_changed_set = set(scope_changed_labels)

    # 各期の構成比アイテムを集める
    item_maps: list[dict[str, dict]] = []
    any_calculable = False
    reason = ""
    for rec in period_records:
        comp = rec["indicators"].get(comp_key) or {}
        if not comp.get("calculable"):
            reason = comp.get("reason") or reason
            item_maps.append({})
            continue
        any_calculable = True
        if match_by == "label":
            by_label: dict[str, dict] = {}
            for item in comp.get("items") or []:
                lbl = str(item.get("label", "")).strip()
                by_label[lbl] = item
            item_maps.append(by_label)
        else:
            item_maps.append({item["code"]: item for item in comp.get("items") or []})

    if not any_calculable:
        return {
            "axis": axis,
            "label": COMPOSITION_AXIS_LABELS.get(axis, axis),
            "calculable": False,
            "reason": reason or f"{axis}の構成比を算出できない",
            "categories": [],
            "excluded_categories": change_info["excluded_categories"],
            "label_changes": change_info["label_changes"],
            "code_changes": code_changes,
            "scope_changed_labels": scope_changed_labels,
            "notes": change_info["notes"],
        }

    period_by_yq = {
        (rec["year"], rec["quarter"]): (idx, rec)
        for idx, rec in enumerate(period_records)
    }

    categories: list[dict] = []
    if match_by == "label":
        observed_labels: set[str] = set()
        for m in item_maps:
            observed_labels |= set(m.keys())
        target_labels = (
            common_labels & observed_labels
            if common_labels is not None else observed_labels
        )
        ordered_keys = sorted(
            target_labels,
            key=lambda lbl: _code_sort_key(canonical_codes.get(lbl, lbl)),
        )
    else:
        observed_union: set[str] = set()
        for m in item_maps:
            observed_union |= set(m.keys())
        target_codes = (
            common_codes & observed_union
            if common_codes is not None else observed_union
        )
        ordered_keys = sorted(target_codes, key=_code_sort_key)

    for key in ordered_keys:
        if match_by == "label":
            label = key
            code = canonical_codes.get(label, next((m[label]["code"] for m in reversed(item_maps) if label in m), label))
        else:
            code = key
            label = next((m[code]["label"] for m in reversed(item_maps) if code in m), code)
        points = []
        for idx, rec in enumerate(period_records):
            cell = item_maps[idx][key]["cell"] if key in item_maps[idx] else not_calculable("該当期に区分がない", "割合").to_dict()
            # YoY
            prev_yoy_entry = period_by_yq.get((rec["year"] - 1, rec["quarter"]))
            if prev_yoy_entry is not None:
                p_idx, p_rec = prev_yoy_entry
                p_cell = item_maps[p_idx][key]["cell"] if key in item_maps[p_idx] else None
                yoy = _compute_change(
                    cell, p_cell, p_rec["dataset_id"], p_rec["period_label"], settings,
                    missing_reason=f"前年同期（{rec['year'] - 1}年Q{rec['quarter']}）のデータがないため算出不能",
                )
            else:
                yoy = _compute_change(
                    cell, None, None, None, settings,
                    missing_reason=f"前年同期（{rec['year'] - 1}年Q{rec['quarter']}）のデータがないため算出不能",
                )
            # QoQ
            if idx > 0:
                p_rec = period_records[idx - 1]
                p_cell = item_maps[idx - 1][key]["cell"] if key in item_maps[idx - 1] else None
                consec = _is_consecutive(p_rec["year"], p_rec["quarter"], rec["year"], rec["quarter"])
                qoq = _compute_change(
                    cell, p_cell, p_rec["dataset_id"], p_rec["period_label"], settings,
                    missing_reason="前期データがない",
                    extra_note=SEASONALITY_NOTE if consec else SEASONALITY_GAP_NOTE,
                )
            else:
                qoq = _compute_change(
                    cell, None, None, None, settings,
                    missing_reason="比較対象となる前期がない",
                    extra_note=SEASONALITY_NOTE,
                )
            points.append({
                "dataset_id": rec["dataset_id"],
                "year": rec["year"],
                "quarter": rec["quarter"],
                "period_label": rec["period_label"],
                "cell": cell,
                "yoy": yoy,
                "qoq": qoq,
            })
        cat_entry: dict = {"code": code, "label": label, "points": points}
        if match_by == "label":
            if label in code_changes_by_label:
                cat_entry["codes_by_period"] = code_changes_by_label[label]["codes_by_period"]
            if label in scope_changed_set:
                cat_entry["scope_changed"] = True
                cat_entry["note"] = "ラベルは同一だが区分変更により含まれる国・地域の範囲が期によって異なる"
        categories.append(cat_entry)

    return {
        "axis": axis,
        "label": COMPOSITION_AXIS_LABELS.get(axis, axis),
        "calculable": True,
        "reason": "",
        "categories": categories,
        "excluded_categories": change_info["excluded_categories"],
        "label_changes": change_info["label_changes"],
        "code_changes": code_changes,
        "scope_changed_labels": scope_changed_labels,
        "notes": change_info["notes"],
    }


def analyze_timeseries(
    registry: DatasetRegistry,
    dataset_ids: list[str],
    metrics: list[str] | None = None,
    segment: dict[str, list] | None = None,
    region: dict | None = None,
    prefecture_no: int | None = None,
    composition_axis: str | None = None,
    settings: AggregateSettings | None = None,
) -> dict:
    """複数期の四半期推移・前年同期比・直前期比（季節性注記付き）・暦年集計・欠損率推移。"""
    settings = settings or AggregateSettings()
    if not dataset_ids:
        raise TimeSeriesError("dataset_ids が空である")
    if prefecture_no is not None and not 1 <= prefecture_no <= 47:
        raise TimeSeriesError("prefecture_no は1〜47で指定すること")
    if composition_axis and composition_axis not in COMPOSITION_AXIS_LABELS:
        raise TimeSeriesError(f"composition_axis が不正: {composition_axis}")

    # 地域定義が単一都道府県そのものなら prefecture_no を補完
    effective_pref = prefecture_no
    if effective_pref is None and region and is_single_prefecture_definition(region):
        effective_pref = region["prefecture_nos"][0]

    # 期メタ情報の収集・検証・時系列ソート
    entries: list[dict] = []
    survey: str | None = None
    seen_yq: set[tuple[int, int]] = set()
    for dataset_id in dataset_ids:
        entry = registry.get(dataset_id)
        if not entry:
            raise TimeSeriesError(f"未取り込みのデータセット: {dataset_id}")
        ident = entry["identity"]
        ds_survey = ident.get("survey")
        year = ident.get("year")
        quarter = ident.get("quarter")
        if not ds_survey or not year or quarter not in (1, 2, 3, 4):
            raise TimeSeriesError(
                f"データセット {dataset_id} の調査種別・年・四半期（identity）が確定していない")
        if survey is None:
            survey = ds_survey
        elif ds_survey != survey:
            raise TimeSeriesError(
                "調査種別が異なるデータセットは時系列で合算・比較しない（仕様書第2.1節）")
        yq = (int(year), int(quarter))
        if yq in seen_yq:
            raise TimeSeriesError(f"同一の年・四半期が重複指定されている: {year}年Q{quarter}")
        seen_yq.add(yq)
        entries.append(entry)
    assert survey is not None
    entries.sort(key=lambda e: (int(e["identity"]["year"]), int(e["identity"]["quarter"])))

    requested_metrics = list(dict.fromkeys(metrics)) if metrics else list(DEFAULT_METRICS)
    for m in requested_metrics:
        if m not in METRIC_INFO:
            raise TimeSeriesError(f"未定義の指標キー: {m}")

    # 先に全期のスキーマを読み込み、フィルタ条件をラベル基準で解決する
    # （コード値指定時の基準スキーマは呼び出し元の先頭 dataset_ids[0]）
    period_records: list[dict] = []
    period_schemas: list[tuple[str, str, DatasetContext]] = []
    frames_by_year: dict[int, list[tuple[int, str, str, DatasetContext, pl.DataFrame, set[str]]]] = defaultdict(list)
    imputation_notes: list[str] = []
    segment_label = "全体"

    schemas_by_id: dict[str, dict] = {}
    ctxs_by_id: dict[str, DatasetContext] = {}
    for entry in entries:
        ds_id = entry["dataset_id"]
        schema = registry.load_schema(ds_id)
        schemas_by_id[ds_id] = schema
        ctxs_by_id[ds_id] = DatasetContext(survey, schema)
    ref_ctx = ctxs_by_id.get(dataset_ids[0]) or ctxs_by_id[entries[0]["dataset_id"]]

    ordered_ctxs = [ctxs_by_id[e["dataset_id"]] for e in entries]
    ordered_labels = [_period_label(e["identity"]) for e in entries]
    per_seg, per_empty, lbl_overrides, filter_notes = resolve_period_filters(
        ordered_ctxs, segment, period_labels=ordered_labels, ref_ctx=ref_ctx)

    for idx, entry in enumerate(entries):
        ds_id = entry["dataset_id"]
        ident = entry["identity"]
        year = int(ident["year"])
        quarter = int(ident["quarter"])
        p_label = ordered_labels[idx]
        schema = schemas_by_id[ds_id]
        ctx = ctxs_by_id[ds_id]
        period_schemas.append((ds_id, p_label, ctx))
        if schema.get("imputation_note"):
            imputation_notes.append(
                f"{ds_id}（{p_label}）: {schema['imputation_note']}。"
                "補完済み値と実回答の区別可否は未確認である")

        lf = registry.scan_dataset(ds_id)
        all_columns = lf.collect_schema().names()
        ds_segment = per_seg[idx]
        ds_empty = per_empty[idx]
        resolved_filters = {
            ctx.resolve_alias(k) or k: v for k, v in ds_segment.items()
        }
        needed = set(_needed_columns(ctx, all_columns, effective_pref, "none", resolved_filters))
        if region:
            needed |= set(region_columns(survey, region))
        df = lf.select([c for c in sorted(needed) if c in all_columns]).collect()
        n_before = df.height
        if region:
            rmask = region_mask(df, survey, region)
            df = df.filter(rmask)
        if segment:
            try:
                smask, _, seg_lbl = segment_mask(
                    df, ctx, ds_segment,
                    forced_empty_axes=ds_empty,
                    value_label_overrides=lbl_overrides,
                )
            except PeopleError as exc:
                raise TimeSeriesError(str(exc)) from exc
            if idx == 0:
                segment_label = seg_lbl
            df = df.filter(smask)
        indicators = compute_indicators(ctx, df, settings, effective_pref)
        period_records.append({
            "dataset_id": ds_id,
            "year": year,
            "quarter": quarter,
            "period_label": p_label,
            "release": ident.get("release"),
            "rows_total": n_before,
            "rows_filtered": df.height,
            "indicators": indicators,
        })
        frames_by_year[year].append((quarter, ds_id, p_label, ctx, df, set(all_columns)))

    # 区分変更の検知（フィルタ軸に指定された軸についても検査）
    category_change_notes: list[str] = []
    for axis in (segment or {}).keys():
        if segment and segment.get(axis):
            info = _detect_axis_changes(period_schemas, axis)
            category_change_notes.extend(info["notes"])
    category_change_notes.extend(filter_notes)

    # 指標ごとの四半期推移・前年同期比・直前期比・欠損率推移
    period_by_yq = {
        (rec["year"], rec["quarter"]): rec for rec in period_records
    }
    has_any_yoy_pair = any(
        (rec["year"] - 1, rec["quarter"]) in period_by_yq for rec in period_records
    )

    series_by_metric: list[dict] = []
    missing_rate_trends: list[dict] = []

    for m_key in requested_metrics:
        _, m_label, m_unit, _, _, m_note = METRIC_INFO[m_key]
        points: list[dict] = []
        mr_points: list[dict] = []
        prev_cell: dict | None = None
        prev_rec: dict | None = None
        for rec in period_records:
            cell = _extract_metric_cell(rec["indicators"], m_key, survey)
            yoy_base = period_by_yq.get((rec["year"] - 1, rec["quarter"]))
            if yoy_base is not None:
                yoy_base_cell = _extract_metric_cell(yoy_base["indicators"], m_key, survey)
                yoy = _compute_change(
                    cell, yoy_base_cell,
                    yoy_base["dataset_id"], yoy_base["period_label"], settings,
                    missing_reason="",
                )
            else:
                yoy = _compute_change(
                    cell, None, None, None, settings,
                    missing_reason=f"前年同期（{rec['year'] - 1}年{QUARTER_LABELS[rec['quarter']]}）のデータがないため算出不能",
                )
            if prev_rec is not None and prev_cell is not None:
                consec = _is_consecutive(
                    prev_rec["year"], prev_rec["quarter"], rec["year"], rec["quarter"])
                qoq = _compute_change(
                    cell, prev_cell,
                    prev_rec["dataset_id"], prev_rec["period_label"], settings,
                    missing_reason="",
                    extra_note=SEASONALITY_NOTE if consec else SEASONALITY_GAP_NOTE,
                )
            else:
                qoq = _compute_change(
                    cell, None, None, None, settings,
                    missing_reason="比較対象となる前期がない",
                    extra_note=SEASONALITY_NOTE,
                )
            points.append({
                "dataset_id": rec["dataset_id"],
                "year": rec["year"],
                "quarter": rec["quarter"],
                "period_label": rec["period_label"],
                "release": rec["release"],
                "cell": cell,
                "yoy": yoy,
                "qoq": qoq,
            })

            # 欠損率自体の推移
            cur_mr = cell.get("missing_rate")
            cur_wmr = cell.get("missing_rate_weighted")
            prev_mr = prev_cell.get("missing_rate") if prev_cell else None
            prev_wmr = prev_cell.get("missing_rate_weighted") if prev_cell else None
            mr_points.append({
                "dataset_id": rec["dataset_id"],
                "year": rec["year"],
                "quarter": rec["quarter"],
                "period_label": rec["period_label"],
                "n_total": cell.get("n_total", 0),
                "n_valid": cell.get("n_valid", 0),
                "n_unknown": cell.get("n_unknown", 0),
                "n_not_applicable": cell.get("n_not_applicable", 0),
                "n_blank": cell.get("n_blank", 0),
                "n_unspent": cell.get("n_unspent", 0),
                "missing_rate": cur_mr,
                "missing_rate_weighted": cur_wmr,
                "delta_points": (
                    (cur_mr - prev_mr) * 100.0
                    if cur_mr is not None and prev_mr is not None else None
                ),
                "delta_weighted_points": (
                    (cur_wmr - prev_wmr) * 100.0
                    if cur_wmr is not None and prev_wmr is not None else None
                ),
                "warning": "欠損率警告" in (cell.get("flags") or []),
                "flags": list(cell.get("flags") or []),
            })
            prev_cell = cell
            prev_rec = rec

        series_by_metric.append({
            "key": m_key,
            "label": m_label,
            "unit": m_unit,
            "note": m_note,
            "points": points,
        })
        missing_rate_trends.append({
            "key": m_key,
            "label": m_label,
            "points": mr_points,
        })

    # 暦年集計（4四半期そろった年のみ結合して算出。不足年は部分年として明示し混ぜない）
    calendar_years: list[dict] = []
    complete_year_metrics: dict[int, dict[str, dict]] = {}
    column_diff_notes: list[str] = []

    for year in sorted(frames_by_year.keys()):
        q_entries = sorted(frames_by_year[year], key=lambda t: t[0])
        quarters_present = [q for q, _, _, _, _, _ in q_entries]
        is_complete = quarters_present == [1, 2, 3, 4]
        if not is_complete:
            missing_q = [q for q in (1, 2, 3, 4) if q not in quarters_present]
            present_labels = "・".join(QUARTER_LABELS[q] for q in quarters_present)
            missing_labels = "・".join(QUARTER_LABELS[q] for q in missing_q)
            calendar_years.append({
                "year": year,
                "status": "partial",
                "status_label": "部分年（4四半期未充足）",
                "is_complete_year": False,
                "quarters_present": quarters_present,
                "missing_quarters": missing_q,
                "rows_total": sum(df.height for _, _, _, _, df, _ in q_entries),
                "metrics": None,
                "yoy": None,
                "column_diffs": [],
                "note": (
                    f"{year}年は{len(quarters_present)}四半期分（{present_labels}）のみで、"
                    f"{missing_labels}が不足しているため「部分年」扱いとする。"
                    "4四半期そろった暦年集計値とは混ぜず、暦年値は算出しない。"
                ),
            })
            continue

        # 4四半期そろい → 行の結合で暦年値を算出。列差分を検出して明示（仕様書第1.3節）
        col_sets = [cols for _, _, _, _, _, cols in q_entries]
        common_cols = set.intersection(*col_sets)
        union_cols = set.union(*col_sets)
        diff_cols = sorted(union_cols - common_cols)
        if diff_cols:
            column_diff_notes.append(
                f"{year}年暦年結合時に四半期間で列差分を{len(diff_cols)}件検出した"
                f"（例: {'・'.join(diff_cols[:5])}{' ほか' if len(diff_cols) > 5 else ''}）。"
            )
        # 暦年結合では全年通算の最新期ではなく、その年のコンテキストを使用する
        h_frames, year_ctx, year_h_info = harmonize_nationality_frames(
            [(ds_id, p_label, q_ctx, q_df) for _, ds_id, p_label, q_ctx, q_df, _ in q_entries]
        )
        combined = pl.concat(h_frames, how="diagonal_relaxed")
        year_ind = compute_indicators(year_ctx, combined, settings, effective_pref)
        apply_nationality_harmonization(year_ind, year_h_info)
        if year_h_info:
            category_change_notes.extend(year_h_info.get("notes") or [])
        extracted = {
            m_key: _extract_metric_cell(year_ind, m_key, survey)
            for m_key in requested_metrics
        }
        complete_year_metrics[year] = extracted

        prev_year_metrics = complete_year_metrics.get(year - 1)
        year_yoy: dict[str, dict] = {}
        for m_key in requested_metrics:
            if prev_year_metrics is not None:
                year_yoy[m_key] = _compute_change(
                    extracted[m_key], prev_year_metrics[m_key],
                    f"{survey}_{year - 1}", f"{year - 1}年暦年", settings,
                    missing_reason="",
                )
            else:
                year_yoy[m_key] = _compute_change(
                    extracted[m_key], None, None, None, settings,
                    missing_reason=f"前年（{year - 1}年）の4四半期そろい暦年データがないため算出不能",
                )

        calendar_years.append({
            "year": year,
            "status": "complete",
            "status_label": "暦年（4四半期そろい）",
            "is_complete_year": True,
            "quarters_present": quarters_present,
            "missing_quarters": [],
            "rows_total": combined.height,
            "metrics": extracted,
            "yoy": year_yoy,
            "column_diffs": diff_cols,
            "note": f"{year}年は4四半期（Q1〜Q4）を結合（行の合算）して暦年集計値を算出した。",
        })

    # 構成比推移（任意指定時）
    composition_series = None
    if composition_axis:
        composition_series = _build_composition_series(
            period_records, period_schemas, composition_axis, settings)
        category_change_notes.extend(composition_series.get("notes") or [])
    category_change_notes = list(dict.fromkeys(category_change_notes))

    yoy_note = (
        "" if has_any_yoy_pair else
        "選択された期間には前年同期（同じ四半期の前年データ）がそろっていないため、"
        "前年同期比は算出できません。前年同期のデータが取り込まれると自動で算出されます。"
    )

    notes: list[str] = []
    if yoy_note:
        notes.append(yoy_note)
    notes.append(SEASONALITY_NOTE)
    if survey == "B1" and effective_pref is None:
        notes.append(
            "地域調査（B1）では都道府県別支出は単一都道府県（prefecture_no）指定時のみ算出可能。"
            "未指定時は第1相指標（訪問者数・平均泊数・リピーター率等）のみ推移を表示する。"
        )
    elif effective_pref is not None:
        notes.append(f"対象都道府県: {PREFECTURE_NAMES[effective_pref - 1]}（prefecture_no={effective_pref}）")
    notes.extend(column_diff_notes)
    notes.extend(category_change_notes)
    notes.extend(imputation_notes)

    return {
        "source_credit": SOURCE_CREDIT,
        "settings": settings.to_dict(),
        "weighted_label": "ウェイトバック集計" if settings.weighted else "非加重（参考）",
        "survey": survey,
        "prefecture_no": effective_pref,
        "region": {"id": region.get("id"), "name": region.get("name")} if region else None,
        "segment": {"label": segment_label, "filters": segment or {}},
        "periods": [
            {
                "dataset_id": r["dataset_id"],
                "year": r["year"],
                "quarter": r["quarter"],
                "period_label": r["period_label"],
                "release": r["release"],
                "rows_total": r["rows_total"],
                "rows_filtered": r["rows_filtered"],
            }
            for r in period_records
        ],
        "yoy_available": has_any_yoy_pair,
        "yoy_note": yoy_note,
        "seasonality_note": SEASONALITY_NOTE,
        "series": series_by_metric,
        "missing_rate_trends": missing_rate_trends,
        "calendar_years": calendar_years,
        "composition_series": composition_series,
        "category_change_notes": category_change_notes,
        "notes": [n for n in dict.fromkeys(notes) if n],
    }
