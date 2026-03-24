"""
sql_generator.py
================
segment_rules.json から DuckDB 用 CASE WHEN 構文を動的生成する。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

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


def _quote_ident(col: str) -> str:
    """DuckDB 用に識別子を二重引用符でエスケープする。"""
    return '"' + col.replace('"', '""') + '"'


def build_cooccurrence_sql(
    parquet_path: str,
    case_when_sql: str,
    filter_clause: str,
    segment_name: str,
    item_columns: list[str],
    min_pair_count: int = 2,
    top_n_pairs: int = 120,
) -> str:
    """
    セグメント内の品目共起ペアを抽出する SQL を生成する。

    item_columns は「購入した」とみなす判定対象列。
    値が 0 より大きい場合を購入扱いとして共起カウントする。
    """
    if not item_columns:
        return "SELECT NULL WHERE FALSE"

    safe_path = parquet_path.replace("'", "''")
    safe_segment = _escape_str(segment_name)
    min_pair_count = max(1, int(min_pair_count))
    top_n_pairs = max(1, int(top_n_pairs))

    value_rows = []
    for col in item_columns:
        q = _quote_ident(col)
        value_rows.append(f"('{_escape_str(col)}', TRY_CAST({q} AS DOUBLE))")
    values_sql = ",\n                ".join(value_rows)

    return f"""
    WITH base AS (
        SELECT
            ROW_NUMBER() OVER () AS respondent_id,
            {case_when_sql},
            {", ".join(_quote_ident(c) for c in item_columns)}
        FROM read_parquet('{safe_path}')
        {filter_clause}
    ),
    segment_base AS (
        SELECT *
        FROM base
        WHERE visitor_group = '{safe_segment}'
    ),
    purchased AS (
        SELECT
            respondent_id,
            v.item_name
        FROM segment_base
        CROSS JOIN LATERAL (
            VALUES
                {values_sql}
        ) AS v(item_name, item_value)
        WHERE v.item_value IS NOT NULL
          AND v.item_value > 0
    ),
    pair_counts AS (
        SELECT
            a.item_name AS source,
            b.item_name AS target,
            COUNT(*) AS co_count
        FROM purchased a
        INNER JOIN purchased b
            ON a.respondent_id = b.respondent_id
           AND a.item_name < b.item_name
        GROUP BY a.item_name, b.item_name
        HAVING COUNT(*) >= {min_pair_count}
    )
    SELECT
        source,
        target,
        co_count
    FROM pair_counts
    ORDER BY co_count DESC, source, target
    LIMIT {top_n_pairs}
    """


def build_persona_sample_sql(
    a1_parquet_path: str,
    b1_parquet_path: Optional[str],
    case_when_sql: str,
    filter_clause: str,
    segment_name: str,
    sample_size: int,
    attribute_columns: list[str],
    expenditure_columns: list[str],
    route_columns: list[str],
    join_keys: list[str],
) -> str:
    """
    セグメントに属する個票をランダム抽出する SQL を生成する。

    - attribute_columns: 国籍・年齢層・訪日回数など
    - expenditure_columns: F1_1, F1_2 ... など実回答値列
    - route_columns: C1_入国, C1_1 ... C1_出国
    """
    sample_size = max(1, int(sample_size))
    safe_a1 = a1_parquet_path.replace("'", "''")
    safe_segment = _escape_str(segment_name)

    a_cols = list(dict.fromkeys(attribute_columns + expenditure_columns + join_keys))
    a_cols_sql = ",\n            ".join(f"a.{_quote_ident(c)} AS {_quote_ident(c)}" for c in a_cols)

    if b1_parquet_path and route_columns and join_keys:
        safe_b1 = b1_parquet_path.replace("'", "''")
        join_on = " AND ".join(
            f"a.{_quote_ident(k)} = b.{_quote_ident(k)}"
            for k in join_keys
        )
        b_route_sql = ",\n            ".join(f"b.{_quote_ident(c)} AS {_quote_ident(c)}" for c in route_columns)
        base_select = (
            f"{a_cols_sql},\n"
            f"            {b_route_sql}"
            if a_cols_sql and b_route_sql
            else a_cols_sql or b_route_sql
        )
        from_sql = (
            f"FROM a_source a\n"
            f"        LEFT JOIN read_parquet('{safe_b1}') b ON {join_on}"
        )
    else:
        route_sql = ",\n            ".join(f"a.{_quote_ident(c)} AS {_quote_ident(c)}" for c in route_columns)
        base_select = (
            f"{a_cols_sql},\n"
            f"            {route_sql}"
            if a_cols_sql and route_sql
            else a_cols_sql or route_sql
        )
        from_sql = "FROM a_source a"

    return f"""
    WITH a_source AS (
        SELECT
            *,
            {case_when_sql}
        FROM read_parquet('{safe_a1}')
        {filter_clause}
    ),
    base AS (
        SELECT
            {base_select},
            a.visitor_group
        {from_sql}
    ),
    sampled AS (
        SELECT *
        FROM base
        WHERE visitor_group = '{safe_segment}'
        ORDER BY RANDOM()
        LIMIT {sample_size}
    )
    SELECT *
    FROM sampled
    """
