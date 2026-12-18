"""地域判定（仕様書第3節）: 訪問地コード列の走査による所属判定。

調査種別ごとの判定方法の違い:
- A1: 訪問地コード列 D1_入国_code、D1_1_code〜D1_13_code、D1_出国_code と
  都道府県訪問フラグ D1_pref_1〜47、調査港 FS1 で判定する。
- B1: 訪問地コード列 C1_入国_code、C1_1_code〜C1_13_code、C1_出国_code と
  都道府県訪問フラグ C1_pref_1〜47、調査港 FS1 で判定する。
  B1の都道府県別支出（第2相）は都道府県単位であり、市区町村・スポット単位の
  支出は算出できない（判定自体は訪問地コードで可能）。
- 空港・港の判定は FS1（調査港＝出発港）の部分一致である（正本 is_kix と同じ）。
  入国港による判定は含めない。
"""
from __future__ import annotations

import polars as pl

CODE_COLUMNS = {
    "A1": ["D1_入国_code"] + [f"D1_{i}_code" for i in range(1, 14)] + ["D1_出国_code"],
    "B1": ["C1_入国_code"] + [f"C1_{i}_code" for i in range(1, 14)] + ["C1_出国_code"],
}
PREF_FLAG_PREFIX = {"A1": "D1_pref_", "B1": "C1_pref_"}
PREF_COLUMNS = {  # コード列に対応する都道府県列（周遊構造用）
    "A1": ["D1_入国_pref"] + [f"D1_{i}_pref" for i in range(1, 14)] + ["D1_出国_pref"],
    "B1": ["C1_入国_pref"] + [f"C1_{i}_pref" for i in range(1, 14)] + ["C1_出国_pref"],
}

METHOD_NOTES = {
    "A1": "A1: D1_*_code（入国港＋訪問地1〜13＋出国港）とD1_pref_*フラグ、FS1で判定",
    "B1": "B1: C1_*_code（入国港＋訪問地1〜13＋出国港）とC1_pref_*フラグ、FS1で判定。"
          "支出は都道府県単位（第2相）のみで、市区町村・スポット単位の支出は算出不能",
}


def code_columns(survey: str, df_columns: list[str]) -> list[str]:
    return [c for c in CODE_COLUMNS.get(survey, []) if c in df_columns]


def region_columns(survey: str, definition: dict) -> list[str]:
    """判定に必要な列（列選択用）。"""
    cols = list(CODE_COLUMNS.get(survey, [])) + list(PREF_COLUMNS.get(survey, []))
    prefix = PREF_FLAG_PREFIX.get(survey, "")
    cols += [f"{prefix}{no}" for no in range(1, 48)]
    cols.append("FS1")
    return cols


def _code_series(df: pl.DataFrame, col: str) -> pl.Series:
    """訪問地コード列を文字列化する。数値コードの .0 を落とし前後空白を除く。"""
    s = df[col]
    if s.dtype == pl.Utf8:
        return s.str.strip_chars()
    num = s.cast(pl.Float64, strict=False)
    return pl.select(
        pl.when(num.is_null()).then(None)
        .when(num == num.floor()).then(num.cast(pl.Int64).cast(pl.Utf8))
        .otherwise(num.cast(pl.Utf8))).to_series()


def _any_code(df: pl.DataFrame, survey: str, codes: set[str]) -> pl.Series:
    mask = pl.Series([False] * df.height, dtype=pl.Boolean)
    if not codes:
        return mask
    for col in code_columns(survey, df.columns):
        mask = mask | _code_series(df, col).is_in(list(codes)).fill_null(False)
    return mask


def _airport_mask(df: pl.DataFrame, airport_codes: list[str]) -> pl.Series:
    mask = pl.Series([False] * df.height, dtype=pl.Boolean)
    if not airport_codes or "FS1" not in df.columns:
        return mask
    fs1 = df["FS1"].cast(pl.Utf8, strict=False).str.to_uppercase()
    for code in airport_codes:
        mask = mask | fs1.str.contains(code.upper(), literal=True).fill_null(False)
    return mask


def _prefecture_mask(df: pl.DataFrame, survey: str,
                     prefecture_nos: list[int]) -> pl.Series:
    mask = pl.Series([False] * df.height, dtype=pl.Boolean)
    prefix = PREF_FLAG_PREFIX.get(survey, "")
    for no in prefecture_nos:
        col = f"{prefix}{no}"
        if col in df.columns:
            mask = mask | (df[col].cast(pl.Float64, strict=False) == 1).fill_null(False)
    return mask


def region_mask(df: pl.DataFrame, survey: str, definition: dict) -> pl.Series:
    """対象地域に属する回答者のマスク。

    構成要素（都道府県・訪問地・空港）はORで判定する。
    exclude_place_codes は「そのコードだけでは訪問とみなさない」除外であり、
    他のコードで該当すれば属する（泉州定義の関西空港除外）。
    must_match_airport_codes がある場合は空港条件が必須となり、
    exclude_if_place_codes のいずれかを訪問していれば属さない（KIX通過のみ）。
    """
    place_codes = {p["code"] for p in definition.get("places") or []}
    place_codes -= set(definition.get("exclude_place_codes") or [])
    mask = (
        _prefecture_mask(df, survey, definition.get("prefecture_nos") or [])
        | _any_code(df, survey, place_codes)
        | _airport_mask(df, definition.get("airport_codes") or [])
    )
    must_airport = definition.get("must_match_airport_codes") or []
    if must_airport:
        # 空港必須型（例: KIX通過のみ）は、他の構成要素がなければ空港条件そのものが本体
        base = mask if (definition.get("prefecture_nos") or place_codes
                        or definition.get("airport_codes")) \
            else pl.Series([True] * df.height, dtype=pl.Boolean)
        mask = base & _airport_mask(df, must_airport)
    exclude_if = set(definition.get("exclude_if_place_codes") or [])
    if exclude_if:
        mask = mask & ~_any_code(df, survey, exclude_if)
    return mask.fill_null(False)


def visited_prefecture_mask(df: pl.DataFrame, survey: str,
                            prefecture_nos: list[int]) -> pl.Series:
    return _prefecture_mask(df, survey, prefecture_nos)
