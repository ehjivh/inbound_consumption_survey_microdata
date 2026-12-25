"""国籍・地域区分の年次差対応（ラベル対応付け・共通区分外除外・注記）。

A1・B1ともに2026年から 国籍･地域_c が21区分→24区分へ改訂され、
20=メキシコ、21=オーストラリア、22=北欧、23=中東、24=その他となった
（2025年までは20=オーストラリア、21=その他）。
コード値のまま時系列比較・複数期合算すると意味の異なる区分が混ざるため、
国籍・地域系軸（nationality / residence）はラベルで対応付ける。
"""
from __future__ import annotations

from collections.abc import Sequence

import polars as pl

from .indicators import NATIONALITY_COL, SEGMENT_AXES, DatasetContext

LABEL_MATCHED_AXES = frozenset({"nationality", "residence"})
_MISSING_STR_CODES = {"-98", "-99"}
_AXIS_LABELS: dict[str, str] = {key: label for key, label, _ in SEGMENT_AXES}


def _choice_sort_key(code: str) -> tuple[int, float, str]:
    try:
        return (0, float(code), code)
    except (TypeError, ValueError):
        return (1, 0.0, str(code))


def _normalize_code_str(raw: object) -> str:
    s = str(raw).strip()
    try:
        f = float(s)
        if f.is_integer():
            return str(int(f))
    except (TypeError, ValueError):
        pass
    return s


def _is_residual_label(label: str) -> bool:
    """「その他」のように、ラベルは同一でも他区分の増減で中身が変わる区分か。"""
    return "その他" in label.strip()


def _normalize_axis_key(axis: str) -> str:
    if axis == NATIONALITY_COL:
        return "nationality"
    return axis


def clean_axis_choices(
    ctx: DatasetContext,
    axis: str,
    agg_map: dict[str, str] | None = None,
) -> dict[str, str]:
    """欠損コード（-98/-99等）を除いた選択肢辞書 {code: label} を返す。"""
    col = ctx.resolve_alias(axis)
    if not col:
        return {}
    spec = ctx.spec(col)
    missing_codes = set(_MISSING_STR_CODES)
    for m in (spec.unknown, spec.not_applicable):
        if m is not None:
            missing_codes.add(str(m))
    raw = ctx.choices(col)
    cleaned: dict[str, str] = {}
    for code, label in raw.items():
        c = str(code).strip()
        if not c or c in missing_codes:
            continue
        lbl = str(label).strip() if label is not None else c
        mapped_code = (agg_map or {}).get(c, c)
        cleaned.setdefault(mapped_code, lbl)
    return cleaned


def _label_to_code_map(choices: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for code in sorted(choices.keys(), key=_choice_sort_key):
        lbl = choices[code]
        out.setdefault(lbl, code)
    return out


def _label_to_codes_map(choices: dict[str, str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for code in sorted(choices.keys(), key=_choice_sort_key):
        out.setdefault(choices[code], []).append(code)
    return out


def analyze_axis_alignment(
    period_schemas: Sequence[tuple[str, str, DatasetContext]],
    axis: str,
    axis_label: str | None = None,
    agg_map: dict[str, str] | None = None,
) -> dict:
    """複数期間で軸の選択肢区分が一致しているかを検査する。

    国籍・地域系軸（LABEL_MATCHED_AXES）はコード値ではなくラベルで対応付け、
    共通しない区分・コード意味が変わる区分・「その他」の内容変化を検出して注記する。
    """
    norm_axis = _normalize_axis_key(axis)
    ax_lbl = axis_label or _AXIS_LABELS.get(norm_axis, axis)
    per_period: list[tuple[str, str, dict[str, str]]] = [
        (ds_id, p_label, clean_axis_choices(ctx, norm_axis, agg_map=agg_map))
        for ds_id, p_label, ctx in period_schemas
    ]
    non_empty = [m for _, _, m in per_period if m]
    if not non_empty:
        return {
            "match_by": "code",
            "common_codes": None,
            "common_labels": None,
            "canonical_codes": {},
            "excluded_categories": [],
            "label_changes": [],
            "code_changes": [],
            "scope_changed_labels": [],
            "notes": [],
        }

    if norm_axis in LABEL_MATCHED_AXES:
        per_period_l2c = [
            (ds_id, p_label, _label_to_code_map(m))
            for ds_id, p_label, m in per_period
        ]
        non_empty_l2c = [lm for _, _, lm in per_period_l2c if lm]
        common_labels: set[str] = set(non_empty_l2c[0].keys())
        all_labels: set[str] = set()
        for lm in non_empty_l2c:
            common_labels &= set(lm.keys())
            all_labels |= set(lm.keys())

        # 最新期のコードを優先して一意な正規コードを割り当てる
        canonical_codes: dict[str, str] = {}
        used_codes: set[str] = set()
        numeric_codes = [
            int(float(c)) for _, _, lm in per_period_l2c for c in lm.values()
            if _choice_sort_key(c)[0] == 0 and float(c).is_integer()
        ]
        next_free = (max(numeric_codes) + 1) if numeric_codes else 1

        for _, _, lm in reversed(per_period_l2c):
            for lbl in sorted(lm.keys(), key=lambda l: _choice_sort_key(lm[l])):
                if lbl in canonical_codes:
                    continue
                code = lm[lbl]
                if code not in used_codes:
                    canonical_codes[lbl] = code
                    used_codes.add(code)
                else:
                    while str(next_free) in used_codes:
                        next_free += 1
                    canonical_codes[lbl] = str(next_free)
                    used_codes.add(str(next_free))
                    next_free += 1

        common_codes = {canonical_codes[lbl] for lbl in common_labels}

        excluded: list[dict] = []
        for lbl in sorted(all_labels - common_labels,
                          key=lambda l: _choice_sort_key(canonical_codes[l])):
            present_in = [plbl for _, plbl, lm in per_period_l2c if lbl in lm]
            missing_in = [plbl for _, plbl, lm in per_period_l2c if lbl not in lm]
            codes_by_period = {
                plbl: lm[lbl] for _, plbl, lm in per_period_l2c if lbl in lm
            }
            excluded.append({
                "code": canonical_codes[lbl],
                "label": lbl,
                "present_in": present_in,
                "missing_in": missing_in,
                "codes_by_period": codes_by_period,
                "reason": "全期に共通する区分ではないため連続系列から除外",
            })

        code_changes: list[dict] = []
        for lbl in sorted(common_labels,
                          key=lambda l: _choice_sort_key(canonical_codes[l])):
            codes_by_period = {
                plbl: lm[lbl] for _, plbl, lm in per_period_l2c if lbl in lm
            }
            if len(set(codes_by_period.values())) > 1:
                code_changes.append({
                    "label": lbl,
                    "codes_by_period": codes_by_period,
                    "canonical_code": canonical_codes[lbl],
                })

        scope_changed_labels: list[str] = []
        if excluded:
            scope_changed_labels = [
                lbl for lbl in sorted(common_labels,
                                      key=lambda l: _choice_sort_key(canonical_codes[l]))
                if _is_residual_label(lbl)
            ]

        notes: list[str] = []
        if excluded:
            names = "・".join(f"{e['label']}({e['code']})" for e in excluded[:10])
            suffix = " ほか" if len(excluded) > 10 else ""
            notes.append(
                f"「{ax_lbl}」で期によって選択肢区分が異なるため、"
                f"全期に共通しない{len(excluded)}項目（{names}{suffix}）を系列から除外した。"
            )
        if code_changes:
            parts = []
            for cc in code_changes[:10]:
                uniq = list(dict.fromkeys(cc["codes_by_period"].values()))
                parts.append(f"{cc['label']}（{'→'.join(uniq)}）")
            suffix = " ほか" if len(code_changes) > 10 else ""
            notes.append(
                f"「{ax_lbl}」で期によってコード番号の意味が変わる区分が"
                f"{len(code_changes)}件あるため（{'・'.join(parts)}{suffix}）、"
                "コード値ではなくラベルで対応付けた。"
            )
        if scope_changed_labels:
            ex_names = "・".join(e["label"] for e in excluded[:10])
            ex_suffix = " ほか" if len(excluded) > 10 else ""
            sc_names = "・".join(f"「{l}」" for l in scope_changed_labels)
            notes.append(
                f"「{ax_lbl}」の{sc_names}はラベルが同一でも、"
                f"区分変更（{ex_names}{ex_suffix}の追加・廃止）により含まれる国・地域の"
                "範囲が期によって異なるため、期をまたぐ単純比較や合算解釈に注意が必要。"
            )

        return {
            "match_by": "label",
            "common_codes": common_codes,
            "common_labels": common_labels,
            "canonical_codes": canonical_codes,
            "excluded_categories": excluded,
            "label_changes": [],
            "code_changes": code_changes,
            "scope_changed_labels": scope_changed_labels,
            "notes": notes,
        }

    # コード基準（従来互換）
    common = set(non_empty[0].keys())
    for m in non_empty[1:]:
        common &= set(m.keys())
    all_codes: set[str] = set()
    for _, _, m in per_period:
        all_codes |= set(m.keys())

    excluded = []
    for code in sorted(all_codes - common, key=_choice_sort_key):
        present_in = [lbl for _, lbl, m in per_period if code in m]
        missing_in = [lbl for _, lbl, m in per_period if code not in m]
        sample_label = next((m[code] for _, _, m in per_period if code in m), code)
        excluded.append({
            "code": code,
            "label": sample_label,
            "present_in": present_in,
            "missing_in": missing_in,
            "reason": "全期に共通する区分ではないため連続系列から除外",
        })

    label_changes: list[dict] = []
    for code in sorted(common, key=_choice_sort_key):
        labels_by_period = {lbl: m[code] for _, lbl, m in per_period if code in m}
        if len(set(labels_by_period.values())) > 1:
            label_changes.append({
                "code": code,
                "labels_by_period": labels_by_period,
            })

    notes = []
    if excluded:
        names = "・".join(f"{e['label']}({e['code']})" for e in excluded[:10])
        suffix = " ほか" if len(excluded) > 10 else ""
        notes.append(
            f"「{ax_lbl}」で期によって選択肢区分が異なるため、"
            f"全期に共通しない{len(excluded)}項目（{names}{suffix}）を系列から除外した。"
        )
    if label_changes:
        notes.append(
            f"「{ax_lbl}」でコードは同一だが期によって名称表記が異なる区分が"
            f"{len(label_changes)}件ある。"
        )
    return {
        "match_by": "code",
        "common_codes": common,
        "common_labels": None,
        "canonical_codes": {},
        "excluded_categories": excluded,
        "label_changes": label_changes,
        "code_changes": [],
        "scope_changed_labels": [],
        "notes": notes,
    }


def resolve_single_axis_values(
    ctx: DatasetContext,
    axis: str,
    raw_values: list,
) -> tuple[list, bool, list[str] | None]:
    """単一データセットのフィルタ値にラベル文字列が含まれる場合コードへ変換する。

    Returns: (resolved_values, forced_empty, value_labels_override)
    """
    norm_axis = _normalize_axis_key(axis)
    if norm_axis not in LABEL_MATCHED_AXES or not raw_values:
        return list(raw_values), False, None
    choices = clean_axis_choices(ctx, norm_axis)
    if not choices:
        return list(raw_values), False, None
    l2cs = _label_to_codes_map(choices)
    out: list[str] = []
    labels: list[str] = []
    any_label = False
    for raw in raw_values:
        s = str(raw).strip()
        if s in l2cs:
            any_label = True
            labels.append(s)
            for c in l2cs[s]:
                if c not in out:
                    out.append(c)
        else:
            norm = _normalize_code_str(raw)
            if norm in choices:
                labels.append(choices[norm])
            else:
                labels.append(s)
            if s not in out:
                out.append(s)
    if any_label and not out:
        return [], True, labels
    return out, False, (labels if any_label else None)


def resolve_period_filters(
    period_ctxs: Sequence[DatasetContext],
    filters: dict[str, list] | None,
    period_labels: Sequence[str] | None = None,
    ref_ctx: DatasetContext | None = None,
) -> tuple[list[dict[str, list]], list[set[str]], dict[str, list[str]], list[str]]:
    """複数期のフィルタ・セグメント条件をラベル基準で各期のコードへ解決する。

    指定ラベルが特定の期に存在しない場合は空リスト（無フィルタ）にせず、
    forced_empty_axes に入れて該当期を0行一致とする。
    """
    n = len(period_ctxs)
    p_labels = list(period_labels) if period_labels else [f"期{i + 1}" for i in range(n)]
    per_period_filters: list[dict[str, list]] = [{} for _ in range(n)]
    per_period_forced_empty: list[set[str]] = [set() for _ in range(n)]
    label_overrides: dict[str, list[str]] = {}
    notes: list[str] = []

    if not filters or n == 0:
        return per_period_filters, per_period_forced_empty, label_overrides, notes

    ref = ref_ctx or period_ctxs[0]

    for axis, raw_values in filters.items():
        if not raw_values:
            continue
        norm_axis = _normalize_axis_key(axis)
        if norm_axis not in LABEL_MATCHED_AXES:
            for i in range(n):
                per_period_filters[i][axis] = list(raw_values)
            continue

        per_choices = [clean_axis_choices(ctx, norm_axis) for ctx in period_ctxs]
        if not any(per_choices):
            for i in range(n):
                per_period_filters[i][axis] = list(raw_values)
            continue

        per_l2cs = [_label_to_codes_map(ch) for ch in per_choices]
        all_labels: set[str] = set()
        for l2c in per_l2cs:
            all_labels |= set(l2c.keys())
        label_sets_differ = len({frozenset(l2c.keys()) for l2c in per_l2cs if l2c}) > 1

        ref_choices = clean_axis_choices(ref, norm_axis)
        target_labels: list[str] = []
        unresolved: list = []
        for raw in raw_values:
            s = str(raw).strip()
            resolved_lbl: str | None = None
            if s in all_labels:
                resolved_lbl = s
            else:
                norm_code = _normalize_code_str(raw)
                if norm_code in ref_choices:
                    resolved_lbl = ref_choices[norm_code]
                else:
                    for ch in per_choices:
                        if norm_code in ch:
                            resolved_lbl = ch[norm_code]
                            break
            if resolved_lbl is not None:
                if resolved_lbl not in target_labels:
                    target_labels.append(resolved_lbl)
            else:
                unresolved.append(raw)

        if target_labels:
            label_overrides[axis] = list(target_labels)

        for i in range(n):
            if not target_labels:
                per_period_filters[i][axis] = list(unresolved)
                continue
            codes: list[str] = []
            for lbl in target_labels:
                for c in per_l2cs[i].get(lbl, []):
                    if c not in codes:
                        codes.append(c)
            if codes:
                per_period_filters[i][axis] = codes
            else:
                per_period_forced_empty[i].add(axis)

        if n > 1 and target_labels:
            ax_lbl = _AXIS_LABELS.get(norm_axis, axis)
            for lbl in target_labels:
                present_pairs = [
                    (p_labels[i], per_l2cs[i][lbl])
                    for i in range(n)
                    if lbl in per_l2cs[i]
                ]
                missing_periods = [
                    p_labels[i] for i in range(n) if lbl not in per_l2cs[i]
                ]
                if missing_periods:
                    notes.append(
                        f"「{ax_lbl}」の「{lbl}」は{'・'.join(missing_periods)}に区分が存在しないため、"
                        "該当期は0件として集計した。"
                    )
                flat_codes = [cs[0] for _, cs in present_pairs if cs]
                if len(set(flat_codes)) > 1:
                    uniq = list(dict.fromkeys(flat_codes))
                    notes.append(
                        f"「{ax_lbl}」の「{lbl}」は期によってコードが異なるため"
                        f"（{'→'.join(uniq)}）、ラベルで対応付けて抽出した。"
                    )
                if _is_residual_label(lbl) and label_sets_differ:
                    notes.append(
                        f"「{ax_lbl}」の「{lbl}」はラベルが同一でも、"
                        "期ごとの区分変更により含まれる国・地域の範囲が異なるため解釈に注意が必要。"
                    )

    return per_period_filters, per_period_forced_empty, label_overrides, list(dict.fromkeys(notes))


def _harmonized_context(latest_ctx: DatasetContext, canonical_codes: dict[str, str]) -> DatasetContext:
    """元のschema辞書を破壊せず、国籍選択肢だけを正規コード表へ差し替えたDatasetContextを返す。"""
    canonical_choices = {
        code: lbl
        for lbl, code in sorted(canonical_codes.items(), key=lambda kv: _choice_sort_key(kv[1]))
    }
    new_vars = []
    found = False
    for v in latest_ctx.schema.get("variables", []):
        if v.get("name") == NATIONALITY_COL:
            vc = dict(v)
            vc["choices"] = dict(canonical_choices)
            new_vars.append(vc)
            found = True
        else:
            new_vars.append(v)
    if not found:
        new_vars.append({
            "name": NATIONALITY_COL,
            "label": NATIONALITY_COL,
            "var_type": "カテゴリ",
            "choices": dict(canonical_choices),
            "missing": {"unknown": -98, "not_applicable": -99},
            "expanded_names": [NATIONALITY_COL],
        })
    new_schema = dict(latest_ctx.schema)
    new_schema["variables"] = new_vars
    return DatasetContext(latest_ctx.survey, new_schema)


def harmonize_nationality_frames(
    period_items: Sequence[tuple[str, str, DatasetContext, pl.DataFrame]],
) -> tuple[list[pl.DataFrame], DatasetContext, dict | None]:
    """複数期合算前に各期の 国籍･地域_c コードをラベル基準の正規コードへ同時置換する。

    共通区分外の行（例: 2026年のメキシコ・北欧・中東）も推計母数・分母を維持するため
    削除や欠損化は行わず、正規コードとして保持する。
    """
    if not period_items:
        raise ValueError("period_items が空である")
    if len(period_items) == 1:
        return [period_items[0][3]], period_items[0][2], None

    info = analyze_axis_alignment(
        [(ds_id, p_label, ctx) for ds_id, p_label, ctx, _ in period_items],
        "nationality",
    )
    if info["match_by"] != "label" or (
        not info["code_changes"] and not info["excluded_categories"]
    ):
        return [df for _, _, _, df in period_items], period_items[-1][2], None

    canonical_codes: dict[str, str] = info["canonical_codes"]
    harmonized_frames: list[pl.DataFrame] = []
    for _, _, ctx, df in period_items:
        if NATIONALITY_COL not in df.columns or df[NATIONALITY_COL].dtype == pl.Null:
            harmonized_frames.append(df)
            continue
        choices = clean_axis_choices(ctx, "nationality")
        code_map = {
            old_c: canonical_codes[lbl]
            for old_c, lbl in choices.items()
            if lbl in canonical_codes and old_c != canonical_codes[lbl]
        }
        if not code_map:
            harmonized_frames.append(df)
            continue
        series = df[NATIONALITY_COL]
        if series.dtype == pl.Utf8:
            replaced = series.str.strip_chars().replace(code_map)
        else:
            num_map: dict[float, float] = {}
            for old_c, new_c in code_map.items():
                try:
                    num_map[float(old_c)] = float(new_c)
                except ValueError:
                    continue
            replaced = (
                series.cast(pl.Float64, strict=False).replace(num_map)
                if num_map else series
            )
        harmonized_frames.append(df.with_columns(replaced.alias(NATIONALITY_COL)))

    harmonized_ctx = _harmonized_context(period_items[-1][2], canonical_codes)
    return harmonized_frames, harmonized_ctx, info


def apply_nationality_harmonization(indicators: dict, info: dict | None) -> None:
    """複数期合算後の composition_nationality から共通区分外を除外し注記を付与する。"""
    if not info:
        return
    comp = indicators.get("composition_nationality")
    if not isinstance(comp, dict) or not comp.get("calculable"):
        return
    excluded_labels = {e["label"] for e in info.get("excluded_categories") or []}
    scope_changed = set(info.get("scope_changed_labels") or [])
    filtered_items = []
    for item in comp.get("items") or []:
        lbl = str(item.get("label", "")).strip()
        if lbl in excluded_labels:
            continue
        if lbl in scope_changed:
            item = dict(item)
            item["scope_changed"] = True
            item["note"] = "ラベルは同一だが区分変更により含まれる国・地域の範囲が期によって異なる"
        filtered_items.append(item)
    comp["items"] = filtered_items
    comp["excluded_categories"] = list(info.get("excluded_categories") or [])
    comp["code_changes"] = list(info.get("code_changes") or [])
    comp["scope_changed_labels"] = list(info.get("scope_changed_labels") or [])
    comp["notes"] = list(info.get("notes") or [])
