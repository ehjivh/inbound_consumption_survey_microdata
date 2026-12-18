"""回答の欠損・無回答の扱い（仕様書付記2）。

不明(-98)・非該当(-99)・空欄・0円を区別する。後続フェーズの集計は
MissingBreakdown を必ず併記できるよう、ここで型と計算を確定させる。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import polars as pl

UNKNOWN_CODE = -98
NOT_APPLICABLE_CODE = -99
DEFAULT_MISSING_RATE_THRESHOLD = 0.10


@dataclass(frozen=True)
class MissingSpec:
    """変数ごとの欠損コード定義（変数リスト由来）。None はその欠損種別なし。"""
    unknown: int | None = None
    not_applicable: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MissingBreakdown:
    """1変数（または1集計セル）の欠損内訳。分母は有効回答。"""
    n_total: int
    n_valid: int
    n_unknown: int
    n_not_applicable: int
    n_blank: int
    missing_rate: float | None          # (不明+空欄)/(全体-非該当) 非加重
    missing_rate_weighted: float | None  # 同・加重
    threshold: float = DEFAULT_MISSING_RATE_THRESHOLD

    @property
    def warning(self) -> bool:
        # 非加重・加重のどちらかが閾値を超えたら警告する（付記2-3）
        rates = [r for r in (self.missing_rate, self.missing_rate_weighted)
                 if r is not None]
        return bool(rates) and max(rates) > self.threshold

    def to_dict(self) -> dict:
        d = asdict(self)
        d["warning"] = self.warning
        return d


def _is_code(col: str, code: int | None) -> pl.Expr:
    if code is None:
        return pl.lit(False)
    return (pl.col(col).cast(pl.Float64, strict=False) == code).fill_null(False)


def missing_expressions(col: str, spec: MissingSpec,
                        weight_col: str | None = None) -> dict[str, pl.Expr]:
    """LazyFrame.select / agg で使える欠損集計式。文字列列でも壊れない。"""
    blank = pl.col(col).is_null() | (
        pl.col(col).cast(pl.Utf8, strict=False).str.strip_chars() == ""
    ).fill_null(False)
    unknown = _is_code(col, spec.unknown) & ~blank
    na = _is_code(col, spec.not_applicable) & ~blank
    valid = ~blank & ~unknown & ~na
    exprs = {
        "n_total": pl.len(),
        "n_valid": valid.sum(),
        "n_unknown": unknown.sum(),
        "n_not_applicable": na.sum(),
        "n_blank": blank.sum(),
    }
    if weight_col:
        w = pl.col(weight_col).cast(pl.Float64, strict=False).fill_null(0.0)
        exprs["w_missing"] = pl.when(unknown | blank).then(w).otherwise(0.0).sum()
        exprs["w_base"] = pl.when(~na).then(w).otherwise(0.0).sum()
    return exprs


def breakdown_from_row(row: dict, threshold: float = DEFAULT_MISSING_RATE_THRESHOLD) -> MissingBreakdown:
    n_total = int(row["n_total"]); n_na = int(row["n_not_applicable"])
    n_unknown = int(row["n_unknown"]); n_blank = int(row["n_blank"])
    base = n_total - n_na
    rate = (n_unknown + n_blank) / base if base > 0 else None
    w_rate = None
    if row.get("w_base"):
        w_rate = float(row["w_missing"]) / float(row["w_base"])
    return MissingBreakdown(n_total, int(row["n_valid"]), n_unknown, n_na, n_blank,
                            rate, w_rate, threshold)


def compute_missing(lf: pl.LazyFrame, columns: dict[str, MissingSpec],
                    weight_col: str | None = None,
                    threshold: float = DEFAULT_MISSING_RATE_THRESHOLD) -> dict[str, MissingBreakdown]:
    """指定列群の欠損内訳を1回のスキャンで計算する。"""
    available = set(lf.collect_schema().names())
    use_weight = weight_col if weight_col in available else None
    exprs: list[pl.Expr] = []
    keys: list[str] = []
    for col, spec in columns.items():
        if col not in available:
            continue
        for k, e in missing_expressions(col, spec, use_weight).items():
            exprs.append(e.alias(f"{col}\x1f{k}"))
            keys.append(col)
    if not exprs:
        return {}
    row = lf.select(exprs).collect().to_dicts()[0]
    out: dict[str, MissingBreakdown] = {}
    for col in dict.fromkeys(keys):
        sub = {k.split("\x1f")[1]: v for k, v in row.items() if k.startswith(col + "\x1f")}
        out[col] = breakdown_from_row(sub, threshold)
    return out
