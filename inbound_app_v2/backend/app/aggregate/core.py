"""ウェイトバック集計エンジンの中核（仕様書第2.3節・第7節・付記2）。

全ての集計セルは Cell として返し、値・分母の定義・欠損内訳
（全体n・有効n・不明n・非該当n・空欄n、欠損率の非加重・加重）・
小標本フラグ・感度範囲を必ず併記する。単純集計は weighted=False の
場合のみで、その場合は「非加重（参考）」フラグが付く。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

import polars as pl

from ..ingest.missing import DEFAULT_MISSING_RATE_THRESHOLD, MissingSpec

DEFAULT_SMALL_N_THRESHOLD = 30


@dataclass(frozen=True)
class AggregateSettings:
    """集計設定（D-08・付記2-3）。設定画面はPhase 5、ここでは型とAPIの受け皿。"""
    weighted: bool = True
    small_n_threshold: int = DEFAULT_SMALL_N_THRESHOLD
    small_n_mode: Literal["warn", "suppress"] = "warn"
    missing_rate_threshold: float = DEFAULT_MISSING_RATE_THRESHOLD

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Cell:
    """1集計セル。value が None の場合は算出不能または表示抑制。"""
    value: float | None
    unit: str = ""
    denominator: str = ""           # 分母の定義（付記2-2）
    weight_columns: list[str] = field(default_factory=list)
    n_total: int = 0
    n_valid: int = 0
    n_unknown: int = 0
    n_not_applicable: int = 0
    n_blank: int = 0
    missing_rate: float | None = None
    missing_rate_weighted: float | None = None
    weighted_denominator: float | None = None  # 分母のウェイト合計（推計母数）
    sensitivity: dict | None = None  # {zero_imputed, mean_imputed}（付記2-5）
    flags: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _numeric(df: pl.DataFrame, col: str) -> pl.Series:
    if col not in df.columns or df[col].dtype == pl.Null:
        return pl.Series(col, [None] * df.height, dtype=pl.Float64)
    return df[col].cast(pl.Float64, strict=False)


def _weight_series(df: pl.DataFrame, weight_columns: list[str],
                   settings: AggregateSettings) -> pl.Series:
    """ウェイト列の積。非加重時は全て1。欠損ウェイトは0として扱い注記対象。"""
    if not settings.weighted or not weight_columns:
        return pl.Series("w", [1.0] * df.height)
    w = pl.Series("w", [1.0] * df.height)
    for c in weight_columns:
        w = w * _numeric(df, c).fill_null(0.0)
    return w


def _classify(values: pl.Series, spec: MissingSpec) -> dict[str, pl.Series]:
    blank = values.is_null()
    unknown = (values == spec.unknown).fill_null(False) if spec.unknown is not None \
        else pl.Series([False] * len(values), dtype=pl.Boolean)
    na = (values == spec.not_applicable).fill_null(False) if spec.not_applicable is not None \
        else pl.Series([False] * len(values), dtype=pl.Boolean)
    unknown = unknown & ~blank
    na = na & ~blank
    valid = ~blank & ~unknown & ~na
    return {"blank": blank, "unknown": unknown, "na": na, "valid": valid}


def _base_cell(df: pl.DataFrame, value_col: str, spec: MissingSpec,
               weight_columns: list[str], settings: AggregateSettings,
               unit: str, denominator: str) -> tuple[Cell, dict[str, pl.Series], pl.Series, pl.Series]:
    values = _numeric(df, value_col)
    cls = _classify(values, spec)
    w = _weight_series(df, weight_columns, settings)
    n_total = df.height
    n_na = int(cls["na"].sum())
    n_unknown = int(cls["unknown"].sum())
    n_blank = int(cls["blank"].sum())
    base = n_total - n_na
    rate = (n_unknown + n_blank) / base if base > 0 else None
    w_base = float(w.filter(~cls["na"]).sum()) if n_total else 0.0
    w_missing = float(w.filter(cls["unknown"] | cls["blank"]).sum()) if n_total else 0.0
    w_rate = w_missing / w_base if w_base > 0 else None
    cell = Cell(
        value=None, unit=unit, denominator=denominator,
        weight_columns=list(weight_columns) if settings.weighted else [],
        n_total=n_total, n_valid=int(cls["valid"].sum()),
        n_unknown=n_unknown, n_not_applicable=n_na, n_blank=n_blank,
        missing_rate=rate, missing_rate_weighted=w_rate,
    )
    if not settings.weighted:
        cell.flags.append("非加重（参考）")
    if rate is not None and rate > settings.missing_rate_threshold:
        cell.flags.append("欠損率警告")
    return cell, cls, values, w


def _finalize(cell: Cell, settings: AggregateSettings) -> Cell:
    """小標本の警告・表示抑制（D-08）。"""
    if cell.n_valid < settings.small_n_threshold:
        if settings.small_n_mode == "suppress" and cell.value is not None:
            cell.value = None
            cell.flags.append("表示抑制（標本不足）")
        else:
            cell.flags.append("小標本警告")
    return cell


def weighted_mean(df: pl.DataFrame, value_col: str, spec: MissingSpec,
                  weight_columns: list[str], settings: AggregateSettings,
                  unit: str = "", denominator: str = "有効回答",
                  extra_flags: list[str] | None = None, note: str = "",
                  denominator_weight_columns: list[str] | None = None,
                  na_as_zero: bool = False) -> Cell:
    """加重平均。分母は有効回答のウェイト合計。感度範囲を併記する。

    B1第2相の比推定では分子にのみ比推定係数を乗じ、分母は都道府県別
    ウェイト合計である（手引きの例式）。その場合は weight_columns に
    係数まで含め、denominator_weight_columns に分母側を指定する。
    """
    cell, cls, values, w_num = _base_cell(df, value_col, spec, weight_columns,
                                          settings, unit, denominator)
    cell.flags.extend(extra_flags or [])
    cell.note = note
    w_den = _weight_series(df, denominator_weight_columns, settings) \
        if denominator_weight_columns is not None else w_num
    # 支出金額の-99は未支出（0円相当）であり、分母は全回答者とする。
    # 公表値照合（V-02）で確認済み。欠損内訳の件数自体は保持する。
    valid = cls["valid"] | cls["na"] if na_as_zero else cls["valid"]
    if na_as_zero:
        values = pl.select(pl.when(cls["na"]).then(0.0).otherwise(values)).to_series()
    w_valid = float(w_den.filter(valid).sum())
    cell.weighted_denominator = w_valid
    if w_valid > 0:
        numerator = float((values.filter(valid) * w_num.filter(valid)).sum())
        cell.value = numerator / w_valid
        # 感度範囲: 不明・空欄を0とみなした場合（分母に欠損ウェイトを含む）
        missing_mask = cls["unknown"] | cls["blank"]
        w_missing = float(w_den.filter(missing_mask).sum())
        if w_missing > 0:
            cell.sensitivity = {"zero_imputed": numerator / (w_valid + w_missing),
                                "mean_imputed": cell.value}
    return _finalize(cell, settings)


def weighted_total(df: pl.DataFrame, value_col: str, spec: MissingSpec,
                   weight_columns: list[str], settings: AggregateSettings,
                   unit: str = "人", denominator: str = "有効回答のウェイト合計",
                   condition: pl.Series | None = None,
                   extra_flags: list[str] | None = None, note: str = "") -> Cell:
    """ウェイト合計（訪問者数等の推計母数）。condition 指定時は該当者のみ。"""
    cell, cls, values, w = _base_cell(df, value_col, spec, weight_columns,
                                      settings, unit, denominator)
    cell.flags.extend(extra_flags or [])
    cell.note = note
    mask = cls["valid"] if condition is None else (cls["valid"] & condition)
    cell.weighted_denominator = float(w.filter(cls["valid"]).sum())
    cell.value = float(w.filter(mask).sum())
    if condition is not None:
        cell.n_valid = int(mask.sum())
    return _finalize(cell, settings)


def weighted_share(df: pl.DataFrame, value_col: str, spec: MissingSpec,
                   weight_columns: list[str], settings: AggregateSettings,
                   condition: pl.Series, denominator: str,
                   extra_flags: list[str] | None = None, note: str = "",
                   na_as_zero: bool = False) -> Cell:
    """条件該当割合（購入率・訪問率・リピーター率等）。分母は有効回答。"""
    cell, cls, values, w = _base_cell(df, value_col, spec, weight_columns,
                                      settings, "割合", denominator)
    cell.flags.extend(extra_flags or [])
    cell.note = note
    valid = cls["valid"] | cls["na"] if na_as_zero else cls["valid"]
    w_valid = float(w.filter(valid).sum())
    cell.weighted_denominator = w_valid
    if w_valid > 0:
        cell.value = float(w.filter(valid & condition).sum()) / w_valid
        missing_mask = cls["unknown"] | cls["blank"]
        w_missing = float(w.filter(missing_mask).sum())
        if w_missing > 0:
            cell.sensitivity = {
                "zero_imputed": float(w.filter(valid & condition).sum()) / (w_valid + w_missing),
                "mean_imputed": cell.value,
            }
    return _finalize(cell, settings)


def purchase_cells(df: pl.DataFrame, amount_col: str, spec: MissingSpec,
                   weight_columns: list[str], settings: AggregateSettings,
                   extra_flags: list[str] | None = None,
                   denominator_weight_columns: list[str] | None = None) -> dict[str, Cell]:
    """購入率・購入者単価・全員平均を分けて出す（仕様書第2.2節）。

    購入者は金額>0。0円は未支出として有効回答に含める。
    金額変数の-99（非該当）は未支出（0円相当）として分母に含める。
    これは公表値照合（V-02）で確認した定義であり、欠損内訳の件数は保持する。
    """
    values = _numeric(df, amount_col)
    cls = _classify(values, spec)
    purchaser = cls["valid"] & (values > 0).fill_null(False)
    rate = weighted_share(df, amount_col, spec, weight_columns, settings,
                          condition=(values > 0).fill_null(False),
                          denominator="全回答者（-99未支出と0円を含む、不明・空欄を除く）",
                          extra_flags=extra_flags, na_as_zero=True)
    all_mean = weighted_mean(df, amount_col, spec, weight_columns, settings,
                             unit="円/人",
                             denominator="全回答者（-99未支出と0円を含む、不明・空欄を除く）",
                             extra_flags=extra_flags,
                             denominator_weight_columns=denominator_weight_columns,
                             na_as_zero=True)
    sub = df.filter(purchaser)
    unit_price = weighted_mean(sub, amount_col, spec, weight_columns, settings,
                               unit="円/購入者", denominator="購入者（金額>0）のみ",
                               extra_flags=extra_flags,
                               denominator_weight_columns=denominator_weight_columns)
    # 購入者単価の欠損内訳は全体基準で示す（分母の明示のため）
    unit_price.n_total = all_mean.n_total
    unit_price.n_unknown = all_mean.n_unknown
    unit_price.n_not_applicable = all_mean.n_not_applicable
    unit_price.n_blank = all_mean.n_blank
    unit_price.missing_rate = all_mean.missing_rate
    unit_price.missing_rate_weighted = all_mean.missing_rate_weighted
    return {"purchase_rate": rate, "purchaser_unit_price": unit_price,
            "mean_all": all_mean}


def composition(df: pl.DataFrame, value_col: str, spec: MissingSpec,
                weight_columns: list[str], settings: AggregateSettings,
                choices: dict[str, str] | None = None,
                extra_flags: list[str] | None = None) -> list[dict]:
    """カテゴリ構成比。選択肢ごとに Cell（割合）を返す。"""
    values = _numeric(df, value_col)
    cls = _classify(values, spec)
    w = _weight_series(df, weight_columns, settings)
    valid = cls["valid"]
    w_valid = float(w.filter(valid).sum())
    codes = sorted({float(v) for v in values.filter(valid).to_list() if v is not None}
                   | {float(k) for k in (choices or {})
                      if str(k).replace(".", "", 1).replace("-", "", 1).isdigit()})
    out = []
    for code in codes:
        mask = valid & (values == code).fill_null(False)
        cell, _, _, _ = _base_cell(df, value_col, spec, weight_columns, settings,
                                   "割合", "有効回答")
        cell.flags.extend(extra_flags or [])
        cell.n_valid = int(mask.sum())
        cell.weighted_denominator = w_valid
        cell.value = float(w.filter(mask).sum()) / w_valid if w_valid > 0 else None
        cell = _finalize(cell, settings)
        key = str(int(code)) if float(code).is_integer() else str(code)
        out.append({"code": key, "label": (choices or {}).get(key, key),
                    "cell": cell.to_dict()})
    return out


def ratio_of_sums(df: pl.DataFrame, numerator_col: str, numerator_spec: MissingSpec,
                  denominator_col: str, denominator_spec: MissingSpec,
                  weight_columns: list[str], settings: AggregateSettings,
                  unit: str, denominator: str,
                  extra_flags: list[str] | None = None, note: str = "") -> Cell:
    """1泊当たり支出等の比推定（加重合計同士の比）。両変数の有効回答が分母。"""
    num = _numeric(df, numerator_col)
    den = _numeric(df, denominator_col)
    cls_num = _classify(num, numerator_spec)
    cls_den = _classify(den, denominator_spec)
    valid = cls_num["valid"] & cls_den["valid"] & (den > 0).fill_null(False)
    cell, _, _, w = _base_cell(df, numerator_col, numerator_spec, weight_columns,
                               settings, unit, denominator)
    cell.flags.extend(extra_flags or [])
    cell.note = note
    cell.n_valid = int(valid.sum())
    den_sum = float((den.filter(valid) * w.filter(valid)).sum())
    cell.weighted_denominator = den_sum
    if den_sum > 0:
        cell.value = float((num.filter(valid) * w.filter(valid)).sum()) / den_sum
    return _finalize(cell, settings)


def not_calculable(reason: str, unit: str = "") -> Cell:
    """算出不能な指標を理由つきで明示する。"""
    return Cell(value=None, unit=unit, flags=["算出不能"], note=reason)


def ratio_of_means(df: pl.DataFrame, numerator_col: str, numerator_spec: MissingSpec,
                   denominator_col: str, denominator_spec: MissingSpec,
                   weight_columns: list[str], settings: AggregateSettings,
                   unit: str, denominator: str,
                   extra_flags: list[str] | None = None, note: str = "") -> Cell:
    """1泊当たり支出等の平均同士の比。

    観光庁公表値（参考1）は「1人当たり旅行支出÷平均泊数」であり、
    V-02照合でこの定義と一致した（加重合計同士の比とは異なる）。
    """
    num_cell = weighted_mean(df, numerator_col, numerator_spec, weight_columns,
                             settings, unit=unit, denominator=denominator,
                             extra_flags=extra_flags, na_as_zero=True)
    den_cell = weighted_mean(df, denominator_col, denominator_spec, weight_columns,
                             settings, unit=unit, denominator=denominator,
                             extra_flags=extra_flags)
    cell = num_cell
    cell.note = note or "平均同士の比（公表値の定義）"
    cell.n_valid = min(num_cell.n_valid, den_cell.n_valid)
    if num_cell.value is not None and den_cell.value:
        cell.value = num_cell.value / den_cell.value
    else:
        cell.value = None
    cell.sensitivity = None
    return cell
