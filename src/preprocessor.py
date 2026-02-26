"""
preprocessor.py
===============
メタデータ JSON を用いてデータフレームの数値コードを日本語ラベルへ変換し、
処理済みデータを Parquet へキャッシュする InboundDataProcessor クラスを定義する。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from data_loader import (
    METADATA_DIR,
    PROCESSED_DIR,
    RAW_DIR,
    load_raw_csvs,
)

logger = logging.getLogger(__name__)

# デフォルトのメタデータ JSON パス（A1全国調査用）
DEFAULT_METADATA_PATH = METADATA_DIR / "a1_inbound_survey_metadata.json"
PROCESSED_PARQUET     = PROCESSED_DIR / "inbound_data_merged.parquet"

# 費目別支出列（積み上げ棒グラフ用）
SPENDING_COLS = {
    "F_a": "宿泊費",
    "F_b": "飲食費",
    "F_c": "交通費",
    "F_d": "娯楽等サービス費",
    "F_e": "買物代",
    "F_f": "その他",
}

# 泉州地域に該当する訪問地コード（places.json より）
# ※ 関西空港（2790005）は除外：空港通過のみでは泉州訪問とみなさない
SENSHU_PLACE_CODES: set[str] = {
    # 市区町村コード
    "2710002",  # 堺市
    "2710003",  # 岸和田市
    "2710007",  # 泉大津市
    "2710009",  # 貝塚市
    "2710014",  # 泉佐野市
    "2710020",  # 和泉市
    "2710026",  # 高石市
    "2710029",  # 泉南市
    "2710033",  # 阪南市
    "2710037",  # 忠岡町
    "2710038",  # 熊取町
    "2710039",  # 田尻町
    "2710040",  # 岬町
    # 観光地・スポットコード（関西空港を除く泉州エリア）
    "2780002",  # 堺
    "2780007",  # 泉佐野
    "2780008",  # りんくうタウン
    "2790003",  # 堺泉北港
}

# D1_*_code 列名（訪問地コード）のテンプレート
D1_CODE_COLS = (
    ["D1_入国_code"]
    + [f"D1_{i}_code" for i in range(1, 14)]
    + ["D1_出国_code"]
)


class InboundDataProcessor:
    """
    個票データの数値コードを日本語ラベルに変換するプロセッサ。

    使い方::

        proc = InboundDataProcessor()
        df   = proc.load_and_process()          # 生データ読み込み＋前処理
        df   = proc.load_processed()            # キャッシュから高速読み込み

    Attributes
    ----------
    metadata : dict
        読み込んだメタデータ JSON の `variables` セクション。
    """

    def __init__(
        self,
        metadata_path: Path | str = DEFAULT_METADATA_PATH,
        raw_dir: Path | str = RAW_DIR,
        processed_path: Path | str = PROCESSED_PARQUET,
    ) -> None:
        self.metadata_path  = Path(metadata_path)
        self.raw_dir        = Path(raw_dir)
        self.processed_path = Path(processed_path)
        self._metadata: dict[str, Any] | None = None

    # ──────────────────────────────────────────────────────────
    # パブリック API
    # ──────────────────────────────────────────────────────────

    @property
    def metadata(self) -> dict[str, Any]:
        if self._metadata is None:
            self._metadata = self._load_metadata()
        return self._metadata

    def load_and_process(self, force: bool = False) -> pd.DataFrame:
        """
        生 CSV を読み込んで前処理を行い、Parquet へキャッシュする。

        Parameters
        ----------
        force : bool
            True にすると既存キャッシュを無視して再処理する。
        """
        if not force and self.processed_path.exists():
            logger.info("キャッシュから読み込み: %s", self.processed_path)
            return self.load_processed()

        logger.info("生 CSV を読み込んで前処理を開始します…")
        df = load_raw_csvs(self.raw_dir)
        df = self._apply_metadata_labels(df)
        df = self._add_derived_columns(df)
        self._save_parquet(df)
        return df

    def load_processed(self) -> pd.DataFrame:
        """処理済み Parquet を読み込む。存在しない場合は load_and_process() にフォールバック。"""
        if not self.processed_path.exists():
            logger.warning("Parquet が存在しないため再処理します。")
            return self.load_and_process(force=True)
        return pd.read_parquet(self.processed_path)

    # ──────────────────────────────────────────────────────────
    # 内部メソッド
    # ──────────────────────────────────────────────────────────

    def _load_metadata(self) -> dict[str, Any]:
        """メタデータ JSON を読み込む。"""
        if not self.metadata_path.exists():
            raise FileNotFoundError(f"メタデータが見つかりません: {self.metadata_path}")
        with self.metadata_path.open(encoding="utf-8") as f:
            raw = json.load(f)
        return raw.get("variables", raw)

    def _apply_metadata_labels(self, df: pd.DataFrame) -> pd.DataFrame:
        """カテゴリ型変数の数値コードを日本語ラベルへ置換する。"""
        meta = self.metadata
        for col, col_meta in meta.items():
            if col not in df.columns:
                continue
            categories: dict[str, str] = col_meta.get("categories", {})
            if not categories or col_meta.get("type") not in ("カテゴリ", "文字列"):
                continue

            # 数値コードを文字列キーに揃えてマッピング
            mapping = {str(k): str(v) for k, v in categories.items()}

            # 列が数値型の場合は整数文字列に変換してマッピング
            col_series = df[col]
            if pd.api.types.is_numeric_dtype(col_series):
                col_str = col_series.dropna().apply(lambda x: str(int(x)) if x == int(x) else str(x))
                df[col] = col_series.where(col_series.isna(), col_str.reindex(col_series.index).map(mapping).fillna(col_str.reindex(col_series.index)))
            else:
                col_str = col_series.astype(str).str.strip()
                mapped = col_str.map(mapping)
                # マッピングできた値だけ置換、できなかった値は元の文字列を保持
                df[col] = mapped.where(mapped.notna(), col_str).where(
                    col_series.notna(), other=np.nan
                )
        return df

    def _add_derived_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """分析用の派生列を追加する。"""
        derived: dict[str, Any] = {}

        # ── 関西空港利用フラグ ──────────────────────────
        if "FS1" in df.columns:
            is_kix = df["FS1"].astype(str).str.contains(
                "KIX|関西", na=False, case=False
            ).astype("boolean")
            derived["is_kix"] = is_kix
        else:
            is_kix = pd.array([False] * len(df), dtype="boolean")

        # ── 大阪府訪問フラグ ────────────────────────────
        # 定義: 関西空港（KIX）利用者 OR 大阪府を訪問・滞在した旅行者
        if "D1_pref_27" in df.columns:
            visited_osaka_pref = (
                pd.to_numeric(df["D1_pref_27"], errors="coerce") == 1
            )
        else:
            visited_osaka_pref = pd.Series([False] * len(df), index=df.index)
        derived["visited_osaka"] = (
            pd.array(is_kix, dtype="boolean") | visited_osaka_pref.fillna(False).astype("boolean")
        ).astype("boolean")

        # ── 泉州地域訪問フラグ ──────────────────────────
        # 定義: 関西空港のみ利用者を除き、泉州エリア（市町村・観光地）を訪問・滞在した旅行者
        derived["visited_senshu"] = self._detect_senshu_visit(df)

        # ── KIX のみ利用（泉州未訪問）フラグ ───────────
        senshu_flags = derived["visited_senshu"]
        derived["kix_only_no_senshu"] = (
            pd.array(is_kix, dtype="boolean") & ~pd.array(senshu_flags, dtype="boolean")
        ).astype("boolean")

        # ── 費目列を数値化 ──────────────────────────────
        for col in SPENDING_COLS:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        # ── 総消費額 ────────────────────────────────────
        existing_spend = [c for c in SPENDING_COLS if c in df.columns]
        if existing_spend:
            derived["総消費額"] = df[existing_spend].sum(axis=1, min_count=1)

        # ── 泊数・滞在日数を数値化 ──────────────────────
        for col in ("泊数", "滞在日数"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        # 派生列を一括で結合（断片化抑制）
        if derived:
            df = pd.concat([df, pd.DataFrame(derived, index=df.index)], axis=1)

        return df.copy()  # デフラグ

    def _detect_senshu_visit(self, df: pd.DataFrame) -> pd.arrays.BooleanArray:
        """
        D1_*_code 列を走査して、泉州地域の訪問地コードがあれば True を返す。
        """
        # 実際にデータに存在する D1_*_code 列を抽出
        existing_code_cols = [c for c in D1_CODE_COLS if c in df.columns]

        if not existing_code_cols:
            return pd.array([False] * len(df), dtype="boolean")

        flags = pd.Series([False] * len(df), index=df.index)
        for col in existing_code_cols:
            col_str = df[col].astype(str).str.strip()
            flags |= col_str.isin(SENSHU_PLACE_CODES)

        return flags.astype("boolean")

    def _save_parquet(self, df: pd.DataFrame) -> None:
        """処理済みデータを Parquet 形式で保存する。"""
        self.processed_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(self.processed_path, index=False, engine="pyarrow")
        logger.info("Parquet に保存: %s  (%d 行)", self.processed_path, len(df))


# ─────────────────────────────────────────────────────────────
# スタンドアロン実行（デバッグ用）
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
    proc = InboundDataProcessor()
    df = proc.load_and_process(force=True)
    print(df.shape)
    print(df.dtypes)
    print(df.head(2))
