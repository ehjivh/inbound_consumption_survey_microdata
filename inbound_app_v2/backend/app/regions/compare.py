"""地域比較（仕様書第3.3節・第4節）: 対比表・特色ランキング・周遊構造。

強み・弱みの自動文章化は行わず、差の大きさと標本の確からしさ
（有効n、欠損率、両群の欠損率差）を並べた根拠表までとする。
"""
from __future__ import annotations

import polars as pl

from ..aggregate.core import AggregateSettings, not_calculable
from ..aggregate.harmonize import (apply_nationality_harmonization,
                                   harmonize_nationality_frames,
                                   resolve_period_filters)
from ..aggregate.indicators import (PREFECTURE_NAMES, DatasetContext,
                                    compute_indicators)
from ..aggregate.service import _needed_columns
from ..ingest.registry import SOURCE_CREDIT, DatasetRegistry
from .definitions import (RegionError, definition_prefectures,
                          is_single_prefecture_definition)
from .membership import (METHOD_NOTES, code_columns,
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
# 対比表のセクション（この順序で固定表示する）
SECTION_BASIC = "基本概況"
SECTION_SPENDING = "費目別支出"
SECTION_COMPOSITION = "属性構成"
SECTION_SATISFACTION = "満足度・再訪意向"
SECTION_ORDER = [SECTION_BASIC, SECTION_SPENDING,
                 SECTION_COMPOSITION, SECTION_SATISFACTION]
# 基本概況内の表示順
BASIC_ORDER = [
    "visitors", "prefecture_visitors", "visit_rate",
    "avg_nights", "avg_nights_prefecture", "avg_stay_days",
    "spending_total_per_person", "spending_travel_per_person",
    "spending_per_night", "spending_per_day",
]
COMPOSITION_ORDER = [
    "repeater_rate", "composition_nationality", "composition_purpose",
    "composition_companion", "composition_arrangement",
    "composition_visit_count",
]
SATISFACTION_ORDER = [
    "satisfaction", "revisit_intention", "composition_f1", "composition_f2",
]
# 英語内部キーの日本語ラベル
VARIANT_LABELS = {
    "package_allocated": "パッケージ配分後",
    "travel_spending": "旅行中支出（配分前）",
}
METRIC_LABELS = {
    "purchase_rate": "購入率",
    "purchaser_unit_price": "購入者単価",
    "mean_all": "全員平均",
    "top2_rate": "上位2区分計",
    "mean_score": "平均スコア（小さいほど高評価）",
}
METRIC_ORDER = ["mean_all", "purchase_rate", "purchaser_unit_price"]
SCALE_LABELS = {
    "satisfaction": "訪日満足度",
    "revisit_intention": "再訪意向",
}


def _is_cell(v) -> bool:
    return isinstance(v, dict) and "value" in v and "n_valid" in v


def _section_and_rank(key: str, kind: str) -> tuple[str, int]:
    """対比表のセクションとセクション内の表示順位を決める。"""
    if kind == "spending":
        return SECTION_SPENDING, 0
    base = key.split(".")[0]
    if base in BASIC_ORDER:
        return SECTION_BASIC, BASIC_ORDER.index(base)
    if base in COMPOSITION_ORDER:
        return SECTION_COMPOSITION, COMPOSITION_ORDER.index(base)
    if base in SATISFACTION_ORDER:
        return SECTION_SATISFACTION, SATISFACTION_ORDER.index(base)
    if kind == "composition":
        return SECTION_COMPOSITION, len(COMPOSITION_ORDER)
    return SECTION_BASIC, len(BASIC_ORDER)


def _flatten(indicators: dict) -> list[dict]:
    """指標辞書を対比可能な行へ平坦化する。

    ラベルは日本語化し、セクション（基本概況→費目別支出→属性構成→
    満足度・再訪意向）とセクション内の意味順で並べる。各行に section を付ける。
    """
    rows = []

    def add(key: str, label: str, kind: str, cell: dict) -> None:
        section, rank = _section_and_rank(key, kind)
        rows.append({"key": key, "label": label, "kind": kind,
                     "section": section, "_rank": rank,
                     "_seq": len(rows), "cell": cell})

    for key, v in indicators.items():
        if _is_cell(v):
            add(key, INDICATOR_LABELS.get(key, key), "indicator", v)
        elif key == "spending_by_category" and isinstance(v, dict):
            if v.get("calculable") is False:
                add("spending_by_category", "費目別支出", "spending",
                    not_calculable(v.get("reason", "算出不能")).to_dict())
                continue
            for cat_key, entry in v.items():
                if not isinstance(entry, dict):
                    continue
                label = entry.get("label", cat_key)
                if entry.get("calculable") is False:
                    add(f"spending.{cat_key}", label, "spending",
                        not_calculable(entry.get("reason", "算出不能")).to_dict())
                    continue
                for variant in ("package_allocated", "travel_spending"):
                    sub = entry.get(variant)
                    if isinstance(sub, dict):
                        for metric in METRIC_ORDER:
                            cell = sub.get(metric)
                            if _is_cell(cell):
                                add(f"spending.{cat_key}.{variant}.{metric}",
                                    f"{label}（{VARIANT_LABELS[variant]}）・"
                                    f"{METRIC_LABELS[metric]}",
                                    "spending", cell)
                for metric in METRIC_ORDER:
                    if _is_cell(entry.get(metric)):
                        add(f"spending.{cat_key}.{metric}",
                            f"{label}・{METRIC_LABELS[metric]}",
                            "spending", entry[metric])
        elif isinstance(v, dict) and v.get("calculable") is False:
            label = (SCALE_LABELS.get(key) or COMPOSITION_LABELS.get(key)
                     or INDICATOR_LABELS.get(key, key))
            kind = "composition" if key.startswith("composition_") else "indicator"
            add(key, label, kind,
                not_calculable(v.get("reason", "算出不能")).to_dict())
        elif isinstance(v, dict) and v.get("calculable") and "items" in v:
            for item in v["items"]:
                add(f"{key}.{item['code']}",
                    f"{COMPOSITION_LABELS.get(key, key)}: {item['label']}",
                    "composition", item["cell"])
        elif isinstance(v, dict) and v.get("calculable") and "distribution" in v:
            scale_label = SCALE_LABELS.get(key, key)
            for item in v["distribution"]:
                add(f"{key}.{item['code']}",
                    f"{scale_label}: {item['label']}",
                    "composition", item["cell"])
            for metric in ("top2_rate", "mean_score"):
                if _is_cell(v.get(metric)):
                    add(f"{key}.{metric}",
                        f"{scale_label}・{METRIC_LABELS[metric]}",
                        "indicator", v[metric])
    rows.sort(key=lambda r: (SECTION_ORDER.index(r["section"]),
                             r["_rank"], r["_seq"]))
    return rows

def _excluded_from_ranking(key: str) -> bool:
    """特色ランキングから外す自明・重複の割合指標。

    - visit_rate: 対象地域の定義上ほぼ自明に高くなるため外す。
    - 費目の travel_spending（配分前）購入率: package_allocated（配分後）
      購入率と重複するため、配分後を既定として配分前を外す。
    対比表自体にはどちらも残す。
    """
    return key == "visit_rate" or key.endswith(".travel_spending.purchase_rate")


def contrast_rows(target_ind: dict, comparison_ind: dict,
                  settings: AggregateSettings) -> tuple[list[dict], list[dict]]:
    """対比表と特色ランキング（構成比差の絶対値順）を作る。

    対比表はセクション順（基本概況→費目別支出→属性構成→満足度・再訪意向）
    に固定し、各行に section を付ける。警告フラグは対象／比較の群を明示する。
    ランキングの小標本判定は分母 n（n_valid=実際の計算分母件数）で行い、
    カテゴリ該当 n（n_matched）も併記して区別できるようにする。
    """
    t_rows = {r["key"]: r for r in _flatten(target_ind)}
    c_rows = {r["key"]: r for r in _flatten(comparison_ind)}

    def order_key(key: str):
        r = t_rows.get(key) or c_rows.get(key)
        return (SECTION_ORDER.index(r["section"]), r["_rank"], r["_seq"], key)

    rows, ranking, ranking_low_n = [], [], []
    for key in sorted(set(t_rows) | set(c_rows), key=order_key):
        t = t_rows.get(key, {}).get("cell")
        c = c_rows.get(key, {}).get("cell")
        base_row = t_rows.get(key) or c_rows.get(key)
        label, kind, section = base_row["label"], base_row["kind"], base_row["section"]
        row = {"key": key, "label": label, "kind": kind, "section": section,
               "target": t, "comparison": c,
               "diff": None, "ratio": None, "share_diff_points": None,
               "missing_rate_diff": None, "missing_rate_weighted_diff": None,
               "flags": []}
        if t and c:
            if t["value"] is not None and c["value"] is not None:
                row["diff"] = t["value"] - c["value"]
                row["ratio"] = t["value"] / c["value"] if c["value"] else None
                if t.get("unit") == "割合":
                    row["share_diff_points"] = (t["value"] - c["value"]) * 100
            missing_diffs = []
            if t.get("missing_rate") is not None and c.get("missing_rate") is not None:
                row["missing_rate_diff"] = t["missing_rate"] - c["missing_rate"]
                missing_diffs.append(abs(row["missing_rate_diff"]))
            if t.get("missing_rate_weighted") is not None \
                    and c.get("missing_rate_weighted") is not None:
                row["missing_rate_weighted_diff"] = (
                    t["missing_rate_weighted"] - c["missing_rate_weighted"])
                missing_diffs.append(abs(row["missing_rate_weighted_diff"]))
            if missing_diffs and max(missing_diffs) > settings.missing_rate_threshold:
                row["flags"].append("両群の欠損率差が大きい（解釈に注意）")
            for group_label, cell in (("対象", t), ("比較", c)):
                for f in cell.get("flags") or []:
                    prefixed = f"{group_label}：{f}"
                    if prefixed not in row["flags"]:
                        row["flags"].append(prefixed)
        rows.append(row)
        # 特色ランキング: 構成比・購入率等の割合指標の差で順位付けする
        if row["share_diff_points"] is not None and t and c \
                and not _excluded_from_ranking(key):
            entry = {
                "key": key, "label": label, "section": section,
                "target_value": t["value"], "comparison_value": c["value"],
                "share_diff_points": row["share_diff_points"],
                "target_n_valid": t["n_valid"], "comparison_n_valid": c["n_valid"],
                # 順位付けの小標本判定はカテゴリ該当件数でなく分母の有効nで行う。
                # n_valid は実際の計算分母件数（金額の-99未支出を含む）である。
                "target_denominator_n": t["n_valid"],
                "comparison_denominator_n": c["n_valid"],
                "target_n_matched": t.get("n_matched"),
                "comparison_n_matched": c.get("n_matched"),
                "target_n_unspent": t.get("n_unspent"),
                "comparison_n_unspent": c.get("n_unspent"),
                "target_missing_rate": t.get("missing_rate"),
                "comparison_missing_rate": c.get("missing_rate"),
                "missing_rate_diff": row["missing_rate_diff"],
                "flags": list(row["flags"]),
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


def _clean_code(raw) -> str | None:
    """訪問地・港コードを正規化し、欠損コード（-98/-99・負数・空欄）を除く。"""
    if raw is None:
        return None
    code = str(raw).strip()
    if not code:
        return None
    # "-98.0" のような数値文字列は整数表記へ寄せる（先行ゼロのある
    # 文字列コードはそのまま保持する）
    if code.lstrip("-").replace(".", "", 1).isdigit() and "." in code:
        try:
            f = float(code)
        except ValueError:
            f = None
        if f is not None and f.is_integer():
            code = str(int(f))
    try:
        if float(code) < 0:
            return None
    except ValueError:
        pass
    if code in ("-98", "-99"):
        return None
    return code


def itinerary(df: pl.DataFrame, survey: str, definition: dict,
              target_mask: pl.Series, places: list[dict],
              settings: AggregateSettings, top_n: int = 20,
              ctx: DatasetContext | None = None) -> dict:
    """周遊構造: 併訪先、前後の訪問地、出入国港、地域内訳。

    対象地域訪問者の行のみを走査する。exclude_place_codes は対象コードから
    差し引く。都道府県を明示した定義（都道府県プリセット等）では、当該
    都道府県内の市区町村・スポットを地域内訳に計上する。欠損コード
    （-98/-99・負数）は周遊・出入国港のいずれにも数えない。
    各項目に n・weighted（加重件数）・share_of_target（対象地域訪問者に
    占める加重割合）・small_n（小標本警告）を付ける。
    """
    place_name = {str(p["place_code"]): p.get("place_name")
                  for p in places if p.get("place_code")}
    # 訪問地リストには海外港（都道府県番号50）・その他空港等（99）が含まれる。
    # 都道府県として扱えるのは1〜47のみであり、範囲外は併訪都道府県へ数えない
    # （B1実データ検証でIndexErrorとして顕在化した）。
    place_pref = {str(p["place_code"]): p.get("prefecture_no")
                  for p in places if p.get("place_code")
                  and isinstance(p.get("prefecture_no"), int)
                  and 1 <= p["prefecture_no"] <= 47}
    exclude_codes = {str(c) for c in definition.get("exclude_place_codes") or []}
    target_codes = {str(p["code"]) for p in definition.get("places") or []} \
        - exclude_codes
    # 地域内訳の判定に使うのは明示された都道府県のみ。訪問地の所属県まで
    # 広げると、泉州のような訪問地定義で県内の他市まで対象扱いになる。
    explicit_prefs = {int(n) for n in definition.get("prefecture_nos") or []}
    target_prefs = set(definition_prefectures(definition))

    # 対象地域訪問者の行のみに絞ってから走査する
    tdf = df.filter(target_mask)
    weights = _weight_values(tdf, survey, settings)
    code_cols = code_columns(survey, tdf.columns)
    # _code 列と _pref 列は位置インデックスでなく列名で対応付ける
    pref_col_for = {
        c: c.replace("_code", "_pref")
        for c in code_cols
        if c.replace("_code", "_pref") in tdf.columns
    }
    code_series = {c: _code_series(tdf, c).to_list() for c in code_cols}
    pref_series = {pcol: tdf[pcol].cast(pl.Float64, strict=False).to_list()
                   for pcol in set(pref_col_for.values())}
    sequences: list[list[tuple[str | None, int | None]]] = []
    for i in range(tdf.height):
        seq = []
        for c in code_cols:
            code = _clean_code(code_series[c][i])
            pref = None
            pcol = pref_col_for.get(c)
            if pcol is not None:
                pv = pref_series[pcol][i]
                # -98/-99等の欠損・範囲外の都道府県番号は除く
                pref = int(pv) if pv is not None and 1 <= pv <= 47 else None
            if code or pref:
                seq.append((code, pref if pref is not None
                            else place_pref.get(code or "")))
        sequences.append(seq)

    def is_target(code, pref) -> bool:
        return (code in target_codes) or (
            pref in explicit_prefs and code not in exclude_codes)

    co_visit: dict[str, dict] = {}
    co_pref: dict[int, dict] = {}
    prev_places: dict[str, dict] = {}
    next_places: dict[str, dict] = {}
    internal: dict[str, dict] = {}
    total_w = sum(weights)

    def add(store, key, label, i):
        e = store.setdefault(key, {"key": key, "label": label, "n": 0,
                                   "weighted": 0.0})
        e["n"] += 1
        e["weighted"] += weights[i]

    for i, seq in enumerate(sequences):
        seen_codes, seen_prefs = set(), set()
        seen_prev, seen_next = set(), set()
        for pos, (code, pref) in enumerate(seq):
            if code and is_target(code, pref) and code not in seen_codes:
                add(internal, code, place_name.get(code, code), i)
            if code and not is_target(code, pref) \
                    and code not in exclude_codes and code not in seen_codes:
                add(co_visit, code, place_name.get(code, code), i)
            if code:
                seen_codes.add(code)
            if pref and pref not in target_prefs and pref not in seen_prefs:
                add(co_pref, pref, PREFECTURE_NAMES[pref - 1], i)
            if pref:
                seen_prefs.add(pref)
            if is_target(code, pref):
                if pos > 0:
                    pc, pp = seq[pos - 1]
                    if pc and not is_target(pc, pp) and pc not in seen_prev:
                        add(prev_places, pc, place_name.get(pc, pc), i)
                        seen_prev.add(pc)
                if pos + 1 < len(seq):
                    nc, np = seq[pos + 1]
                    if nc and not is_target(nc, np) and nc not in seen_next:
                        add(next_places, nc, place_name.get(nc, nc), i)
                        seen_next.add(nc)

    def ranking(store: dict) -> list[dict]:
        out = sorted(store.values(), key=lambda e: -e["weighted"])[:top_n]
        result = []
        for e in out:
            small_n = e["n"] < settings.small_n_threshold
            suppressed = small_n and settings.small_n_mode == "suppress"
            result.append({
                "key": e["key"],
                "label": e["label"],
                "n": e["n"],
                "weighted": None if suppressed else e["weighted"],
                "share_of_target": (
                    None if suppressed
                    else (e["weighted"] / total_w if total_w else None)),
                "small_n": small_n,
                "suppressed": suppressed,
                "flags": (["表示抑制（標本不足）"] if suppressed
                          else (["小標本警告"] if small_n else [])),
            })
        return result

    ports = {}
    for key, col in [("exit_port", "FS1"), ("entry_port", "A2_2")]:
        if col in tdf.columns:
            choices = ctx.choices(col) if ctx is not None else {}
            store: dict[str, dict] = {}
            values = tdf[col].cast(pl.Utf8, strict=False).to_list()
            for i, raw in enumerate(values):
                code = _clean_code(raw)
                if code:
                    # 出入国港ラベルは変数リストの選択肢で日本語化する
                    add(store, code, choices.get(code, code), i)
            ports[key] = ranking(store)
    return {
        "target_n": tdf.height,
        "target_weighted": total_w,
        "co_visited_places": ranking(co_visit),
        "co_visited_prefectures": ranking(co_pref),
        "previous_places": ranking(prev_places),
        "next_places": ranking(next_places),
        "internal_places": ranking(internal),
        "ports": ports,
        "note": "併訪・前後は訪問地コード列の出現順による。同一回答者の重複出現は前後訪問地も含め"
                "1回に数え、対象地域内の連続移動は前後訪問地に含めない。地域内訳・併訪先では"
                "除外コードを数えず、欠損コード（-98/-99）はどこにも数えない。",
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

    # 単一都道府県そのものの定義のみ都道府県別指標（B1第2相支出・都道府県訪問率）を算出する
    pref_no = (target["prefecture_nos"][0]
               if is_single_prefecture_definition(target) else None)
    raw_items, survey, places = [], None, []
    meta = []
    imputation_notes = []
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
        if schema.get("imputation_note"):
            # 補完済みデータの注記を結果へ転記する（付記2-4）
            imputation_notes.append(
                f"{dataset_id}: {schema['imputation_note']}。"
                "補完済み値と実回答の区別可否は未確認であるため、"
                "欠損率が低くても全員が実回答したとは限らない")
        places = schema.get("places") or places
        p_label = str(entry["identity"].get("period_label") or dataset_id)
        raw_items.append((dataset_id, p_label, entry, ds_survey, ctx))

    period_ctxs = [it[4] for it in raw_items]
    period_labels = [it[1] for it in raw_items]
    per_filters, per_forced_empty, _, filter_notes = resolve_period_filters(
        period_ctxs, filters, period_labels=period_labels, ref_ctx=period_ctxs[0])

    period_items = []
    from ..aggregate.service import _apply_filters, AggregateError
    for idx, (dataset_id, p_label, entry, ds_survey, ctx) in enumerate(raw_items):
        ds_filters = per_filters[idx]
        ds_forced_empty = per_forced_empty[idx]
        lf = registry.scan_dataset(dataset_id)
        all_columns = lf.collect_schema().names()
        needed = set(_needed_columns(
            ctx, all_columns, pref_no, "none",
            {ctx.resolve_alias(k) or k: v for k, v in ds_filters.items()}))
        needed |= set(region_columns(ds_survey, target))
        if other_region:
            needed |= set(region_columns(ds_survey, other_region))
        needed |= {"FS1", "A2_2"}
        df = lf.select([c for c in sorted(needed) if c in all_columns]).collect()
        # フィルタ適用（集計サービスと同じ別名解決・ラベル対応付け）
        try:
            df, applied = _apply_filters(
                df, ctx, ds_filters, forced_empty_axes=ds_forced_empty)
        except AggregateError as e:
            raise RegionError(str(e)) from e
        period_items.append((dataset_id, p_label, ctx, df))
        meta.append({"dataset_id": dataset_id, "survey": ds_survey,
                     "identity": entry["identity"], "rows_filtered": df.height,
                     "applied_filters": applied})

    frames, ctx, harmonize_info = harmonize_nationality_frames(period_items)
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
        explicit_prefs = set(target.get("prefecture_nos") or [])
        if set(prefs).issubset(explicit_prefs) \
                and not (target.get("must_match_airport_codes") or []) \
                and not (target.get("exclude_if_place_codes") or []):
            raise RegionError(
                "対象地域が都道府県全体を含むため、「同じ都道府県内の他地域」は比較対象が0人になる。"
                "市区町村・スポット定義で選択するか、別の比較対象を選んでください")
        comparison_mask = visited_prefecture_mask(df, survey, prefs) & ~target_mask
        comparison_label = "同じ都道府県内の他地域"
    overlap_n = int((target_mask & comparison_mask).sum())

    target_ind = compute_indicators(ctx, df.filter(target_mask), settings, pref_no)
    comparison_ind = compute_indicators(
        ctx, df.filter(comparison_mask), settings, pref_no)
    apply_nationality_harmonization(target_ind, harmonize_info)
    apply_nationality_harmonization(comparison_ind, harmonize_info)
    rows, ranking = contrast_rows(target_ind, comparison_ind, settings)

    notes = [METHOD_NOTES.get(survey, "")] + imputation_notes
    if harmonize_info:
        notes.extend(harmonize_info.get("notes") or [])
    notes.extend(filter_notes)
    if survey == "B1" and pref_no is None:
        notes.append("B1の支出指標は都道府県単位（第2相）のため、単一都道府県そのものでない"
                     "対象地域（市区町村・スポット定義や複数県定義等）では算出不能として表示する")
    if survey == "B1" and pref_no is not None:
        notes.append("B1の支出は対象都道府県での支出であり、比較群（当該県の非訪問者等）は"
                     "当該県支出を持たないため対比は算出不能になる場合がある")
    notes = list(dict.fromkeys(n for n in notes if n))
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
        "itinerary": itinerary(df, survey, target, target_mask, places, settings,
                               ctx=ctx),
        "notes": [n for n in notes if n],
    }
