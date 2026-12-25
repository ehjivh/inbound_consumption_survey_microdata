"""基本指標セット（仕様書第4.1節）の算出。

A1/B1それぞれで算出可能な範囲を実装し、算出不能なものは理由つきで明示する。
ウェイトは Phase 1 のスキーマ解決（schema.json の weight_resolution）に従う。
B1都道府県別支出は第2相ウェイト×費目別比推定係数（手引きの例式）。
交通費の比推定係数（変数名は域内交通、ラベルは都道府県間交通費と不整合）は、
B1実データ検証（V-02）で都道府県内交通費への適用が公表値と一致したため域内へ適用する。
都道府県間交通費は公表でも都道府県別に配分されず、係数なしの参考値として別掲する。
"""
from __future__ import annotations

from collections.abc import Collection

import polars as pl

from ..ingest.missing import MissingSpec
from ..ingest.variable_list import Variable
from ..ingest.weights import resolve_weight
from .core import (AggregateSettings, Cell, composition, not_calculable,
                   purchase_cells, ratio_of_means, weighted_mean, weighted_share,
                   weighted_total)

NATIONALITY_COL = "国籍･地域_c"  # 中黒は U+FF65（変数リスト実物どおり）

# フィルタ・グループ化の別名 → 調査別変数名
ALIASES: dict[str, dict[str, str]] = {
    "nationality": {"A1": NATIONALITY_COL, "B1": NATIONALITY_COL},
    "residence": {"A1": "居住国･地域_c"},
    "sex_age": {"A1": "性年代", "B1": "性年代"},
    "purpose": {"A1": "C4", "B1": "E7"},
    "companion": {"A1": "C1", "B1": "E5"},
    "arrangement": {"A1": "E1", "B1": "B1"},
    "visit_count": {"A1": "C2", "B1": "E6"},
    "household_income": {"A1": "J6_1"},
    "net_financial_assets": {"A1": "J6_2"},
    "exit_port": {"A1": "FS1", "B1": "FS1"},
    "entry_port": {"A1": "A2_2"},
    "stay_days_cat": {"A1": "滞在日数_c", "B1": "滞在日数_c"},
}

# 年次で変数名が変わる軸の候補列（優先順）。
# 2024年A1では J5_1/J5_2 が別設問（次回したいこと）で WEIGHT_J3_5 が存在する。
# 2025年以降は WEIGHT_J3_5 が無く、世帯年収・純金融資産が J5_1/J5_2 に繰り上がる。
ALIAS_CANDIDATES: dict[str, dict[str, tuple[str, ...]]] = {
    "household_income": {"A1": ("J6_1", "J5_1")},
    "net_financial_assets": {"A1": ("J6_2", "J5_2")},
}

# 人ベース分析セグメント軸のカタログ定義: (軸名, 日本語ラベル, 主軸フラグ)
SEGMENT_AXES: list[tuple[str, str, bool]] = [
    ("nationality", "国籍・地域", True),
    ("residence", "居住国・地域", False),
    ("sex_age", "性年代", False),
    ("purpose", "来訪目的", False),
    ("companion", "同行者", False),
    ("visit_count", "訪日回数", False),
    ("arrangement", "手配方法", False),
    ("household_income", "世帯年収", False),
    ("net_financial_assets", "純金融資産", False),
    ("entry_port", "入国港", False),
    ("exit_port", "出国港", False),
]

# A1買物代16区分（F_e1〜F_e16。買物代はパッケージ配分対象外のため _P なし）
A1_SHOPPING_ITEMS: list[tuple[str, str, str]] = [
    ("e1", "菓子類", "F_e1"),
    ("e2", "酒類", "F_e2"),
    ("e3", "生鮮農産物", "F_e3"),
    ("e4", "その他食料品・飲料・たばこ", "F_e4"),
    ("e5", "化粧品・香水", "F_e5"),
    ("e6", "医薬品", "F_e6"),
    ("e7", "健康グッズ・トイレタリー", "F_e7"),
    ("e8", "衣類", "F_e8"),
    ("e9", "靴・かばん・革製品", "F_e9"),
    ("e10", "電気製品", "F_e10"),
    ("e11", "時計・フィルムカメラ", "F_e11"),
    ("e12", "宝石・貴金属", "F_e12"),
    ("e13", "民芸品・伝統工芸品", "F_e13"),
    ("e14", "本・雑誌・ガイドブックなど", "F_e14"),
    ("e15", "音楽・映像・ゲームなどソフトウェア", "F_e15"),
    ("e16", "その他買物代", "F_e16"),
]

# A1娯楽等サービス費12区分（F_d1〜F_d12。パッケージ配分加算後 _P があれば主とする）
A1_ENTERTAINMENT_ITEMS: list[tuple[str, str, str, str]] = [
    ("d1", "現地ツアー・観光ガイド", "F_d1_P", "F_d1"),
    ("d2", "ゴルフ場・スポーツ施設利用料", "F_d2_P", "F_d2"),
    ("d3", "テーマパーク", "F_d3_P", "F_d3"),
    ("d4", "舞台・音楽鑑賞", "F_d4_P", "F_d4"),
    ("d5", "スポーツ観戦", "F_d5_P", "F_d5"),
    ("d6", "美術館・博物館・動植物園・水族館", "F_d6_P", "F_d6"),
    ("d7", "スキー場リフト", "F_d7_P", "F_d7"),
    ("d8", "温泉・温浴施設・エステ・リラクゼーション", "F_d8_P", "F_d8"),
    ("d9", "マッサージ・医療費", "F_d9_P", "F_d9"),
    ("d10", "展示会・コンベンション参加費", "F_d10_P", "F_d10"),
    ("d11", "レンタル料", "F_d11_P", "F_d11"),
    ("d12", "その他娯楽等サービス費", "F_d12_P", "F_d12"),
]

PREFECTURE_NAMES = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県",
    "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県",
    "石川県", "福井県", "山梨県", "長野県", "岐阜県", "静岡県", "愛知県", "三重県",
    "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県", "鳥取県", "島根県",
    "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県",
    "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
]

# A1費目（パッケージ配分加算後を主、旅行中支出を併記）
A1_CATEGORIES = [
    ("accommodation", "宿泊費", "F_a_P", "F_a"),
    ("food", "飲食費", "F_b_P", "F_b"),
    ("transport", "交通費", "F_c_P", "F_c"),
    ("entertainment", "娯楽等サービス費", "F_d_P", "F_d"),
    # 買物代・その他はパッケージ配分の対象外で F_e_P / F_f_P が存在しない（実物確認）
    ("shopping", "買物代", "F_e", "F_e"),
    ("other", "その他", "F_f", "F_f"),
]
# B1費目（都道府県別、_pref_{no} 展開列）
B1_CATEGORIES = [
    ("accommodation", "宿泊費", "C4a_pref_{no}", "WEIGHT_PH2_RATIO_a"),
    ("food", "飲食費", "C4b_pref_{no}", "WEIGHT_PH2_RATIO_b"),
    ("transport_inter", "都道府県間交通費", "C4域間交通_pref_{no}", None),
    ("transport_intra", "都道府県内交通費", "C4域内交通_pref_{no}", "WEIGHT_PH2_RATIO_域内交通"),
    ("entertainment", "娯楽等サービス費", "C4i_pref_{no}", "WEIGHT_PH2_RATIO_i"),
    ("shopping", "買物代", "C4j_pref_{no}", "WEIGHT_PH2_RATIO_j"),
    ("other", "その他", "C4k_pref_{no}", "WEIGHT_PH2_RATIO_k"),
]
TRANSPORT_RATIO_FLAG = "参考: 都道府県間交通費は公表でも都道府県別に配分されず全国別掲のみ（係数なし）"


class DatasetContext:
    """schema.json（Phase 1）から変数定義・欠損定義・ウェイト解決を読む。"""

    def __init__(self, survey: str, schema: dict):
        self.survey = survey
        self.schema = schema
        self.imputation_note = schema.get("imputation_note")
        self.variables = {v["name"]: v for v in schema.get("variables", [])}
        self.weight_resolution = schema.get("weight_resolution", {})
        self._spec_by_column: dict[str, MissingSpec] = {}
        for v in schema.get("variables", []):
            m = v.get("missing") or {}
            spec = MissingSpec(unknown=m.get("unknown"),
                               not_applicable=m.get("not_applicable"))
            for c in v.get("expanded_names") or [v["name"]]:
                self._spec_by_column[c] = spec
        self._available_weights = {
            c for c in self._spec_by_column if c.startswith("WEIGHT")
        }

    def spec(self, column: str) -> MissingSpec:
        return self._spec_by_column.get(column, MissingSpec(unknown=-98))

    def choices(self, column: str) -> dict[str, str]:
        v = self.variables.get(column)
        return dict(v.get("choices") or {}) if v else {}

    def label(self, column: str) -> str:
        v = self.variables.get(column)
        return v.get("label", column) if v else column

    def weight_columns(self, column: str, prefecture_no: int | None = None) -> tuple[list[str], list[str]]:
        """変数に対するウェイト列と要確認フラグ。展開列は元の変数名で引く。"""
        base = column
        if prefecture_no is not None:
            base = column.replace(f"_pref_{prefecture_no}", "_pref_X")
        res = self.weight_resolution.get(base) or self.weight_resolution.get(column)
        if not res:
            return [], [f"要確認: {column} のウェイト解決がない"]
        cols = [c.replace("{prefecture_no}", str(prefecture_no)) if prefecture_no else c
                for c in res.get("weight_columns", [])]
        if res.get("ratio_column"):
            cols.append(res["ratio_column"])
        flags = []
        if res.get("needs_confirmation"):
            flags.append(f"要確認: {res.get('note', 'ウェイト未確定')}")
        # 旧schema.jsonに非実在のウェイト列が残っている場合の防御（A1のみ）
        if self.survey == "A1" and self._available_weights and any(
            c not in self._available_weights for c in cols
        ):
            re_res = resolve_weight(
                "A1",
                Variable(no=None, name=base, label=self.label(base), var_type=None),
                available_weights=self._available_weights,
            )
            cols = list(re_res.weight_columns)
            if re_res.ratio_column:
                cols.append(re_res.ratio_column)
            flags = [f"要確認: {re_res.note}"] if re_res.needs_confirmation else []
        return cols, flags

    def resolve_alias(
        self,
        name: str,
        available_columns: Collection[str] | None = None,
    ) -> str | None:
        if name in self.variables and (available_columns is None or name in available_columns):
            return name
        candidates = ALIAS_CANDIDATES.get(name, {}).get(self.survey)
        if candidates:
            has_weight_j3_5 = (
                "WEIGHT_J3_5" in self.variables
                or (available_columns is not None and "WEIGHT_J3_5" in available_columns)
            )
            for cand in candidates:
                # 2024年形式（WEIGHT_J3_5あり）では J5_1/J5_2 は別設問のため誤採用しない
                if cand in ("J5_1", "J5_2") and has_weight_j3_5:
                    continue
                if cand in self.variables and (
                    available_columns is None or cand in available_columns
                ):
                    return cand
            return None
        return ALIASES.get(name, {}).get(self.survey)


def _cell_dict(cell: Cell) -> dict:
    return cell.to_dict()


def _composition_indicator(ctx: DatasetContext, df: pl.DataFrame, alias: str,
                           settings: AggregateSettings) -> dict:
    col = ctx.resolve_alias(alias)
    if col is None or col not in df.columns:
        return {"calculable": False,
                "reason": f"{ctx.survey}に{alias}に対応する変数がない"}
    weights, flags = ctx.weight_columns(col)
    return {"calculable": True, "variable": col, "label": ctx.label(col),
            "items": composition(df, col, ctx.spec(col), weights, settings,
                                 choices=ctx.choices(col), extra_flags=flags)}


def compute_indicators(ctx: DatasetContext, df: pl.DataFrame,
                       settings: AggregateSettings,
                       prefecture_no: int | None = None,
                       group_df: pl.DataFrame | None = None) -> dict:
    """1グループ分の基本指標セット。df はフィルタ適用済みの列選択済みフレーム。

    group_df は group_by=prefecture 用である。指定時は通常指標
    （B1では第1相指標）を group_df（当該都道府県訪問者）で集計し、
    訪問率・都道府県訪問者数と B1第2相支出指標のみ df 全体を使う。
    未指定時は全指標を df で集計する（地域比較の対象群・比較群など）。
    """
    if ctx.survey == "A1":
        return _indicators_a1(ctx, df, settings, prefecture_no, group_df)
    if ctx.survey == "B1":
        return _indicators_b1(ctx, df, settings, prefecture_no, group_df)
    return {"calculable": False, "reason": "B2は第2段階（D-06）"}


def _common(ctx, df, settings, base_weight: str) -> dict:
    out: dict = {}
    # 訪問者数（推計母数）: 派生変数の既定ウェイトで数える
    out["visitors"] = _cell_dict(weighted_total(
        df, NATIONALITY_COL, ctx.spec(NATIONALITY_COL), [base_weight], settings,
        unit="人", denominator="国籍・地域の有効回答者のウェイト合計",
        note="ウェイトバック推計母数"))
    for key, col, unit in [("avg_nights", "泊数", "泊"),
                           ("avg_stay_days", "滞在日数", "日")]:
        if col in df.columns:
            weights, flags = ctx.weight_columns(col)
            out[key] = _cell_dict(weighted_mean(
                df, col, ctx.spec(col), weights, settings, unit=unit,
                denominator="有効回答", extra_flags=flags))
        else:
            out[key] = _cell_dict(not_calculable(f"{col}列がない", unit))
    # リピーター率（来訪回数2回目以上）
    vc_col = ctx.resolve_alias("visit_count")
    if vc_col and vc_col in df.columns:
        weights, flags = ctx.weight_columns(vc_col)
        values = df[vc_col].cast(pl.Float64, strict=False)
        out["repeater_rate"] = _cell_dict(weighted_share(
            df, vc_col, ctx.spec(vc_col), weights, settings,
            condition=(values >= 2).fill_null(False),
            denominator="来訪回数の有効回答者", extra_flags=flags))
    else:
        out["repeater_rate"] = _cell_dict(not_calculable("来訪回数変数がない", "割合"))
    for alias in ["nationality", "purpose", "companion", "arrangement", "visit_count"]:
        out[f"composition_{alias}"] = _composition_indicator(ctx, df, alias, settings)
    return out


def _indicators_a1(ctx, df, settings, prefecture_no, group_df=None) -> dict:
    # group_df 指定時（group_by=prefecture）は通常指標を当該県訪問者で集計し、
    # 訪問率・都道府県訪問者数のみ df 全体を分母にする
    gdf = group_df if group_df is not None else df
    out = _common(ctx, gdf, settings, "WEIGHT")
    # 訪問率（都道府県指定時のみ。対象地域定義はPhase 3）
    if prefecture_no:
        flag_col = f"D1_pref_{prefecture_no}"
        if flag_col in df.columns:
            values = df[flag_col].cast(pl.Float64, strict=False)
            out["visit_rate"] = _cell_dict(weighted_share(
                df, flag_col, ctx.spec(flag_col), ["WEIGHT"], settings,
                condition=(values == 1).fill_null(False),
                denominator="訪問地フラグの有効回答者",
                note=f"{PREFECTURE_NAMES[prefecture_no - 1]}訪問率"))
            out["prefecture_visitors"] = _cell_dict(weighted_total(
                df, flag_col, ctx.spec(flag_col), ["WEIGHT"], settings, unit="人",
                condition=(values == 1).fill_null(False),
                denominator="訪問地フラグの有効回答者"))
        else:
            out["visit_rate"] = _cell_dict(not_calculable("訪問地フラグ列がない", "割合"))
    else:
        out["visit_rate"] = _cell_dict(not_calculable(
            "対象地域が未指定（地域定義はPhase 3）。prefecture_no指定で都道府県訪問率を算出", "割合"))
    # 支出総額（パッケージ配分加算後を主、旅行中支出を併記。金額-99は未支出0円として分母に含める）
    for key, col, note in [
            ("spending_total_per_person", "F_g_P", "パッケージ配分加算後総額"),
            ("spending_travel_per_person", "F_g", "旅行中支出総額（パッケージ配分前）")]:
        if col in gdf.columns:
            weights, flags = ctx.weight_columns(col)
            out[key] = _cell_dict(weighted_mean(
                gdf, col, ctx.spec(col), weights, settings, unit="円/人",
                denominator="全回答者（-99未支出と0円を含む、不明・空欄を除く）",
                extra_flags=flags, note=note, na_as_zero=True))
        else:
            out[key] = _cell_dict(not_calculable(f"{col}列がない", "円/人"))
    if "F_g_P" in gdf.columns and "泊数" in gdf.columns:
        out["spending_per_night"] = _cell_dict(ratio_of_means(
            gdf, "F_g_P", ctx.spec("F_g_P"), "泊数", ctx.spec("泊数"),
            ["WEIGHT"], settings, unit="円/人泊",
            denominator="1人当たり旅行支出（-99未支出を0円として含む全回答者平均）÷平均泊数（有効回答平均）",
            note="平均同士の比（公表値の定義）"))
    if "F_g_P" in gdf.columns and "滞在日数" in gdf.columns:
        out["spending_per_day"] = _cell_dict(ratio_of_means(
            gdf, "F_g_P", ctx.spec("F_g_P"), "滞在日数", ctx.spec("滞在日数"),
            ["WEIGHT"], settings, unit="円/人日",
            denominator="1人当たり旅行支出（-99未支出を0円として含む全回答者平均）÷平均滞在日数（有効回答平均）",
            note="平均同士の比（公表値の定義）"))
    # 費目別（購入率・購入者単価・全員平均）
    categories = {}
    for key, label, col_p, col_raw in A1_CATEGORIES:
        entry: dict = {"label": label}
        if col_p in gdf.columns:
            weights, flags = ctx.weight_columns(col_p)
            entry["package_allocated"] = {
                k: _cell_dict(c) for k, c in purchase_cells(
                    gdf, col_p, ctx.spec(col_p), weights, settings, flags).items()}
        if col_raw in gdf.columns and col_raw != col_p:
            weights, flags = ctx.weight_columns(col_raw)
            entry["travel_spending"] = {
                k: _cell_dict(c) for k, c in purchase_cells(
                    gdf, col_raw, ctx.spec(col_raw), weights, settings, flags).items()}
        categories[key] = entry
    out["spending_by_category"] = categories
    # 満足度・再訪意向（設問H、WEIGHT_H）
    for key, col in [("satisfaction", "H1"), ("revisit_intention", "H2")]:
        if col in gdf.columns:
            weights, flags = ctx.weight_columns(col)
            values = gdf[col].cast(pl.Float64, strict=False)
            out[key] = {
                "calculable": True, "variable": col, "label": ctx.label(col),
                "distribution": composition(gdf, col, ctx.spec(col), weights,
                                            settings, choices=ctx.choices(col),
                                            extra_flags=flags),
                "top2_rate": _cell_dict(weighted_share(
                    gdf, col, ctx.spec(col), weights, settings,
                    condition=(values <= 2).fill_null(False),
                    denominator="有効回答者", extra_flags=flags,
                    note="上位2区分の割合")),
                "mean_score": _cell_dict(weighted_mean(
                    gdf, col, ctx.spec(col), weights, settings, unit="点",
                    denominator="有効回答者", extra_flags=flags,
                    note="7段階の平均。小さいほど満足／来たい")),
            }
        else:
            out[key] = {"calculable": False, "reason": f"{col}列がない"}
    return out


def _indicators_b1(ctx, df, settings, prefecture_no, group_df=None) -> dict:
    # group_df 指定時（group_by=prefecture）は第1相指標（訪問者数・平均泊数・
    # リピーター率・属性構成・F1/F2構成）を当該県訪問者で集計し、訪問率・
    # 都道府県訪問者数と第2相支出指標のみ df 全体を使う
    gdf = group_df if group_df is not None else df
    out = _common(ctx, gdf, settings, "WEIGHT_PH1_CALIB")
    out["satisfaction"] = {"calculable": False,
                           "reason": "B1に満足度尺度がない（F1・F2の満足商品・飲食で代替）"}
    out["revisit_intention"] = {"calculable": False,
                                "reason": "B1に再訪意向の設問がない"}
    # F1・F2構成（専用ウェイト）
    for key, col in [("composition_f1", "F1_c"), ("composition_f2", "F2_c")]:
        if col in gdf.columns:
            weights, flags = ctx.weight_columns(col)
            out[key] = {"calculable": True, "variable": col, "label": ctx.label(col),
                        "items": composition(gdf, col, ctx.spec(col), weights,
                                             settings, choices=ctx.choices(col),
                                             extra_flags=flags)}
        else:
            out[key] = {"calculable": False, "reason": f"{col}列がない"}
    if not prefecture_no:
        reason = "B1の支出は都道府県別（第2相）のみで全国総額変数がない。prefecture_no指定が必要"
        for key in ["visit_rate", "spending_total_per_person", "spending_per_night",
                    "spending_per_day"]:
            out[key] = _cell_dict(not_calculable(reason))
        out["spending_by_category"] = {"calculable": False, "reason": reason}
        return out
    no = prefecture_no
    flag_col = f"C1_pref_{no}"
    if flag_col in df.columns:
        values = df[flag_col].cast(pl.Float64, strict=False)
        out["visit_rate"] = _cell_dict(weighted_share(
            df, flag_col, ctx.spec(flag_col), ["WEIGHT_PH1_CALIB"], settings,
            condition=(values == 1).fill_null(False),
            denominator="訪問地フラグの有効回答者（第1相ウェイト）",
            note=f"{PREFECTURE_NAMES[no - 1]}訪問率"))
        out["prefecture_visitors"] = _cell_dict(weighted_total(
            df, flag_col, ctx.spec(flag_col), ["WEIGHT_PH1_CALIB"], settings,
            unit="人", condition=(values == 1).fill_null(False),
            denominator="訪問地フラグの有効回答者（第1相ウェイト）"))
    # 都道府県別総額・泊数（第2相ウェイト。総額に比推定係数はない）
    # 非対象行（WEIGHT_PH2_{no} が 0 または欠損）が n_valid・欠損率・小標本判定へ
    # 混入しないよう、第2相対象行に絞ってから集計する
    total_col = f"C4総額_pref_{no}"
    ph2 = f"WEIGHT_PH2_{no}"
    ph2_df = df.filter(
        (df[ph2].cast(pl.Float64, strict=False) > 0).fill_null(False)
    ) if ph2 in df.columns else df
    if total_col in ph2_df.columns:
        out["spending_total_per_person"] = _cell_dict(weighted_mean(
            ph2_df, total_col, ctx.spec(total_col), [ph2], settings, unit="円/人",
            denominator="当該都道府県の第2相回答者（-99未支出と0円を含む、不明・空欄を除く）",
            note=f"{PREFECTURE_NAMES[no - 1]}での1人1回当たり旅行消費単価（第2相ウェイト）",
            na_as_zero=True))
    nights_col = f"C3_pref_{no}"
    if nights_col in ph2_df.columns:
        out["avg_nights_prefecture"] = _cell_dict(weighted_mean(
            ph2_df, nights_col, ctx.spec(nights_col), [ph2], settings, unit="泊",
            denominator="当該都道府県の第2相回答者（泊数の有効回答）",
            note=f"{PREFECTURE_NAMES[no - 1]}での平均泊数"))
    if total_col in ph2_df.columns and nights_col in ph2_df.columns:
        out["spending_per_night"] = _cell_dict(ratio_of_means(
            ph2_df, total_col, ctx.spec(total_col), nights_col, ctx.spec(nights_col),
            [ph2], settings, unit="円/人泊",
            denominator="当該都道府県での1人当たり旅行支出（-99未支出を0円として含む第2相回答者平均）÷当該都道府県での平均泊数（有効回答平均）",
            note="平均同士の比（公表値の定義）"))
    if total_col in ph2_df.columns and "滞在日数" in ph2_df.columns:
        out["spending_per_day"] = _cell_dict(ratio_of_means(
            ph2_df, total_col, ctx.spec(total_col), "滞在日数", ctx.spec("滞在日数"),
            [ph2], settings, unit="円/人日",
            denominator="当該都道府県での1人当たり旅行支出（-99未支出を0円として含む第2相回答者平均）÷平均滞在日数（日本全体の有効回答平均）",
            note="平均同士の比。分母は日本全体の滞在日数である点に注意"))
    categories = {}
    for key, label, template, ratio in B1_CATEGORIES:
        col = template.format(no=no)
        entry: dict = {"label": label, "variable": col}
        if col in ph2_df.columns:
            weights = [ph2] + ([ratio] if ratio else [])
            flags = [] if ratio else [TRANSPORT_RATIO_FLAG]
            entry.update({k: _cell_dict(c) for k, c in purchase_cells(
                ph2_df, col, ctx.spec(col), weights, settings, flags,
                denominator_weight_columns=[ph2]).items()})
            entry["denominator_note"] = (
                "分母は当該都道府県の第2相ウェイト合計（手引きの例式）"
                + ("。分子に比推定係数を乗じる" if ratio else ""))
        else:
            entry["calculable"] = False
            entry["reason"] = f"{col}列がない"
        categories[key] = entry
    out["spending_by_category"] = categories
    # 公表の都道府県別1人1回当たり旅行消費単価（集計表・表3-3）は、比推定係数を
    # 乗じた費目（宿泊・飲食・都道府県内交通・娯楽・買物・その他）の合計であり、
    # 都道府県間交通費と団体・パック参加費を含まない（B1実データ検証V-02で
    # 両期・全47都道府県が0.5円以内で一致）。C4総額_pref_{no} の単純平均は
    # 比推定前のため公表値と数千円ずれる。費目がそろう場合は合計へ置き換える。
    ratio_keys = ["accommodation", "food", "transport_intra",
                  "entertainment", "shopping", "other"]
    means = [categories[k].get("mean_all", {}).get("value") for k in ratio_keys]
    if all(v is not None for v in means) and "spending_total_per_person" in out:
        total_value = sum(means)
        cell = out["spending_total_per_person"]
        cell["value"] = total_value
        cell["denominator"] = ("当該都道府県の第2相回答者（費目別比推定後の合計。"
                               "都道府県間交通費・団体パック参加費を含まない公表定義）")
        cell["note"] = (f"{PREFECTURE_NAMES[no - 1]}での1人1回当たり旅行消費単価"
                        "（公表・表3-3の定義）")
        nights = out.get("avg_nights_prefecture", {}).get("value")
        if nights and "spending_per_night" in out:
            out["spending_per_night"]["value"] = total_value / nights
        if "滞在日数" in ph2_df.columns and "spending_per_day" in out:
            stay = weighted_mean(ph2_df, "滞在日数", ctx.spec("滞在日数"),
                                 [ph2], settings).value
            if stay:
                out["spending_per_day"]["value"] = total_value / stay
    return out


def indicator_catalog(survey: str) -> list[dict]:
    """算出可能／不能のカタログ（理由つき）。"""
    common = [
        ("visitors", "訪問者数（推計母数）", True, ""),
        ("avg_nights", "平均泊数", True, ""),
        ("avg_stay_days", "平均滞在日数", True, ""),
        ("repeater_rate", "リピーター率", True, ""),
        ("composition_*", "国籍・目的・同行者・手配方法・来訪回数の構成", True, ""),
    ]
    if survey == "A1":
        rows = common + [
            ("visit_rate", "都道府県訪問率", True, "prefecture_no指定時"),
            ("spending_total_per_person", "1人当たり旅行支出（パッケージ配分加算後）", True, ""),
            ("spending_travel_per_person", "1人当たり旅行中支出（配分前）", True, ""),
            ("spending_per_night/day", "1泊・1日当たり支出", True, "平均同士の比（公表値の定義）"),
            ("spending_by_category", "費目別支出・購入率・購入者単価", True, ""),
            ("satisfaction/revisit_intention", "満足度・再訪意向", True, "設問Hウェイト"),
        ]
    elif survey == "B1":
        rows = common + [
            ("visit_rate", "都道府県訪問率", True, "prefecture_no指定時、第1相ウェイト"),
            ("spending_total_per_person", "都道府県別1人1回当たり消費単価", True,
             "prefecture_no指定時、第2相ウェイト"),
            ("spending_by_category", "都道府県別費目支出・購入率・購入者単価", True,
             "第2相ウェイト×比推定係数。交通費は係数未確定"),
            ("satisfaction", "満足度", False, "B1に満足度尺度がない"),
            ("revisit_intention", "再訪意向", False, "B1に設問がない"),
            ("composition_f1/f2", "一番満足した購入商品・飲食の構成", True, "専用ウェイト"),
        ]
    else:
        rows = [("all", "全指標", False, "B2は第2段階（D-06）")]
    return [{"key": k, "label": label, "calculable": c, "note": n}
            for k, label, c, n in rows]
