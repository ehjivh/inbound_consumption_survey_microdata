"""
database.py
===========
DuckDB 接続管理・Parquet 変換ユーティリティ。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import duckdb

logger = logging.getLogger(__name__)

# ── パス定義 ──────────────────────────────────────────────────
BACKEND_DIR  = Path(__file__).resolve().parent
APP_DIR      = BACKEND_DIR.parent
DATA_DIR     = APP_DIR / "data"
PARQUET_DIR  = DATA_DIR / "parquet"

A1_PARQUET = PARQUET_DIR / "a1_survey.parquet"
B1_PARQUET = PARQUET_DIR / "b1_survey.parquet"
B2_PARQUET = PARQUET_DIR / "b2_survey.parquet"

PARQUET_DIR.mkdir(parents=True, exist_ok=True)


def get_connection() -> duckdb.DuckDBPyConnection:
    """インメモリ DuckDB 接続を返す（呼び出し毎に新規）。"""
    con = duckdb.connect(database=":memory:")
    return con


def get_persistent_connection(db_path: Optional[Path] = None) -> duckdb.DuckDBPyConnection:
    """永続 DuckDB 接続を返す。"""
    if db_path is None:
        db_path = DATA_DIR / "survey.duckdb"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(db_path))


def read_parquet(survey_type: str) -> duckdb.DuckDBPyConnection:
    """指定した調査種別の Parquet を読み込んだ接続を返す。"""
    mapping = {"A1": A1_PARQUET, "B1": B1_PARQUET, "B2": B2_PARQUET}
    path = mapping.get(survey_type.upper())
    if path is None:
        raise ValueError(f"未知の調査種別: {survey_type}")
    if not path.exists():
        raise FileNotFoundError(f"Parquet が存在しません: {path}")

    con = get_connection()
    con.execute(f"CREATE VIEW survey AS SELECT * FROM read_parquet('{path}')")
    return con


def list_parquet_files() -> dict[str, bool]:
    """Parquet ファイルの存在状況を返す。"""
    return {
        "A1": A1_PARQUET.exists(),
        "B1": B1_PARQUET.exists(),
        "B2": B2_PARQUET.exists(),
    }
