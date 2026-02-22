"""
data_loader.py
==============
data/raw/ 以下のすべての CSVファイルを自動検知して読み込み・結合するモジュール。
新規 CSV を data/raw/ に置くだけでパイプラインに自動反映される。
"""

from __future__ import annotations

import glob
import logging
from pathlib import Path

import numpy as np
import pandas as pd

# ── ロガー設定 ──────────────────────────────────────────
logger = logging.getLogger(__name__)

# ── プロジェクトルート ────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR      = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
METADATA_DIR  = PROJECT_ROOT / "data" / "metadata"

# 読み込み時に欠測値として扱うマーカー
MISSING_MARKERS = [-99, -98, "-99", "-98", "非該当", "不明", "NA"]


# ─────────────────────────────────────────────────────────────
# パブリック API
# ─────────────────────────────────────────────────────────────

def load_raw_csvs(
    raw_dir: Path | str = RAW_DIR,
    encoding: str = "utf-8-sig",
    survey_type: str | None = None,
) -> pd.DataFrame:
    """
    raw_dir 以下の全 CSV を読み込んで縦結合した DataFrame を返す。

    Parameters
    ----------
    raw_dir : Path | str
        CSV ファイルが格納されたディレクトリ（再帰的に検索）。
    encoding : str
        CSV のエンコーディング（デフォルト: utf-8-sig）。
    survey_type : str | None
        'A1'/'B1'/'B2' を指定すると該当調査種別のみ読み込む。None で全種別。

    Returns
    -------
    pd.DataFrame
        結合された生データ。「調査回」カラムでソート済み。
    """
    raw_dir = Path(raw_dir)
    csv_files = sorted(glob.glob(str(raw_dir / "**" / "*.csv"), recursive=True))

    if not csv_files:
        raise FileNotFoundError(
            f"CSV ファイルが見つかりません: {raw_dir}\n"
            "data/raw/ に個票 CSV を配置してください。"
        )

    dfs: list[pd.DataFrame] = []
    for fpath in csv_files:
        logger.info("読み込み: %s", fpath)
        try:
            df = _read_single_csv(fpath, encoding)
        except UnicodeDecodeError:
            logger.warning("UTF-8 失敗、Shift-JIS で再試行: %s", fpath)
            df = _read_single_csv(fpath, "shift-jis")

        # ファイル名からソース情報を付与
        stem = Path(fpath).stem
        df["_source_file"] = stem
        dfs.append(df)

    merged = pd.concat(dfs, ignore_index=True, sort=False)

    # 調査種別フィルタ
    if survey_type and "調査種別" in merged.columns:
        merged = merged[merged["調査種別"].astype(str).str.strip() == survey_type]

    # 数値型で欠測マーカーを NaN に変換
    merged = _replace_missing(merged)

    # 調査回でソート
    if "調査回" in merged.columns:
        merged = merged.sort_values("調査回", ignore_index=True)

    logger.info("結合完了: %d 行 × %d 列", *merged.shape)
    return merged


def get_available_surveys(raw_dir: Path | str = RAW_DIR) -> list[str]:
    """data/raw/ にある CSV ファイル名の一覧を返す。"""
    raw_dir = Path(raw_dir)
    return [Path(f).name for f in sorted(glob.glob(str(raw_dir / "**" / "*.csv"), recursive=True))]


# ─────────────────────────────────────────────────────────────
# 内部ヘルパー
# ─────────────────────────────────────────────────────────────

def _read_single_csv(fpath: str, encoding: str) -> pd.DataFrame:
    """1 つの CSV を低メモリ消費で読み込む。"""
    return pd.read_csv(
        fpath,
        encoding=encoding,
        dtype=str,          # まず全列を文字列として読む（後で型変換）
        low_memory=False,
    )


def _replace_missing(df: pd.DataFrame) -> pd.DataFrame:
    """
    数値列の欠測マーカー (-99, -98) を NaN に置換して数値型へ変換する。
    文字列欠測値（非該当, 不明）も NaN に統一する。
    """
    str_missing = {str(m) for m in MISSING_MARKERS}

    # ① 全セルの文字列的欠測を NaN に一括置換
    df = df.replace(list(str_missing), np.nan)

    # ② 列ごとに数値化を試みる（coerce=その列だけ文字列のまま）
    numeric_cols = []
    for col in df.columns:
        if col.startswith("_"):
            continue
        converted = pd.to_numeric(df[col], errors="coerce")
        # 変換成功率が 50 %超なら数値列とみなす
        non_null = df[col].notna().sum()
        if non_null == 0:
            continue
        conv_ok = converted.notna().sum()
        if conv_ok / non_null >= 0.5:
            # 欠測マーカーの数値 (-99, -98) も NaN へ
            numeric_cols.append(col)
            df[col] = converted.where(~converted.isin([-99.0, -98.0]))

    return df
