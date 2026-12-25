"""人ベース分析（仕様書第5節・第7節・付記2〜5）。

国籍・地域（主軸）をはじめとする属性セグメント（複数軸の組み合わせ可）について、
基本指標・費目別内訳・買物代16区分（F_e1〜F_e16）・娯楽等サービス費12区分
（F_d1〜F_d12、パッケージ配分加算後 _P 優先）・訪問先ランキング・満足度／再訪意向を
算出し、2セグメント間の対比（差・比・構成比差pt・欠損率差・警告フラグ）を提供する。

主経路は全国調査（A1）。地域調査（B1）は第1相の範囲（属性構成・訪問先ランキング等）
および単一都道府県指定時の第2相支出を算出し、算出不能な項目は理由を明示する。
調査種別が異なるデータセットは合算しない。
"""
from __future__ import annotations

import polars as pl

from ..aggregate.core import (AggregateSettings, Cell, not_calculable,
                              purchase_cells, weighted_share, weighted_total)
from ..aggregate.harmonize import (apply_nationality_harmonization,
                                   harmonize_nationality_frames,
                                   resolve_period_filters,
                                   resolve_single_axis_values)
from ..aggregate.indicators import (A1_ENTERTAINMENT_ITEMS, A1_SHOPPING_ITEMS,
                                    ALIAS_CANDIDATES, ALIASES, NATIONALITY_COL,
                                    PREFECTURE_NAMES, SEGMENT_AXES,
                                    DatasetContext, compute_indicators)
from ..aggregate.service import _needed_columns
from ..ingest.registry import SOURCE_CREDIT, DatasetRegistry
from ..regions.compare import METRIC_LABELS, METRIC_ORDER, contrast_rows

AXIS_LABELS: dict[str, str] = {key: label for key, label, _ in SEGMENT_AXES}
_MISSING_STR_CODES = {"-98", "-99"}


class PeopleError(ValueError):
    pass


def _choice_sort_key(code: str) -> tuple[int, float, str]:
    try:
        return (0, float(code), code)
    except ValueError:
        return (1, 0.0, code)


def _clean_choices(ctx: DatasetContext, col: str) -> list[dict[str, str]]:
    """schema の choices から欠損コード（-98/-99等）を除いた選択肢一覧を返す。"""
    spec = ctx.spec(col)
    missing_codes = set(_MISSING_STR_CODES)
    for m in (spec.unknown, spec.not_applicable):
        if m is not None:
            missing_codes.add(str(m))
    raw = ctx.choices(col)
    items = []
    for code, label in raw.items():
        c = str(code).strip()
        if not c or c in missing_codes:
            continue
        items.append({"code": c, "label": str(label) if label is not None else c})
    # 全コードが数値なら数値順、それ以外はスキーマ記載順を維持
    if items and all(_choice_sort_key(i["code"])[0] == 0 for i in items):
        items.sort(key=lambda i: _choice_sort_key(i["code"]))
    return items


def axis_catalog(registry: DatasetRegistry,
                 dataset_id: str | None = None,
                 survey: str | None = None) -> dict:
    """セグメント軸のカタログ（軸名・日本語ラベル・利用可否・選択肢一覧）。"""
    ctx: DatasetContext | None = None
    available_cols: set[str] | None = None
    resolved_survey = survey or "A1"
    if dataset_id:
        entry = registry.get(dataset_id)
        if not entry:
            raise PeopleError(f"未取り込みのデータセット: {dataset_id}")
        resolved_survey = entry["identity"]["survey"]
        schema = registry.load_schema(dataset_id)
        ctx = DatasetContext(resolved_survey, schema)
        lf = registry.scan_dataset(dataset_id)
        available_cols = set(lf.collect_schema().names())

    axes: list[dict] = []
    for key, label, primary in SEGMENT_AXES:
        col = ctx.resolve_alias(key, available_cols) if ctx else ALIASES.get(key, {}).get(resolved_survey)
        if col is None:
            candidates = ALIAS_CANDIDATES.get(key, {}).get(resolved_survey) if ctx else None
            reason = (
                f"データセット {dataset_id} に「{label}」に対応する列（{' / '.join(candidates)}）が存在しない"
                if candidates else
                f"{resolved_survey}には「{label}」に対応する設問がない"
            )
            axes.append({
                "key": key,
                "label": label,
                "primary": primary,
                "variable": None,
                "available": False,
                "unavailable_reason": reason,
                "choices": [],
            })
            continue
        if available_cols is not None and col not in available_cols:
            axes.append({
                "key": key,
                "label": label,
                "primary": primary,
                "variable": col,
                "available": False,
                "unavailable_reason": f"データセット {dataset_id} に列 {col} が存在しない",
                "choices": [],
            })
            continue
        choices = _clean_choices(ctx, col) if ctx else []
        axes.append({
            "key": key,
            "label": label,
            "primary": primary,
            "variable": col,
            "available": True,
            "unavailable_reason": "",
            "choices": choices,
        })
    return {
        "source_credit": SOURCE_CREDIT,
        "dataset_id": dataset_id,
        "survey": resolved_survey,
        "axes": axes,
    }


def _needed_people_columns(ctx: DatasetContext, all_columns: list[str],
                           prefecture_no: int | None,
                           segments: list[dict[str, list]]) -> list[str]:
    merged_filters: dict[str, list] = {}
    for seg in segments:
        for k, vals in (seg or {}).items():
            if vals:
                col = ctx.resolve_alias(k) or k
                merged_filters.setdefault(col, []).extend(vals)
    cols = set(_needed_columns(ctx, all_columns, prefecture_no, "none", merged_filters))
    if ctx.survey == "A1":
        for _, _, col in A1_SHOPPING_ITEMS:
            cols.add(col)
        for _, _, col_p, col_raw in A1_ENTERTAINMENT_ITEMS:
            cols.add(col_p)
            cols.add(col_raw)
        for no in range(1, 48):
            cols.add(f"D1_pref_{no}")
    elif ctx.survey == "B1":
        for no in range(1, 48):
            cols.add(f"C1_pref_{no}")
    return [c for c in sorted(cols) if c in all_columns]


def _load_dataset_items(registry: DatasetRegistry, dataset_ids: list[str],
                        prefecture_no: int | None,
                        segments: list[dict[str, list]]) -> tuple[
                            list[tuple[str, str, DatasetContext, pl.DataFrame]],
                            str, list[dict], list[str]]:
    if not dataset_ids:
        raise PeopleError("dataset_ids が空である")
    if prefecture_no is not None and not 1 <= prefecture_no <= 47:
        raise PeopleError("prefecture_no は1〜47で指定すること")

    items: list[tuple[str, str, DatasetContext, pl.DataFrame]] = []
    survey: str | None = None
    meta: list[dict] = []
    imputation_notes: list[str] = []
    for dataset_id in dataset_ids:
        entry = registry.get(dataset_id)
        if not entry:
            raise PeopleError(f"未取り込みのデータセット: {dataset_id}")
        ds_survey = entry["identity"]["survey"]
        if survey is None:
            survey = ds_survey
        elif ds_survey != survey:
            raise PeopleError("調査種別が異なるデータセットは合算しない（仕様書第2.1節）")
        schema = registry.load_schema(dataset_id)
        ctx = DatasetContext(ds_survey, schema)
        if schema.get("imputation_note"):
            imputation_notes.append(
                f"{dataset_id}: {schema['imputation_note']}。"
                "補完済み値と実回答の区別可否は未確認であるため、"
                "欠損率が低くても全員が実回答したとは限らない")
        lf = registry.scan_dataset(dataset_id)
        all_columns = lf.collect_schema().names()
        needed = _needed_people_columns(ctx, all_columns, prefecture_no, segments)
        df = lf.select(needed).collect()
        p_label = str(entry["identity"].get("period_label") or dataset_id)
        items.append((dataset_id, p_label, ctx, df))
        meta.append({
            "dataset_id": dataset_id,
            "survey": ds_survey,
            "identity": entry["identity"],
            "rows_total": df.height,
        })
    assert survey is not None
    return items, survey, meta, imputation_notes


def _load_datasets(registry: DatasetRegistry, dataset_ids: list[str],
                   prefecture_no: int | None,
                   segments: list[dict[str, list]]) -> tuple[
                       pl.DataFrame, DatasetContext, str, list[dict], list[str]]:
    items, survey, meta, imputation_notes = _load_dataset_items(
        registry, dataset_ids, prefecture_no, segments)
    frames, ctx, _ = harmonize_nationality_frames(items)
    df = pl.concat(frames, how="diagonal_relaxed") if len(frames) > 1 else frames[0]
    return df, ctx, survey, meta, imputation_notes


def segment_mask(
    df: pl.DataFrame,
    ctx: DatasetContext,
    segment: dict[str, list] | None,
    *,
    forced_empty_axes: set[str] | None = None,
    value_label_overrides: dict[str, list[str]] | None = None,
) -> tuple[pl.Series, list[dict], str]:
    """複数軸の辞書（軸→値リスト）から該当マスク・適用条件一覧・自動ラベルを返す。"""
    mask = pl.Series([True] * df.height, dtype=pl.Boolean)
    applied: list[dict] = []
    label_parts: list[str] = []
    forced_empty = forced_empty_axes or set()
    overrides = value_label_overrides or {}

    for axis in forced_empty:
        col = ctx.resolve_alias(axis)
        axis_label = AXIS_LABELS.get(axis, ctx.label(col) if col else axis)
        val_labels = list(overrides.get(axis) or [])
        mask = pl.Series([False] * df.height, dtype=pl.Boolean)
        applied.append({
            "axis": axis,
            "axis_label": axis_label,
            "variable": col,
            "values": [],
            "value_labels": val_labels,
        })
        if val_labels:
            label_parts.append(f"{axis_label}: {'・'.join(val_labels)}")

    for axis, raw_values in (segment or {}).items():
        if axis in forced_empty or not raw_values:
            continue
        col = ctx.resolve_alias(axis)
        if col is None:
            raise PeopleError(
                f"{ctx.survey}ではセグメント軸「{AXIS_LABELS.get(axis, axis)}」"
                f"（{axis}）に対応する変数がない")
        if col not in df.columns:
            raise PeopleError(f"セグメント変数列 {col} がデータセットに存在しない")
        resolved_values, is_empty, single_labels = resolve_single_axis_values(
            ctx, axis, raw_values)
        if is_empty:
            axis_mask = pl.Series([False] * df.height, dtype=pl.Boolean)
        else:
            series = df[col]
            if series.dtype == pl.Null:
                axis_mask = pl.Series([False] * df.height, dtype=pl.Boolean)
            elif series.dtype == pl.Utf8:
                str_vals = [str(v) for v in resolved_values]
                axis_mask = series.str.strip_chars().is_in(str_vals)
            else:
                try:
                    num_vals = [float(v) for v in resolved_values]
                except (TypeError, ValueError) as exc:
                    raise PeopleError(
                        f"軸「{AXIS_LABELS.get(axis, axis)}」の指定値が数値列と一致しない: {raw_values}"
                    ) from exc
                numeric = series.cast(pl.Float64, strict=False)
                axis_mask = numeric.is_in(num_vals)
        mask = mask & axis_mask.fill_null(False)
        choices = ctx.choices(col)
        str_codes = [str(v) for v in resolved_values]
        val_labels = list(overrides.get(axis) or single_labels or [choices.get(c, c) for c in str_codes])
        axis_label = AXIS_LABELS.get(axis, ctx.label(col))
        applied.append({
            "axis": axis,
            "axis_label": axis_label,
            "variable": col,
            "values": str_codes,
            "value_labels": val_labels,
        })
        label_parts.append(f"{axis_label}: {'・'.join(val_labels)}")
    auto_label = " × ".join(label_parts) if label_parts else "全体"
    return mask, applied, auto_label


def _compute_shopping_items(ctx: DatasetContext, df: pl.DataFrame,
                            settings: AggregateSettings) -> dict:
    """買物代16区分（F_e1〜F_e16）の品目別内訳（購入率・購入者単価・全員平均）。"""
    if ctx.survey != "A1":
        return {
            "calculable": False,
            "reason": f"{ctx.survey}には買物代の品目別（F_e1〜F_e16）の設問がない（A1全国調査で分析可能）",
            "items": [],
        }
    items: list[dict] = []
    any_calc = False
    for key, default_label, col in A1_SHOPPING_ITEMS:
        if col not in df.columns:
            items.append({
                "key": key,
                "variable": col,
                "label": default_label,
                "calculable": False,
                "reason": f"{col}列がない",
            })
            continue
        any_calc = True
        weights, flags = ctx.weight_columns(col)
        cells = purchase_cells(df, col, ctx.spec(col), weights, settings, flags)
        items.append({
            "key": key,
            "variable": col,
            "label": default_label,
            "calculable": True,
            "purchase_rate": cells["purchase_rate"].to_dict(),
            "purchaser_unit_price": cells["purchaser_unit_price"].to_dict(),
            "mean_all": cells["mean_all"].to_dict(),
        })
    return {
        "calculable": any_calc,
        "reason": "" if any_calc else "買物代品目列（F_e1〜F_e16）がデータに存在しない",
        "denominator_note": (
            "購入率・全員平均の分母は全回答者（金額-99は未支出0円相当として分母に含む、不明・空欄を除く）。"
            "購入者単価の分母は購入者（金額>0）のみ。買物代はパッケージ配分対象外。"
        ),
        "items": items,
    }


def _compute_entertainment_items(ctx: DatasetContext, df: pl.DataFrame,
                                 settings: AggregateSettings) -> dict:
    """娯楽等サービス費12区分（F_d1〜F_d12）。パッケージ配分加算後 _P があれば主とする。"""
    if ctx.survey != "A1":
        return {
            "calculable": False,
            "reason": f"{ctx.survey}には娯楽等サービス費の品目別（F_d1〜F_d12）の設問がない（A1全国調査で分析可能）",
            "items": [],
        }
    items: list[dict] = []
    any_calc = False
    used_package = False
    for key, default_label, col_p, col_raw in A1_ENTERTAINMENT_ITEMS:
        has_p = col_p in df.columns
        has_raw = col_raw in df.columns
        if not has_p and not has_raw:
            items.append({
                "key": key,
                "variable": col_p,
                "label": default_label,
                "is_package_allocated": False,
                "calculable": False,
                "reason": f"{col_p}・{col_raw}列がない",
            })
            continue
        any_calc = True
        primary_col = col_p if has_p else col_raw
        if has_p:
            used_package = True
        weights, flags = ctx.weight_columns(primary_col)
        cells = purchase_cells(df, primary_col, ctx.spec(primary_col), weights, settings, flags)
        entry: dict = {
            "key": key,
            "variable": primary_col,
            "label": default_label,
            "is_package_allocated": has_p,
            "calculable": True,
            "purchase_rate": cells["purchase_rate"].to_dict(),
            "purchaser_unit_price": cells["purchaser_unit_price"].to_dict(),
            "mean_all": cells["mean_all"].to_dict(),
        }
        if has_p and has_raw:
            raw_w, raw_flags = ctx.weight_columns(col_raw)
            raw_cells = purchase_cells(df, col_raw, ctx.spec(col_raw), raw_w, settings, raw_flags)
            entry["travel_spending"] = {k: c.to_dict() for k, c in raw_cells.items()}
        items.append(entry)
    return {
        "calculable": any_calc,
        "reason": "" if any_calc else "娯楽等サービス費品目列（F_d1〜F_d12）がデータに存在しない",
        "primary_basis": "パッケージ配分加算後（_P）" if used_package else "旅行中支出（配分前）",
        "denominator_note": (
            "パッケージ配分加算後（F_d*_P）がある場合はそちらを主として算出。"
            "購入率・全員平均の分母は全回答者（金額-99は未支出0円相当として分母に含む、不明・空欄を除く）。"
            "購入者単価の分母は購入者（金額>0）のみ。"
        ),
        "items": items,
    }


def _compute_destination_ranking(ctx: DatasetContext, df: pl.DataFrame,
                                 settings: AggregateSettings) -> dict:
    """訪問先ランキング（都道府県別訪問率・訪問者数）。A1はD1_pref_*、B1はC1_pref_*第1相。"""
    if ctx.survey == "A1":
        prefix, weight_col, phase = "D1_pref_", "WEIGHT", "A1"
    elif ctx.survey == "B1":
        prefix, weight_col, phase = "C1_pref_", "WEIGHT_PH1_CALIB", "B1第1相"
    else:
        return {
            "calculable": False,
            "reason": f"{ctx.survey}は第2段階（D-06）のため未対応",
            "items": [],
        }

    items: list[dict] = []
    for no, pref_name in enumerate(PREFECTURE_NAMES, start=1):
        col = f"{prefix}{no}"
        if col not in df.columns:
            continue
        values = df[col].cast(pl.Float64, strict=False)
        spec = ctx.spec(col)
        cond = (values == 1).fill_null(False)
        rate_cell = weighted_share(
            df, col, spec, [weight_col], settings,
            condition=cond,
            denominator="セグメント内の訪問地フラグ有効回答者",
            note=f"{pref_name}訪問率（{phase}）",
        )
        vis_cell = weighted_total(
            df, col, spec, [weight_col], settings,
            unit="人", condition=cond,
            denominator="セグメント内の訪問地フラグ有効回答者",
            note=f"{pref_name}訪問者数（推計・{phase}）",
        )
        items.append({
            "prefecture_no": no,
            "prefecture": pref_name,
            "variable": col,
            "visit_rate": rate_cell.to_dict(),
            "visitors": vis_cell.to_dict(),
        })
    if not items:
        return {
            "calculable": False,
            "reason": f"都道府県訪問フラグ列（{prefix}1〜47）が存在しない",
            "items": [],
        }
    items.sort(key=lambda e: (
        e["visit_rate"]["value"] is None,
        -(e["visit_rate"]["value"] if e["visit_rate"]["value"] is not None else -1.0),
        -(e["visitors"]["value"] if e["visitors"]["value"] is not None else -1.0),
        e["prefecture_no"],
    ))
    rank = 1
    for item in items:
        if item["visit_rate"]["value"] is not None:
            item["rank"] = rank
            rank += 1
        else:
            item["rank"] = None
    return {
        "calculable": True,
        "weight_phase": phase,
        "note": (
            f"{ctx.survey}の都道府県訪問フラグ（{prefix}1〜47、{phase}ウェイト）より算出。"
            "複数都道府県を訪れた旅行者は各都道府県に重複計上される。"
        ),
        "items": items,
    }


def _segment_share_cell(df: pl.DataFrame, ctx: DatasetContext, survey: str,
                        mask: pl.Series, settings: AggregateSettings) -> dict:
    """全体に対するセグメントの構成比（推計割合）。"""
    weight_col = "WEIGHT" if survey == "A1" else "WEIGHT_PH1_CALIB"
    if NATIONALITY_COL not in df.columns:
        return not_calculable("国籍・地域列がないため全体比を算出不能", "割合").to_dict()
    return weighted_share(
        df, NATIONALITY_COL, ctx.spec(NATIONALITY_COL), [weight_col], settings,
        condition=mask,
        denominator="全回答者（国籍・地域の有効回答者）",
        note="全体に占めるセグメントの推計割合",
    ).to_dict()


def _survey_notes(survey: str, prefecture_no: int | None,
                  imputation_notes: list[str]) -> list[str]:
    notes: list[str] = []
    if survey == "A1":
        notes.append(
            "全国調査（A1）による人ベース集計。金額変数の-99は未支出（0円相当）として"
            "分母に含め、不明（-98）・空欄とは区別する（仕様書付記3）。"
        )
    elif survey == "B1":
        if prefecture_no is None:
            notes.append(
                "地域調査（B1）での人ベース集計。属性構成・訪問先ランキング・平均泊数等は"
                "第1相ウェイト（WEIGHT_PH1_CALIB）で算出。"
                "都道府県別支出は単一都道府県（prefecture_no）指定時のみ算出可能。"
                "買物代16区分・娯楽等サービス費12区分・満足度・再訪意向はB1に設問がないため算出不能。"
            )
        else:
            pref_name = PREFECTURE_NAMES[prefecture_no - 1]
            notes.append(
                f"地域調査（B1）での人ベース集計（支出は{pref_name}の第2相ウェイト×比推定係数）。"
                "買物代16区分・娯楽等サービス費12区分・満足度・再訪意向はB1に設問がないため算出不能。"
            )
    else:
        notes.append("B2（クルーズ調査）は第2段階（D-06）のため未対応。")
    notes.extend(imputation_notes)
    return notes


def analyze_person(registry: DatasetRegistry, dataset_ids: list[str],
                   segment: dict[str, list] | None = None,
                   label: str | None = None,
                   prefecture_no: int | None = None,
                   settings: AggregateSettings | None = None) -> dict:
    """単一セグメントの人ベース分析結果を返す。"""
    settings = settings or AggregateSettings()
    items, survey, meta, imputation_notes = _load_dataset_items(
        registry, dataset_ids, prefecture_no, [segment or {}])
    period_ctxs = [it[2] for it in items]
    period_labels = [it[1] for it in items]
    per_seg, per_empty, lbl_overrides, filter_notes = resolve_period_filters(
        period_ctxs, segment, period_labels=period_labels, ref_ctx=period_ctxs[0])

    masks: list[pl.Series] = []
    applied: list[dict] = []
    auto_label = "全体"
    for idx, (_, _, p_ctx, p_df) in enumerate(items):
        m, app, al = segment_mask(
            p_df, p_ctx, per_seg[idx],
            forced_empty_axes=per_empty[idx],
            value_label_overrides=lbl_overrides,
        )
        masks.append(m)
        if idx == 0:
            applied, auto_label = app, al

    frames, ctx, harmonize_info = harmonize_nationality_frames(items)
    df = pl.concat(frames, how="diagonal_relaxed") if len(frames) > 1 else frames[0]
    mask = pl.concat(masks) if len(masks) > 1 else masks[0]
    seg_label = (label or "").strip() or auto_label
    seg_df = df.filter(mask)

    indicators = compute_indicators(ctx, seg_df, settings, prefecture_no)
    apply_nationality_harmonization(indicators, harmonize_info)
    shopping = _compute_shopping_items(ctx, seg_df, settings)
    entertainment = _compute_entertainment_items(ctx, seg_df, settings)
    destinations = _compute_destination_ranking(ctx, seg_df, settings)

    notes = _survey_notes(survey, prefecture_no, imputation_notes)
    if harmonize_info:
        notes.extend(harmonize_info.get("notes") or [])
    notes.extend(filter_notes)
    notes = list(dict.fromkeys(notes))

    return {
        "source_credit": SOURCE_CREDIT,
        "settings": settings.to_dict(),
        "weighted_label": "ウェイトバック集計" if settings.weighted else "非加重（参考）",
        "survey": survey,
        "prefecture_no": prefecture_no,
        "datasets": meta,
        "segment": {
            "label": seg_label,
            "filters": segment or {},
            "applied": applied,
        },
        "counts": {
            "n_total": df.height,
            "n_segment": seg_df.height,
            "share_of_total": _segment_share_cell(df, ctx, survey, mask, settings),
        },
        "indicators": indicators,
        "shopping_items": shopping,
        "entertainment_items": entertainment,
        "destination_ranking": destinations,
        "satisfaction": indicators.get("satisfaction"),
        "revisit_intention": indicators.get("revisit_intention"),
        "notes": notes,
    }


def contrast_cell_pair(key: str, label: str, kind: str, section: str,
                       target: dict | None, comparison: dict | None,
                       settings: AggregateSettings) -> dict:
    """2群のCell辞書を地域比較（regions/compare.py）と同じ対比形式へ整形する。"""
    row: dict = {
        "key": key,
        "label": label,
        "kind": kind,
        "section": section,
        "target": target,
        "comparison": comparison,
        "diff": None,
        "ratio": None,
        "share_diff_points": None,
        "missing_rate_diff": None,
        "missing_rate_weighted_diff": None,
        "flags": [],
    }
    if target and comparison:
        if target.get("value") is not None and comparison.get("value") is not None:
            row["diff"] = target["value"] - comparison["value"]
            row["ratio"] = (target["value"] / comparison["value"]
                            if comparison["value"] else None)
            if target.get("unit") == "割合":
                row["share_diff_points"] = (target["value"] - comparison["value"]) * 100
        missing_diffs: list[float] = []
        if target.get("missing_rate") is not None and comparison.get("missing_rate") is not None:
            row["missing_rate_diff"] = target["missing_rate"] - comparison["missing_rate"]
            missing_diffs.append(abs(row["missing_rate_diff"]))
        if (target.get("missing_rate_weighted") is not None
                and comparison.get("missing_rate_weighted") is not None):
            row["missing_rate_weighted_diff"] = (
                target["missing_rate_weighted"] - comparison["missing_rate_weighted"])
            missing_diffs.append(abs(row["missing_rate_weighted_diff"]))
        if missing_diffs and max(missing_diffs) > settings.missing_rate_threshold:
            row["flags"].append("両群の欠損率差が大きい（解釈に注意）")
        for group_label, cell in (("対象", target), ("比較", comparison)):
            for f in cell.get("flags") or []:
                prefixed = f"{group_label}：{f}"
                if prefixed not in row["flags"]:
                    row["flags"].append(prefixed)
    return row


def _contrast_item_list(section: str, prefix: str,
                        items_a: dict, items_b: dict,
                        settings: AggregateSettings) -> dict:
    """品目別内訳（買物16区分／娯楽12区分）の2セグメント間対比表を作る。"""
    if not items_a.get("calculable") or not items_b.get("calculable"):
        return {
            "calculable": False,
            "reason": items_a.get("reason") or items_b.get("reason") or "算出不能",
            "rows": [],
        }
    map_a = {item["key"]: item for item in items_a.get("items") or []}
    map_b = {item["key"]: item for item in items_b.get("items") or []}
    ordered_keys = [item["key"] for item in items_a.get("items") or []]
    for k in map_b:
        if k not in map_a:
            ordered_keys.append(k)
    rows: list[dict] = []
    for k in ordered_keys:
        a = map_a.get(k)
        b = map_b.get(k)
        base = a or b
        item_label = base["label"]
        if not (a and a.get("calculable")) or not (b and b.get("calculable")):
            reason = (a or {}).get("reason") or (b or {}).get("reason") or "算出不能"
            rows.append(contrast_cell_pair(
                f"{prefix}.{k}", item_label, "item", section,
                not_calculable(reason).to_dict(),
                not_calculable(reason).to_dict(),
                settings,
            ))
            continue
        for metric in METRIC_ORDER:
            rows.append(contrast_cell_pair(
                f"{prefix}.{k}.{metric}",
                f"{item_label}・{METRIC_LABELS[metric]}",
                "item",
                section,
                a.get(metric),
                b.get(metric),
                settings,
            ))
    return {"calculable": True, "reason": "", "rows": rows}


def _contrast_destinations(dest_a: dict, dest_b: dict,
                           settings: AggregateSettings) -> dict:
    if not dest_a.get("calculable") or not dest_b.get("calculable"):
        return {
            "calculable": False,
            "reason": dest_a.get("reason") or dest_b.get("reason") or "算出不能",
            "rows": [],
        }
    map_a = {item["prefecture_no"]: item for item in dest_a.get("items") or []}
    map_b = {item["prefecture_no"]: item for item in dest_b.get("items") or []}
    rows: list[dict] = []
    for no in sorted(set(map_a) | set(map_b)):
        a = map_a.get(no)
        b = map_b.get(no)
        pref_name = (a or b)["prefecture"]
        row = contrast_cell_pair(
            f"destination.{no}.visit_rate",
            f"{pref_name}・訪問率",
            "destination",
            "訪問先（都道府県別訪問率）",
            a["visit_rate"] if a else None,
            b["visit_rate"] if b else None,
            settings,
        )
        row["prefecture_no"] = no
        row["prefecture"] = pref_name
        rows.append(row)
    rows.sort(key=lambda r: (
        r["share_diff_points"] is None,
        -(abs(r["share_diff_points"]) if r["share_diff_points"] is not None else -1.0),
        r["prefecture_no"],
    ))
    return {"calculable": True, "reason": "", "rows": rows}


def compare_people(registry: DatasetRegistry, dataset_ids: list[str],
                   segment_a: dict[str, list] | None = None,
                   segment_b: dict[str, list] | None = None,
                   label_a: str | None = None,
                   label_b: str | None = None,
                   prefecture_no: int | None = None,
                   settings: AggregateSettings | None = None) -> dict:
    """2つのセグメントを比較し、主要指標・品目内訳・訪問先の対比表を返す。"""
    settings = settings or AggregateSettings()
    items, survey, meta, imputation_notes = _load_dataset_items(
        registry, dataset_ids, prefecture_no, [segment_a or {}, segment_b or {}])
    period_ctxs = [it[2] for it in items]
    period_labels = [it[1] for it in items]
    per_seg_a, per_empty_a, overrides_a, notes_a = resolve_period_filters(
        period_ctxs, segment_a, period_labels=period_labels, ref_ctx=period_ctxs[0])
    per_seg_b, per_empty_b, overrides_b, notes_b = resolve_period_filters(
        period_ctxs, segment_b, period_labels=period_labels, ref_ctx=period_ctxs[0])

    masks_a: list[pl.Series] = []
    masks_b: list[pl.Series] = []
    applied_a: list[dict] = []
    applied_b: list[dict] = []
    auto_a = "全体"
    auto_b = "全体"
    for idx, (_, _, p_ctx, p_df) in enumerate(items):
        ma, aa, la = segment_mask(
            p_df, p_ctx, per_seg_a[idx],
            forced_empty_axes=per_empty_a[idx],
            value_label_overrides=overrides_a,
        )
        mb, ab, lb = segment_mask(
            p_df, p_ctx, per_seg_b[idx],
            forced_empty_axes=per_empty_b[idx],
            value_label_overrides=overrides_b,
        )
        masks_a.append(ma)
        masks_b.append(mb)
        if idx == 0:
            applied_a, auto_a = aa, la
            applied_b, auto_b = ab, lb

    frames, ctx, harmonize_info = harmonize_nationality_frames(items)
    df = pl.concat(frames, how="diagonal_relaxed") if len(frames) > 1 else frames[0]
    mask_a = pl.concat(masks_a) if len(masks_a) > 1 else masks_a[0]
    mask_b = pl.concat(masks_b) if len(masks_b) > 1 else masks_b[0]
    name_a = (label_a or "").strip() or auto_a
    name_b = (label_b or "").strip() or auto_b
    df_a = df.filter(mask_a)
    df_b = df.filter(mask_b)
    overlap_n = int((mask_a & mask_b).sum())

    ind_a = compute_indicators(ctx, df_a, settings, prefecture_no)
    ind_b = compute_indicators(ctx, df_b, settings, prefecture_no)
    apply_nationality_harmonization(ind_a, harmonize_info)
    apply_nationality_harmonization(ind_b, harmonize_info)
    rows, ranking = contrast_rows(ind_a, ind_b, settings)

    shop_a = _compute_shopping_items(ctx, df_a, settings)
    shop_b = _compute_shopping_items(ctx, df_b, settings)
    ent_a = _compute_entertainment_items(ctx, df_a, settings)
    ent_b = _compute_entertainment_items(ctx, df_b, settings)
    dest_a = _compute_destination_ranking(ctx, df_a, settings)
    dest_b = _compute_destination_ranking(ctx, df_b, settings)

    notes = _survey_notes(survey, prefecture_no, imputation_notes)
    if harmonize_info:
        notes.extend(harmonize_info.get("notes") or [])
    notes.extend(notes_a)
    notes.extend(notes_b)
    if overlap_n > 0:
        notes.append(
            f"対象セグメントと比較セグメントに重複する回答者が{overlap_n}人含まれる"
            "（排他比較ではない点に注意）。"
        )
    notes = list(dict.fromkeys(notes))

    return {
        "source_credit": SOURCE_CREDIT,
        "settings": settings.to_dict(),
        "weighted_label": "ウェイトバック集計" if settings.weighted else "非加重（参考）",
        "survey": survey,
        "prefecture_no": prefecture_no,
        "datasets": meta,
        "segment_a": {"label": name_a, "filters": segment_a or {}, "applied": applied_a},
        "segment_b": {"label": name_b, "filters": segment_b or {}, "applied": applied_b},
        "counts": {
            "n_total": df.height,
            "n_target": df_a.height,
            "n_comparison": df_b.height,
            "n_overlap": overlap_n,
            "exclusive": overlap_n == 0,
        },
        "target_indicators": ind_a,
        "comparison_indicators": ind_b,
        "contrast": rows,
        "feature_ranking": ranking,
        "shopping_contrast": _contrast_item_list(
            "買物代品目別（16区分）", "shopping_item", shop_a, shop_b, settings),
        "entertainment_contrast": _contrast_item_list(
            "娯楽等サービス費品目別（12区分）", "entertainment_item", ent_a, ent_b, settings),
        "destination_contrast": _contrast_destinations(dest_a, dest_b, settings),
        "notes": notes,
    }
