"""集計APIのサービス層: データセット選択・フィルタ・グループ化の汎用化。"""
from __future__ import annotations

import polars as pl

from ..ingest.registry import SOURCE_CREDIT, DatasetRegistry, IngestError
from .core import AggregateSettings
from .harmonize import resolve_period_filters, resolve_single_axis_values
from .indicators import (ALIASES, NATIONALITY_COL, PREFECTURE_NAMES,
                         DatasetContext, compute_indicators)

GROUP_BY_CHOICES = ["none", "nationality", "purpose", "companion", "arrangement",
                    "visit_count", "sex_age", "exit_port", "entry_port",
                    "prefecture", "dataset"]


class AggregateError(ValueError):
    pass


def _needed_columns(ctx: DatasetContext, df_columns: list[str],
                    prefecture_no: int | None, group_by: str,
                    filters: dict[str, list]) -> list[str]:
    cols = {NATIONALITY_COL, "泊数", "滞在日数"}
    for alias in ALIASES:
        col = ctx.resolve_alias(alias)
        if col:
            cols.add(col)
    cols.update(filters.keys())
    if ctx.survey == "A1":
        cols.update(["WEIGHT", "WEIGHT_H", "F_g_P", "F_g", "H1", "H2"])
        cols.update(v for v in ctx.variables if v.startswith("WEIGHT"))
        for v in ctx.variables:
            if v.startswith("F_") and (v.endswith("_P") or v in
                                       ("F_a", "F_b", "F_c", "F_d", "F_e", "F_f")):
                cols.add(v)
        if prefecture_no:
            cols.add(f"D1_pref_{prefecture_no}")
        if group_by == "prefecture":
            cols.update(f"D1_pref_{i}" for i in range(1, 48))
    elif ctx.survey == "B1":
        cols.update(["WEIGHT_PH1_CALIB", "F1_c", "F2_c", "WEIGHT_F1", "WEIGHT_F2"])
        prefs = range(1, 48) if group_by == "prefecture" else (
            [prefecture_no] if prefecture_no else [])
        for no in prefs:
            cols.update([f"C1_pref_{no}", f"C3_pref_{no}", f"C4総額_pref_{no}",
                         f"WEIGHT_PH2_{no}"])
            for template in ("C4a_pref_{no}", "C4b_pref_{no}", "C4域間交通_pref_{no}",
                             "C4域内交通_pref_{no}", "C4i_pref_{no}",
                             "C4j_pref_{no}", "C4k_pref_{no}"):
                cols.add(template.format(no=no))
        cols.update(v for v in ctx.variables if v.startswith("WEIGHT_PH2_RATIO"))
    return [c for c in sorted(cols) if c in df_columns]


def _apply_filters(
    df: pl.DataFrame,
    ctx: DatasetContext,
    filters: dict[str, list],
    *,
    forced_empty_axes: set[str] | None = None,
) -> tuple[pl.DataFrame, list[dict]]:
    applied = []
    forced_empty = forced_empty_axes or set()
    for name, values in filters.items():
        if name in forced_empty:
            col = ctx.resolve_alias(name) or name
            df = df.head(0)
            applied.append({"filter": name, "variable": col, "values": []})
            continue
        if not values:
            continue
        col = ctx.resolve_alias(name) or name
        if col not in df.columns:
            raise AggregateError(f"フィルタ変数が存在しない: {name}")
        resolved_values, is_empty, _ = resolve_single_axis_values(ctx, name, values)
        if is_empty:
            df = df.head(0)
            applied.append({"filter": name, "variable": col, "values": values})
            continue
        series = df[col]
        if series.dtype == pl.Null:
            mask = pl.Series([False] * df.height, dtype=pl.Boolean)
        elif series.dtype == pl.Utf8:
            mask = series.is_in([str(v) for v in resolved_values])
        else:
            try:
                num_vals = [float(v) for v in resolved_values]
            except (TypeError, ValueError) as exc:
                raise AggregateError(
                    f"フィルタ値が数値列 {name}（{col}）と一致しない: {values}") from exc
            numeric = series.cast(pl.Float64, strict=False)
            mask = numeric.is_in(num_vals)
        df = df.filter(mask.fill_null(False))
        applied.append({"filter": name, "variable": col, "values": values})
    for name in sorted(forced_empty):
        if name not in filters:
            col = ctx.resolve_alias(name) or name
            df = df.head(0)
            applied.append({"filter": name, "variable": col, "values": []})
    return df, applied


def aggregate_indicators(registry: DatasetRegistry, dataset_ids: list[str],
                         filters: dict[str, list] | None = None,
                         group_by: str = "none",
                         prefecture_no: int | None = None,
                         settings: AggregateSettings | None = None) -> dict:
    """基本指標セットをグループごとに算出する。

    group_by=prefecture は都道府県ごとの指標（訪問者ベース。重複計上あり）。
    group_by=dataset は調査回（期）ごとの指標。
    """
    settings = settings or AggregateSettings()
    filters = filters or {}
    if group_by not in GROUP_BY_CHOICES:
        raise AggregateError(f"group_by が不正: {group_by}")
    if prefecture_no is not None and not 1 <= prefecture_no <= 47:
        raise AggregateError("prefecture_no は1〜47")
    if not dataset_ids:
        raise AggregateError("dataset_ids が空")

    prepared: list[tuple[str, dict, str, DatasetContext]] = []
    for dataset_id in dataset_ids:
        entry = registry.get(dataset_id)
        if not entry:
            raise AggregateError(f"未取り込みのデータセット: {dataset_id}")
        survey = entry["identity"]["survey"]
        schema = registry.load_schema(dataset_id)
        ctx = DatasetContext(survey, schema)
        prepared.append((dataset_id, entry, survey, ctx))

    per_period_filters, per_period_forced_empty, _, _ = resolve_period_filters(
        [p[3] for p in prepared],
        filters,
        period_labels=[p[0] for p in prepared],
        ref_ctx=prepared[0][3],
    )

    groups: list[dict] = []
    meta_datasets = []
    for idx, (dataset_id, entry, survey, ctx) in enumerate(prepared):
        ds_filters = per_period_filters[idx]
        ds_forced_empty = per_period_forced_empty[idx]
        lf = registry.scan_dataset(dataset_id)
        all_columns = lf.collect_schema().names()
        needed = _needed_columns(ctx, all_columns, prefecture_no, group_by,
                                 {ctx.resolve_alias(k) or k: v
                                  for k, v in ds_filters.items()})
        df = lf.select(needed).collect()
        df, applied = _apply_filters(df, ctx, ds_filters,
                                     forced_empty_axes=ds_forced_empty)
        meta_datasets.append({"dataset_id": dataset_id, "survey": survey,
                              "identity": entry["identity"], "rows_filtered": df.height,
                              "applied_filters": applied})
        if group_by == "dataset" or group_by == "none":
            groups.append({
                "group": {"key": dataset_id, "label": dataset_id},
                "dataset_id": dataset_id, "survey": survey,
                "indicators": compute_indicators(ctx, df, settings, prefecture_no),
            })
        elif group_by == "prefecture":
            flag_prefix = "D1_pref_" if survey == "A1" else "C1_pref_"
            for no in range(1, 48):
                flag_col = f"{flag_prefix}{no}"
                if flag_col not in df.columns:
                    continue
                visited = df.filter(
                    (df[flag_col].cast(pl.Float64, strict=False) == 1).fill_null(False))
                # B1は第1相指標を当該県訪問者で、訪問率と第2相支出指標を
                # 全体で集計する。A1も通常指標は訪問者、訪問率は全体が分母。
                note = ("第1相指標は当該都道府県訪問者のみで集計し、訪問率・"
                        "都道府県訪問者数と第2相支出指標は全体（第2相回答者）で"
                        "集計する（複数県訪問者は重複計上）"
                        if survey == "B1" else
                        "当該都道府県訪問者のみで集計し、訪問率・都道府県訪問者数は"
                        "全体を分母とする（複数県訪問者は重複計上）")
                groups.append({
                    "group": {"key": str(no), "label": PREFECTURE_NAMES[no - 1]},
                    "dataset_id": dataset_id, "survey": survey,
                    "note": note,
                    "indicators": compute_indicators(
                        ctx, df, settings, no, group_df=visited),
                })
        else:
            col = ctx.resolve_alias(group_by)
            if col is None or col not in df.columns:
                raise AggregateError(f"{survey}では group_by={group_by} に対応する変数がない")
            choices = ctx.choices(col)
            values = df[col]
            if values.dtype == pl.Utf8:
                keys = sorted({v for v in values.to_list() if v not in (None, "")})
                masks = {k: (values == k).fill_null(False) for k in keys}
            else:
                numeric = values.cast(pl.Float64, strict=False)
                codes = sorted({float(v) for v in numeric.to_list()
                                if v is not None and v not in (-98.0, -99.0)})
                keys = [str(int(c)) if float(c).is_integer() else str(c) for c in codes]
                masks = {k: (numeric == float(k)).fill_null(False) for k in keys}
            for key in keys:
                sub = df.filter(masks[key])
                groups.append({
                    "group": {"key": key, "label": choices.get(key, key)},
                    "dataset_id": dataset_id, "survey": survey,
                    "indicators": compute_indicators(ctx, sub, settings, prefecture_no),
                })
    return {
        "source_credit": SOURCE_CREDIT,
        "settings": settings.to_dict(),
        "weighted_label": "ウェイトバック集計" if settings.weighted else "非加重（参考）",
        "group_by": group_by,
        "prefecture_no": prefecture_no,
        "datasets": meta_datasets,
        "groups": groups,
    }
