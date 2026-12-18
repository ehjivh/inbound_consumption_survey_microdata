"""ウェイトバック集計エンジンの中核（仕様書第2.3節・第7節・付記2）。

全ての集計セルは Cell として返し、値・分母の定義・欠損内訳
（全体n・有効n・不明n・非該当n・空欄n、欠損率の非加重・加重）・
小標本フラグ・感度範囲を必ず併記する。単純集計は weighted=False の
場合のみで、その場合は「非加重（参考）」フラグが付く。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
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
    """1集計セル。value が None の場合は算出不能または表示抑制。

    件数の意味（全指標で統一する）:
    - n_valid: 実際に計算分母に入った件数。金額の-99を未支出として
      分母に含める場合（na_as_zero）は未支出件数も含む。
    - n_unspent: -99を未支出（0円相当）として扱った件数。na_as_zero の
      セルでは n_not_applicable と同数で、その内訳表示用である。
      購入者単価では全体基準の内訳としてコピーされるため分母には入らない。
    - n_matched: 条件該当件数。構成比ではカテゴリ該当件数、購入率・
      訪問率等の割合では分子該当件数、条件付きウェイト合計では該当者数。
      該当概念のない平均等では None。
    小標本の警告・表示抑制は、構成比ではカテゴリ該当 n（n_matched）、
    それ以外では分母 n（n_valid）で判定する。特色ランキングの順位付け
    可否は分母 n（n_valid）で判定する（regions/compare.py）。両者を
    区別できるよう、どちらの件数もセルに保持する。
    """
    value: float | None
    unit: str = ""
    denominator: str = ""           # 分母の定義（付記2-2）
    weight_columns: list[str] = field(default_factory=list)
    n_total: int = 0
    n_valid: int = 0
    n_unknown: int = 0
    n_not_applicable: int = 0
    n_blank: int = 0
    n_unspent: int = 0
    n_matched: int | None = None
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


def _add_missing_flag(cell: Cell, settings: AggregateSettings) -> None:
    """欠損率警告は非加重・加重のどちらかが閾値を超えたら付ける（付記2-3）。"""
    rates = [r for r in (cell.missing_rate, cell.missing_rate_weighted)
             if r is not None]
    if rates and max(rates) > settings.missing_rate_threshold \
            and "欠損率警告" not in cell.flags:
        cell.flags.append("欠損率警告")


def _base_cell(df: pl.DataFrame, value_col: str, spec: MissingSpec,
               weight_columns: list[str], settings: AggregateSettings,
               unit: str, denominator: str, *,
               na_as_zero: bool = False,
               missing_weight_columns: list[str] | None = None,
               ) -> tuple[Cell, dict[str, pl.Series], pl.Series, pl.Series]:
    """欠損内訳と分母件数を確定する。

    na_as_zero=True（金額の-99=未支出）では、未支出を計算分母に含める
    ため n_valid に未支出件数を含め、欠損率の分母にも未支出を含める
    （分母=全体n）。未支出が多い費目で欠損率が過大にならない。
    加重欠損率は missing_weight_columns（指定時は分母側ウェイト。
    B1第2相では比推定係数を含めない）で算出する。
    """
    values = _numeric(df, value_col)
    cls = _classify(values, spec)
    w = _weight_series(df, weight_columns, settings)
    w_missing_series = _weight_series(df, missing_weight_columns, settings) \
        if missing_weight_columns is not None else w
    n_total = df.height
    n_na = int(cls["na"].sum())
    n_unknown = int(cls["unknown"].sum())
    n_blank = int(cls["blank"].sum())
    n_valid = int((cls["valid"] | cls["na"]).sum()) if na_as_zero \
        else int(cls["valid"].sum())
    base = n_total if na_as_zero else n_total - n_na
    rate = (n_unknown + n_blank) / base if base > 0 else None
    w_base_mask = pl.Series([True] * n_total, dtype=pl.Boolean) if na_as_zero \
        else ~cls["na"]
    w_base = float(w_missing_series.filter(w_base_mask).sum()) if n_total else 0.0
    w_missing = float(w_missing_series.filter(
        cls["unknown"] | cls["blank"]).sum()) if n_total else 0.0
    w_rate = w_missing / w_base if w_base > 0 else None
    cell = Cell(
        value=None, unit=unit, denominator=denominator,
        weight_columns=list(weight_columns) if settings.weighted else [],
        n_total=n_total, n_valid=n_valid,
        n_unknown=n_unknown, n_not_applicable=n_na, n_blank=n_blank,
        n_unspent=n_na if na_as_zero else 0,
        missing_rate=rate, missing_rate_weighted=w_rate,
    )
    if not settings.weighted:
        cell.flags.append("非加重（参考）")
    _add_missing_flag(cell, settings)
    return cell, cls, values, w


def _finalize(cell: Cell, settings: AggregateSettings,
              n_for_small: int | None = None) -> Cell:
    """小標本の警告・表示抑制（D-08）。

    判定件数は既定で分母 n（n_valid）。構成比のようにカテゴリ該当 n で
    判定する場合は n_for_small に n_matched を渡す。フラグは重複させない
    （ratio_of_means の再判定で二重に付かないようにする）。
    """
    n = cell.n_valid if n_for_small is None else n_for_small
    if n < settings.small_n_threshold:
        if settings.small_n_mode == "suppress" and cell.value is not None:
            cell.value = None
            if "表示抑制（標本不足）" not in cell.flags:
                cell.flags.append("表示抑制（標本不足）")
        elif "表示抑制（標本不足）" not in cell.flags \
                and "小標本警告" not in cell.flags:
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
    cell, cls, values, w_num = _base_cell(
        df, value_col, spec, weight_columns, settings, unit, denominator,
        na_as_zero=na_as_zero,
        # 加重欠損率は分母側ウェイトで算出する（比推定係数を含めない）
        missing_weight_columns=denominator_weight_columns)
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
    # n_valid は分母（有効回答）のまま、該当者数は n_matched に分ける。
    # 小標本判定は該当者数で行う（推計母数が少数の該当者に依存するため）。
    if condition is not None:
        cell.n_matched = int(mask.sum())
    return _finalize(cell, settings, n_for_small=cell.n_matched)


def weighted_share(df: pl.DataFrame, value_col: str, spec: MissingSpec,
                   weight_columns: list[str], settings: AggregateSettings,
                   condition: pl.Series, denominator: str,
                   extra_flags: list[str] | None = None, note: str = "",
                   na_as_zero: bool = False) -> Cell:
    """条件該当割合（購入率・訪問率・リピーター率等）。分母は有効回答。

    na_as_zero=True では-99未支出も分母に入り、n_valid・欠損率分母も
    それに合わせる。分子該当件数は n_matched に保持する。
    """
    cell, cls, values, w = _base_cell(df, value_col, spec, weight_columns,
                                      settings, "割合", denominator,
                                      na_as_zero=na_as_zero)
    cell.flags.extend(extra_flags or [])
    cell.note = note
    valid = cls["valid"] | cls["na"] if na_as_zero else cls["valid"]
    cell.n_matched = int((valid & condition).sum())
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
    # 購入率は金額推計ではないため比推定係数を含めない。分母側ウェイト
    # （B1第2相では WEIGHT_PH2_{no} のみ）で分子・分母とも算出する。
    rate_weights = denominator_weight_columns \
        if denominator_weight_columns is not None else weight_columns
    rate = weighted_share(df, amount_col, spec, rate_weights, settings,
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
    # 購入者単価の欠損内訳は全体基準で示す（分母の明示のため）。
    # n_valid は購入者数（実際の分母）のまま、該当件数も併記する。
    unit_price.n_total = all_mean.n_total
    unit_price.n_unknown = all_mean.n_unknown
    unit_price.n_not_applicable = all_mean.n_not_applicable
    unit_price.n_blank = all_mean.n_blank
    unit_price.n_unspent = all_mean.n_unspent
    unit_price.n_matched = int(purchaser.sum())
    unit_price.missing_rate = all_mean.missing_rate
    unit_price.missing_rate_weighted = all_mean.missing_rate_weighted
    # 欠損率をコピーしたら警告フラグも同期させる（購入者のみの集計では
    # 欠損率が0になり警告が落ちるため）
    if "欠損率警告" in all_mean.flags \
            and "欠損率警告" not in unit_price.flags:
        unit_price.flags.append("欠損率警告")
    elif "欠損率警告" not in all_mean.flags:
        unit_price.flags = [f for f in unit_price.flags if f != "欠損率警告"]
    return {"purchase_rate": rate, "purchaser_unit_price": unit_price,
            "mean_all": all_mean}


def composition(df: pl.DataFrame, value_col: str, spec: MissingSpec,
                weight_columns: list[str], settings: AggregateSettings,
                choices: dict[str, str] | None = None,
                extra_flags: list[str] | None = None) -> list[dict]:
    """カテゴリ構成比。選択肢ごとに Cell（割合）を返す。

    n_valid は分母の有効回答数、n_matched はカテゴリ該当件数である。
    小標本の警告・表示抑制はカテゴリ該当 n（n_matched）で判定し、
    特色ランキングの順位付け可否は分母 n（n_valid）で判定する
    （regions/compare.py と一致させる規則）。
    """
    base_cell, cls, values, w = _base_cell(
        df, value_col, spec, weight_columns, settings, "割合", "有効回答")
    if extra_flags:
        base_cell.flags.extend(extra_flags)
    valid = cls["valid"]
    w_valid = float(w.filter(valid).sum())
    missing_codes = {float(x) for x in (spec.unknown, spec.not_applicable)
                     if x is not None}
    codes = sorted(
        ({float(v) for v in values.filter(valid).to_list() if v is not None}
         | {float(k) for k in (choices or {})
            if str(k).replace(".", "", 1).replace("-", "", 1).isdigit()})
        - missing_codes
    )
    out = []
    for code in codes:
        mask = valid & (values == code).fill_null(False)
        cell = replace(
            base_cell,
            weight_columns=list(base_cell.weight_columns),
            flags=list(base_cell.flags),
        )
        cell.n_matched = int(mask.sum())
        cell.weighted_denominator = w_valid
        cell.value = float(w.filter(mask).sum()) / w_valid if w_valid > 0 else None
        cell = _finalize(cell, settings, n_for_small=cell.n_matched)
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
    分子・分母は独立に平均し、両変数の共通有効行や泊数>0の行には
    限定しない。分子の金額-99は未支出（0円）として分母に含めるが、
    総額単体の指標は-99を分母から除くため、定義が異なる点を注記する。
    欠損率は分子・分母の高い方を表示し、警告フラグは両方から継承する。
    """
    num_cell = weighted_mean(df, numerator_col, numerator_spec, weight_columns,
                             settings, unit=unit, denominator=denominator,
                             extra_flags=extra_flags, na_as_zero=True)
    den_cell = weighted_mean(df, denominator_col, denominator_spec, weight_columns,
                             settings, unit=unit, denominator=denominator,
                             extra_flags=extra_flags)
    cell = replace(
        num_cell,
        weight_columns=list(num_cell.weight_columns),
        flags=list(num_cell.flags),
    )
    # 分母側（泊数・滞在日数）の小標本・欠損率警告も継承する
    for f in den_cell.flags:
        if f not in cell.flags:
            cell.flags.append(f)

    def _fmt_rate(r: float | None) -> str:
        return "算出不能" if r is None else f"{r:.1%}"

    def _max_rate(a: float | None, b: float | None) -> float | None:
        rates = [r for r in (a, b) if r is not None]
        return max(rates) if rates else None

    cell.missing_rate = _max_rate(num_cell.missing_rate, den_cell.missing_rate)
    cell.missing_rate_weighted = _max_rate(num_cell.missing_rate_weighted,
                                           den_cell.missing_rate_weighted)
    # 欠損内訳件数も高い方の側へ合わせ、分子・分母それぞれの内訳を注記へ明示する
    num_r = num_cell.missing_rate if num_cell.missing_rate is not None else -1.0
    den_r = den_cell.missing_rate if den_cell.missing_rate is not None else -1.0
    if den_r > num_r:
        cell.n_unknown = den_cell.n_unknown
        cell.n_not_applicable = den_cell.n_not_applicable
        cell.n_blank = den_cell.n_blank
        cell.n_unspent = den_cell.n_unspent
    _add_missing_flag(cell, settings)
    if "共通有効行" not in cell.denominator:
        cell.denominator = (cell.denominator
                            + "（分子・分母は独立に平均し、共通有効行に限定しない）")
    base_note = note or "平均同士の比（公表値の定義）"
    cell.note = (
        base_note
        + "。分子の金額-99は未支出（0円）として分母に含める"
        + f"。欠損率は分子{_fmt_rate(num_cell.missing_rate)}・"
          f"分母{_fmt_rate(den_cell.missing_rate)}の高い方を表示"
        + f"（分子内訳: 有効{num_cell.n_valid}・不明{num_cell.n_unknown}・"
          f"未支出{num_cell.n_unspent}・空欄{num_cell.n_blank}／"
          f"分母内訳: 有効{den_cell.n_valid}・不明{den_cell.n_unknown}・"
          f"非該当{den_cell.n_not_applicable}・空欄{den_cell.n_blank}）")
    cell.n_valid = min(num_cell.n_valid, den_cell.n_valid)
    cell.n_matched = None
    # 単一の分母ウェイト合計は存在しないため、分子側の値を残さない
    cell.weighted_denominator = None
    if num_cell.value is not None and den_cell.value:
        cell.value = num_cell.value / den_cell.value
    else:
        cell.value = None
        if den_cell.value == 0:
            if "算出不能" not in cell.flags:
                cell.flags.append("算出不能")
            cell.note += "。分母の平均が0のため算出不能"
        elif "表示抑制（標本不足）" not in cell.flags \
                and "算出不能" not in cell.flags:
            cell.flags.append("算出不能")
    cell.sensitivity = None
    # n_valid を min に更新した後に小標本判定をやり直す
    return _finalize(cell, settings)
