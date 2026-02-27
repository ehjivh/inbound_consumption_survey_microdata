"""
sql_generator.py
================
segment_rules.json から DuckDB 用 CASE WHEN 構文を動的生成する。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BACKEND_DIR       = Path(__file__).resolve().parent
RULES_PATH        = BACKEND_DIR / "segment_rules.json"
DEFAULT_SEGMENT   = "その他"


# ──────────────────────────────────────────────────────────────
# ルール読み込み
# ──────────────────────────────────────────────────────────────

def load_rules() -> dict:
    """segment_rules.json を読み込んで返す。存在しない場合は空ルールを返す。"""
    if not RULES_PATH.exists():
        return _default_rules()
    with RULES_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_rules(rules: dict) -> None:
    """segment_rules.json へ保存する。"""
    with RULES_PATH.open("w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)


def _default_rules() -> dict:
    return {
        "dmo_name": "DMO",
        "segments": []
    }


# ──────────────────────────────────────────────────────────────
# SQL 生成
# ──────────────────────────────────────────────────────────────

def build_case_when(rules: dict) -> str:
    """
    segment_rules.json の内容を DuckDB の CASE WHEN 式に変換する。

    Returns
    -------
    str
        例: ``CASE WHEN ... THEN '泉州滞在層' ... ELSE 'その他' END AS visitor_group``
    """
    segments: list[dict] = rules.get("segments", [])
    if not segments:
        return f"'{DEFAULT_SEGMENT}' AS visitor_group"

    when_clauses: list[str] = []
    for seg in segments:
        name       = _escape_str(seg.get("name", "不明"))
        conditions = seg.get("conditions", [])
        logic      = seg.get("logic", "AND").upper()

        if not conditions:
            continue

        sql_conds = [_build_condition(c) for c in conditions]
        joined    = f" {logic} ".join(f"({c})" for c in sql_conds if c)
        if joined:
            when_clauses.append(f"WHEN ({joined}) THEN '{name}'")

    if not when_clauses:
        return f"'{DEFAULT_SEGMENT}' AS visitor_group"

    return "CASE\n  " + "\n  ".join(when_clauses) + f"\n  ELSE '{DEFAULT_SEGMENT}'\nEND AS visitor_group"


def _build_condition(cond: dict[str, Any]) -> str:
    """単一条件辞書を SQL 文字列へ変換。"""
    variable = cond.get("variable", "")
    operator = cond.get("operator", "eq")
    value    = cond.get("value", "")

    if not variable:
        return ""

    col = f'"{variable}"'

    op_map = {
        "eq":       lambda v: f"{col} = {_sql_val(v)}",
        "neq":      lambda v: f"{col} != {_sql_val(v)}",
        "gt":       lambda v: f"{col} > {_sql_val(v)}",
        "gte":      lambda v: f"{col} >= {_sql_val(v)}",
        "lt":       lambda v: f"{col} < {_sql_val(v)}",
        "lte":      lambda v: f"{col} <= {_sql_val(v)}",
        "contains": lambda v: f"{col} LIKE '%{str(v).replace(chr(39), chr(39)*2)}%'",
        "in":       lambda v: f"{col} IN ({_sql_in_values(v)})",
        "not_in":   lambda v: f"{col} NOT IN ({_sql_in_values(v)})",
        "is_null":  lambda v: f"{col} IS NULL",
        "not_null": lambda v: f"{col} IS NOT NULL",
    }

    builder = op_map.get(operator)
    if builder is None:
        logger.warning("未知の演算子: %s", operator)
        return ""
    return builder(value)


def _sql_val(v: Any) -> str:
    """Python 値を SQL リテラルへ変換。"""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return str(v)
    return f"'{str(v).replace(chr(39), chr(39)*2)}'"


def _sql_in_values(v: Any) -> str:
    """リスト値を SQL IN 用カンマ区切り文字列へ変換。"""
    if isinstance(v, list):
        return ", ".join(_sql_val(item) for item in v)
    # カンマ区切り文字列
    parts = [p.strip() for p in str(v).split(",")]
    return ", ".join(_sql_val(p) for p in parts if p)


def _escape_str(s: str) -> str:
    return s.replace("'", "''")
