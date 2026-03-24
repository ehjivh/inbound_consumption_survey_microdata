"""
routers/analysis.py
===================
集計 API エンドポイント。
  - /api/trends       時系列（加重平均消費額・宿泊数）
  - /api/expenditure  費目別消費構造
  - /api/sankey       周遊経路データ
  - /api/filters      動的フィルタ選択肢

すべての集計でウエイトバック（WEIGHT / WEIGHT_PH1_CALIB 等）を適用する。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from database import A1_PARQUET, B1_PARQUET, get_connection
from sql_generator import (
    build_case_when,
    build_cooccurrence_sql,
    build_persona_sample_sql,
    load_rules,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["analysis"])


# ──────────────────────────────────────────────────────────────
# ヘルパー
# ──────────────────────────────────────────────────────────────

def _parquet_exists(path: Path) -> None:
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Parquet が見つかりません。先にデータをアップロードしてください: {path.name}",
        )


def _build_filter_clause(
    survey_year: Optional[List[str]],
    survey_quarter: Optional[List[str]],
    nationality: Optional[List[str]],
    visit_count: Optional[List[str]],
    purpose: Optional[List[str]],
) -> str:
    """サイドバーフィルタを WHERE 句に変換する。"""
    clauses: list[str] = []

    def _in_clause(col: str, vals: list[str]) -> str:
        quoted = ", ".join(f"'{v}'" for v in vals)
        return f"{col} IN ({quoted})"

    if survey_year:
        clauses.append(_in_clause("survey_year", survey_year))
    if survey_quarter:
        clauses.append(_in_clause("survey_quarter", survey_quarter))
    if nationality:
        clauses.append(_in_clause("国籍･地域_c", nationality))
    if visit_count:
        clauses.append(_in_clause("A3", visit_count))
    if purpose:
        clauses.append(_in_clause("B1", purpose))

    return ("WHERE " + " AND ".join(clauses)) if clauses else ""


def _quote_ident(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def _get_parquet_columns(con: duckdb.DuckDBPyConnection, parquet_path: Path) -> list[str]:
    return con.execute(
        f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet('{parquet_path}') LIMIT 0)"
    ).fetchdf()["column_name"].tolist()


def _detect_cooccurrence_item_columns(all_cols: list[str]) -> list[str]:
    """共起分析に使う詳細品目列を検出する。"""
    import re as _re

    # F1_*/F2_* の明細（FA/NA/c は除外）を優先採用
    cols = [
        c for c in all_cols
        if (_re.match(r"^F[12]_\d+$", c) and not c.endswith("_FA") and not c.endswith("_NA"))
    ]
    if cols:
        return sorted(cols, key=lambda x: (x.split("_")[0], int(x.split("_")[1])))

    # フォールバック: 大費目を共起対象とする
    fallback = [c for c in ["F1_1", "F1_2", "F1_3", "F1_4", "F1_5", "F1_6"] if c in all_cols]
    return fallback


def _detect_attribute_columns(all_cols: list[str]) -> list[str]:
    candidates = [
        "国籍･地域_c",
        "性年代",
        "E1",
        "A3",
        "B1",
    ]
    return [c for c in candidates if c in all_cols]


def _detect_expenditure_columns(all_cols: list[str]) -> list[str]:
    import re as _re

    # 1) A1 の金額系（トップカテゴリ）を優先
    a1_amount_cols = [c for c in ["F_a", "F_b", "F_c", "F_d", "F_e", "F_f"] if c in all_cols]
    if a1_amount_cols:
        return a1_amount_cols

    # 2) F1/F2 系（B1 では購入フラグになることがある）
    cols = [
        c for c in all_cols
        if _re.match(r"^F[12]_\d+$", c)
        and not c.endswith("_FA")
        and not c.endswith("_NA")
        and c not in {"F1_c", "F2_c"}
    ]
    return sorted(cols, key=lambda x: (x.split("_")[0], int(x.split("_")[1])))


def _detect_route_columns(all_cols: list[str]) -> list[str]:
    import re as _re

    visit_cols = sorted(
        [c for c in all_cols if _re.match(r"^C1_\d+$", c)],
        key=lambda c: int(c.split("_")[1]),
    )
    route_cols: list[str] = []
    if "C1_入国" in all_cols:
        route_cols.append("C1_入国")
    route_cols.extend(visit_cols[:13])
    if "C1_出国" in all_cols:
        route_cols.append("C1_出国")
    return route_cols


def _is_valid_route_value(v: object) -> bool:
    if v is None:
        return False
    s = str(v).strip()
    if not s:
        return False
    return s not in {"-99", "-98", "None", "nan", "NaN", "非該当"}


def _to_float_or_none(v: object) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except Exception:
        return None


# ──────────────────────────────────────────────────────────────
# /api/filters
# ──────────────────────────────────────────────────────────────

@router.get("/filters")
def get_filters():
    """サイドバー用の動的フィルタ選択肢を返す。A1 Parquet から取得する。"""
    _parquet_exists(A1_PARQUET)
    con = get_connection()

    def _distinct(col: str) -> list:
        try:
            rows = con.execute(
                f"SELECT DISTINCT CAST({col} AS VARCHAR) AS v "
                f"FROM read_parquet('{A1_PARQUET}') "
                f"WHERE {col} IS NOT NULL ORDER BY v"
            ).fetchall()
            return [r[0] for r in rows if r[0] not in ("-99", "-98", "nan", "None")]
        except Exception:
            return []

    return {
        "survey_year":    _distinct("survey_year"),
        "survey_quarter": _distinct("survey_quarter"),
        "nationality":    _distinct("国籍･地域_c"),
        "visit_count":    _distinct("A3"),
        "purpose":        _distinct("B1"),
    }


# ──────────────────────────────────────────────────────────────
# /api/trends
# ──────────────────────────────────────────────────────────────

@router.get("/trends")
def get_trends(
    survey_year:    Optional[List[str]] = Query(default=None),
    survey_quarter: Optional[List[str]] = Query(default=None),
    nationality:    Optional[List[str]] = Query(default=None),
    visit_count:    Optional[List[str]] = Query(default=None),
    purpose:        Optional[List[str]] = Query(default=None),
):
    """
    時系列データを返す。
    - X 軸: 年・四半期
    - Y 軸: 1人当たり総消費額（加重平均）、平均宿泊数（加重平均）
    - visitor_group 別に集計
    """
    _parquet_exists(A1_PARQUET)
    rules        = load_rules()
    case_when    = build_case_when(rules)
    filter_clause = _build_filter_clause(
        survey_year, survey_quarter, nationality, visit_count, purpose
    )
    con = get_connection()

    sql = f"""
    WITH base AS (
        SELECT
            survey_year,
            survey_quarter,
            {case_when},
            WEIGHT,
            CAST(E2 AS DOUBLE) AS total_expenditure,
            CAST(泊数 AS DOUBLE) AS nights
        FROM read_parquet('{A1_PARQUET}')
        {filter_clause}
    )
    SELECT
        survey_year,
        survey_quarter,
        visitor_group,
        SUM(total_expenditure * WEIGHT) / NULLIF(SUM(WEIGHT), 0) AS avg_expenditure,
        SUM(nights          * WEIGHT) / NULLIF(SUM(WEIGHT), 0) AS avg_nights,
        SUM(WEIGHT) AS weighted_count
    FROM base
    WHERE WEIGHT IS NOT NULL AND WEIGHT > 0
    GROUP BY survey_year, survey_quarter, visitor_group
    ORDER BY survey_year, survey_quarter, visitor_group
    """

    try:
        rows = con.execute(sql).fetchdf()
    except Exception as e:
        logger.error("trends SQL error: %s\nSQL: %s", e, sql)
        raise HTTPException(status_code=500, detail=str(e))

    rows = rows.fillna(0)
    return rows.to_dict(orient="records")


# ──────────────────────────────────────────────────────────────
# /api/expenditure
# ──────────────────────────────────────────────────────────────

@router.get("/expenditure")
def get_expenditure(
    survey_year:    Optional[List[str]] = Query(default=None),
    survey_quarter: Optional[List[str]] = Query(default=None),
    nationality:    Optional[List[str]] = Query(default=None),
    visit_count:    Optional[List[str]] = Query(default=None),
    purpose:        Optional[List[str]] = Query(default=None),
    category:       Optional[str]       = Query(default=None, description="ドリルダウン対象大費目 (e.g. F_e=買物代)"),
):
    """
    費目別消費構造を返す。
    - 大費目（5 カテゴリ）の加重平均消費額（Stacked Bar 用）
    - `category` 指定時は当該費目の内訳列を Treemap 用に返す
    """
    _parquet_exists(A1_PARQUET)
    rules         = load_rules()
    case_when     = build_case_when(rules)
    filter_clause = _build_filter_clause(
        survey_year, survey_quarter, nationality, visit_count, purpose
    )
    con = get_connection()

    # A1 Parquet の列名を確認
    all_cols = con.execute(
        f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet('{A1_PARQUET}') LIMIT 0)"
    ).fetchdf()["column_name"].tolist()

    if not category:
        # 大費目集計 (F1_1 〜 F1_12 がある場合は合算、F_* 列が直接ある場合はそれを使用)
        spending_map = _detect_spending_cols(all_cols)
        select_parts = []
        for col, label in spending_map.items():
            # -99/-98 などの非該当コードを除外して加重平均
            select_parts.append(
                f"SUM(CASE WHEN CAST({col} AS DOUBLE) >= 0 THEN CAST({col} AS DOUBLE) * WEIGHT ELSE NULL END)"
                f" / NULLIF(SUM(CASE WHEN CAST({col} AS DOUBLE) >= 0 THEN WEIGHT ELSE NULL END), 0)"
                f" AS \"{label}\""
            )

        if not select_parts:
            raise HTTPException(status_code=404, detail="消費額列が見つかりません。")

        sql = f"""
        WITH base AS (
            SELECT
                {case_when},
                WEIGHT,
                {", ".join(spending_map.keys())}
            FROM read_parquet('{A1_PARQUET}')
            {filter_clause}
        )
        SELECT
            visitor_group,
            {", ".join(select_parts)}
        FROM base
        WHERE WEIGHT IS NOT NULL AND WEIGHT > 0
        GROUP BY visitor_group
        ORDER BY visitor_group
        """
    else:
        # 内訳ドリルダウン（例: 買物代内訳 F1_5_1 〜 F1_5_N）
        sub_cols = [c for c in all_cols if c.startswith(category + "_")]
        if not sub_cols:
            return []

        aggs = [f'SUM("{c}" * WEIGHT) / NULLIF(SUM(WEIGHT), 0) AS "{c}"' for c in sub_cols]
        sql = f"""
        WITH base AS (
            SELECT
                {case_when},
                WEIGHT,
                {", ".join(sub_cols)}
            FROM read_parquet('{A1_PARQUET}')
            {filter_clause}
        )
        SELECT
            visitor_group,
            {", ".join(aggs)}
        FROM base
        WHERE WEIGHT IS NOT NULL AND WEIGHT > 0
        GROUP BY visitor_group
        ORDER BY visitor_group
        """

    try:
        rows = con.execute(sql).fetchdf()
    except Exception as e:
        logger.error("expenditure SQL error: %s\nSQL: %s", e, sql)
        raise HTTPException(status_code=500, detail=str(e))

    rows = rows.fillna(0)
    return rows.to_dict(orient="records")


def _detect_spending_cols(all_cols: list[str]) -> dict[str, str]:
    """A1 Parquet の列名から費目列を検出する。"""
    # 優先: F1_1 〜 F1_11 形式（個票標準）
    candidates = {
        "F_a":   "宿泊費",
        "F_b":   "飲食費",
        "F_c":   "交通費",
        "F_d":   "娯楽等サービス費",
        "F_e":   "買物代",
        "F_f":   "その他",
        "F1_1":  "宿泊費",
        "F1_2":  "飲食費",
        "F1_3":  "交通費",
        "F1_4":  "娯楽等サービス費",
        "F1_5":  "買物代",
        "F1_6":  "その他",
    }
    found: dict[str, str] = {}
    for col, label in candidates.items():
        if col in all_cols and label not in found.values():
            found[col] = label
    return found


# ──────────────────────────────────────────────────────────────
# /api/analysis/co-occurrence
# ──────────────────────────────────────────────────────────────

@router.get("/analysis/co-occurrence")
def get_co_occurrence_network(
    segment_name:    str,
    survey_year:     Optional[List[str]] = Query(default=None),
    survey_quarter:  Optional[List[str]] = Query(default=None),
    nationality:     Optional[List[str]] = Query(default=None),
    visit_count:     Optional[List[str]] = Query(default=None),
    purpose:         Optional[List[str]] = Query(default=None),
    min_pair_count:  int              = Query(default=2, ge=1, le=100),
    top_n_pairs:     int              = Query(default=120, ge=10, le=1000),
):
    """
    セグメント内の詳細消費品目の共起ネットワークを返す。
    - nodes: 品目ノードと出現回数
    - edges: 同時購入された品目ペアと共起回数
    """
    _parquet_exists(A1_PARQUET)
    rules = load_rules()
    case_when = build_case_when(rules)
    filter_clause = _build_filter_clause(
        survey_year, survey_quarter, nationality, visit_count, purpose
    )
    con = get_connection()
    a1_cols = _get_parquet_columns(con, A1_PARQUET)
    item_cols = _detect_cooccurrence_item_columns(a1_cols)

    use_b1_join = False
    join_candidates = ["番号", "調査回"]
    join_keys: list[str] = []
    b1_item_cols: list[str] = []
    if not item_cols and B1_PARQUET.exists():
        b1_cols = _get_parquet_columns(con, B1_PARQUET)
        b1_item_cols = _detect_cooccurrence_item_columns(b1_cols)
        join_keys = [k for k in join_candidates if k in a1_cols and k in b1_cols]
        if b1_item_cols and join_keys:
            item_cols = b1_item_cols
            use_b1_join = True

    if not item_cols:
        raise HTTPException(status_code=404, detail="共起分析対象の明細品目列が見つかりません（A1/B1スキーマ不一致）。")

    if use_b1_join:
        safe_segment = segment_name.replace("'", "''")
        a1_path = str(A1_PARQUET).replace("'", "''")
        b1_path = str(B1_PARQUET).replace("'", "''")
        join_on = " AND ".join(
            f"a.{_quote_ident(k)} = b.{_quote_ident(k)}"
            for k in join_keys
        )
        values_sql = ",\n                ".join(
            f"('{c.replace(chr(39), chr(39) * 2)}', TRY_CAST({_quote_ident(c)} AS DOUBLE))"
            for c in item_cols
        )
        base_cte = f"""
    WITH a_base AS (
        SELECT
            {", ".join(_quote_ident(k) for k in join_keys)},
            {case_when}
        FROM read_parquet('{a1_path}')
        {filter_clause}
    ),
    b_base AS (
        SELECT
            {", ".join(_quote_ident(k) for k in join_keys)},
            {", ".join(_quote_ident(c) for c in item_cols)}
        FROM read_parquet('{b1_path}')
    ),
    base AS (
        SELECT
            ROW_NUMBER() OVER () AS respondent_id,
            a.visitor_group,
            {", ".join(f"b.{_quote_ident(c)} AS {_quote_ident(c)}" for c in item_cols)}
        FROM a_base a
        INNER JOIN b_base b
            ON {join_on}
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
    )
        """
        edge_sql = base_cte + f"""
    , pair_counts AS (
        SELECT
            a.item_name AS source,
            b.item_name AS target,
            COUNT(*) AS co_count
        FROM purchased a
        INNER JOIN purchased b
            ON a.respondent_id = b.respondent_id
           AND a.item_name < b.item_name
        GROUP BY a.item_name, b.item_name
        HAVING COUNT(*) >= {max(1, int(min_pair_count))}
    )
    SELECT
        source,
        target,
        co_count
    FROM pair_counts
    ORDER BY co_count DESC, source, target
    LIMIT {max(1, int(top_n_pairs))}
        """
        node_sql = base_cte + """
    SELECT
        item_name,
        COUNT(*) AS purchase_count
    FROM purchased
    GROUP BY item_name
    ORDER BY purchase_count DESC, item_name
        """
    else:
        edge_sql = build_cooccurrence_sql(
            parquet_path=str(A1_PARQUET),
            case_when_sql=case_when,
            filter_clause=filter_clause,
            segment_name=segment_name,
            item_columns=item_cols,
            min_pair_count=min_pair_count,
            top_n_pairs=top_n_pairs,
        )

        values_sql = ",\n                ".join(
            f"('{c.replace(chr(39), chr(39) * 2)}', TRY_CAST({_quote_ident(c)} AS DOUBLE))"
            for c in item_cols
        )
        safe_segment = segment_name.replace("'", "''")
        node_sql = f"""
    WITH base AS (
        SELECT
            ROW_NUMBER() OVER () AS respondent_id,
            {case_when},
            {", ".join(_quote_ident(c) for c in item_cols)}
        FROM read_parquet('{A1_PARQUET}')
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
    )
    SELECT
        item_name,
        COUNT(*) AS purchase_count
    FROM purchased
    GROUP BY item_name
    ORDER BY purchase_count DESC, item_name
        """

    try:
        edges_df = con.execute(edge_sql).fetchdf()
        nodes_df = con.execute(node_sql).fetchdf()
    except Exception as e:
        logger.error("co-occurrence SQL error: %s\nedge_sql: %s", e, edge_sql)
        raise HTTPException(status_code=500, detail=str(e))

    if nodes_df.empty:
        return {"nodes": [], "edges": []}

    return {
        "nodes": [
            {
                "id": str(r["item_name"]),
                "label": str(r["item_name"]),
                "count": int(r["purchase_count"]),
            }
            for _, r in nodes_df.iterrows()
        ],
        "edges": [
            {
                "source": str(r["source"]),
                "target": str(r["target"]),
                "count": int(r["co_count"]),
            }
            for _, r in edges_df.iterrows()
        ],
    }


# ──────────────────────────────────────────────────────────────
# /api/analysis/persona-sample
# ──────────────────────────────────────────────────────────────

@router.get("/analysis/persona-sample")
def get_persona_sample(
    segment_name:    str,
    survey_year:     Optional[List[str]] = Query(default=None),
    survey_quarter:  Optional[List[str]] = Query(default=None),
    nationality:     Optional[List[str]] = Query(default=None),
    visit_count:     Optional[List[str]] = Query(default=None),
    purpose:         Optional[List[str]] = Query(default=None),
    sample_size:     int              = Query(default=5, ge=1, le=20),
):
    """
    セグメント内の個票をランダム抽出し、
    属性・費目別実額・入出国を含む移動ルート配列を返す。
    """
    _parquet_exists(A1_PARQUET)
    rules = load_rules()
    case_when = build_case_when(rules)
    filter_clause = _build_filter_clause(
        survey_year, survey_quarter, nationality, visit_count, purpose
    )
    con = get_connection()

    a1_cols = _get_parquet_columns(con, A1_PARQUET)
    b1_exists = B1_PARQUET.exists()
    b1_cols = _get_parquet_columns(con, B1_PARQUET) if b1_exists else []

    attribute_cols = _detect_attribute_columns(a1_cols)
    expenditure_cols = _detect_expenditure_columns(a1_cols)

    join_candidates = ["番号", "調査回"]
    join_keys = [k for k in join_candidates if k in a1_cols and k in b1_cols]

    if not expenditure_cols:
        raise HTTPException(status_code=404, detail="費目別実額列（F_a〜F_f / F1_* / F2_*）が見つかりません。")

    route_cols = _detect_route_columns(b1_cols) if b1_cols else _detect_route_columns(a1_cols)
    b1_path: Optional[str] = str(B1_PARQUET) if (b1_exists and route_cols and join_keys) else None
    if b1_path is None and not route_cols:
        # ルート列が両方にない場合は空配列で返す
        route_cols = []

    sql = build_persona_sample_sql(
        a1_parquet_path=str(A1_PARQUET),
        b1_parquet_path=b1_path,
        case_when_sql=case_when,
        filter_clause=filter_clause,
        segment_name=segment_name,
        sample_size=sample_size,
        attribute_columns=attribute_cols,
        expenditure_columns=expenditure_cols,
        route_columns=route_cols,
        join_keys=join_keys,
    )

    try:
        df = con.execute(sql).fetchdf()
    except Exception as e:
        logger.error("persona-sample SQL error: %s\nSQL: %s", e, sql)
        raise HTTPException(status_code=500, detail=str(e))

    if df.empty:
        return {"segment_name": segment_name, "sample_size": 0, "records": []}

    records: list[dict] = []
    for _, row in df.iterrows():
        attributes = {c: row[c] for c in attribute_cols if c in row and row[c] is not None}
        expenditures = {
            c: _to_float_or_none(row[c])
            for c in expenditure_cols
            if (
                c in row
                and _to_float_or_none(row[c]) is not None
                and (_to_float_or_none(row[c]) or 0) > 0
            )
        }
        route = [str(row[c]) for c in route_cols if c in row and _is_valid_route_value(row[c])]

        record = {
            "nationality": row.get("国籍･地域_c") if "国籍･地域_c" in row else None,
            "age_group": row.get("性年代") if "性年代" in row else (row.get("E1") if "E1" in row else None),
            "visit_count": row.get("A3") if "A3" in row else None,
            "attributes": attributes,
            "expenditures": expenditures,
            "route": route,
        }
        if join_keys:
            record["record_keys"] = {k: row[k] for k in join_keys if k in row}
        records.append(record)

    return {
        "segment_name": segment_name,
        "sample_size": len(records),
        "records": records,
    }


# ──────────────────────────────────────────────────────────────
# /api/analysis/join-match-rate
# ──────────────────────────────────────────────────────────────

@router.get("/analysis/join-match-rate")
def get_join_match_rate(
    survey_year:     Optional[List[str]] = Query(default=None),
    survey_quarter:  Optional[List[str]] = Query(default=None),
    nationality:     Optional[List[str]] = Query(default=None),
    visit_count:     Optional[List[str]] = Query(default=None),
    purpose:         Optional[List[str]] = Query(default=None),
):
    """
    A1-B1 の結合キー一致率を返す。

    - 全体一致率
    - visitor_group（セグメント）別一致率
    - survey_year / survey_quarter 別一致率
    """
    _parquet_exists(A1_PARQUET)
    _parquet_exists(B1_PARQUET)

    con = get_connection()
    a1_cols = _get_parquet_columns(con, A1_PARQUET)
    b1_cols = _get_parquet_columns(con, B1_PARQUET)

    join_candidates = ["番号", "調査回"]
    join_keys = [k for k in join_candidates if k in a1_cols and k in b1_cols]
    if not join_keys:
        raise HTTPException(status_code=404, detail="A1/B1で共通の結合キーが見つかりません。")

    rules = load_rules()
    case_when = build_case_when(rules)
    filter_clause = _build_filter_clause(
        survey_year, survey_quarter, nationality, visit_count, purpose
    )

    join_on = " AND ".join(
        f"a.{_quote_ident(k)} = b.{_quote_ident(k)}"
        for k in join_keys
    )

    # A1 側をキー単位で正規化（重複キーは1件に圧縮）
    a_key_cols = ", ".join(_quote_ident(k) for k in join_keys)
    sql_common = f"""
    WITH a_base AS (
        SELECT
            {a_key_cols},
            {case_when},
            CAST(survey_year AS VARCHAR) AS survey_year,
            CAST(survey_quarter AS VARCHAR) AS survey_quarter
        FROM read_parquet('{A1_PARQUET}')
        {filter_clause}
    ),
    a_keys AS (
        SELECT
            {a_key_cols},
            ANY_VALUE(visitor_group) AS visitor_group,
            ANY_VALUE(survey_year) AS survey_year,
            ANY_VALUE(survey_quarter) AS survey_quarter
        FROM a_base
        GROUP BY {a_key_cols}
    ),
    b_keys AS (
        SELECT DISTINCT {a_key_cols}
        FROM read_parquet('{B1_PARQUET}')
    ),
    matched AS (
        SELECT
            a.*,
            CASE WHEN b.{_quote_ident(join_keys[0])} IS NULL THEN 0 ELSE 1 END AS matched
        FROM a_keys a
        LEFT JOIN b_keys b
          ON {join_on}
    )
    """

    summary_sql = sql_common + """
    SELECT
        COUNT(*) AS a1_unique_keys,
        SUM(matched) AS matched_keys,
        ROUND(100.0 * SUM(matched) / NULLIF(COUNT(*), 0), 2) AS match_rate_pct
    FROM matched
    """

    by_segment_sql = sql_common + """
    SELECT
        visitor_group,
        COUNT(*) AS a1_unique_keys,
        SUM(matched) AS matched_keys,
        ROUND(100.0 * SUM(matched) / NULLIF(COUNT(*), 0), 2) AS match_rate_pct
    FROM matched
    GROUP BY visitor_group
    ORDER BY match_rate_pct ASC, a1_unique_keys DESC
    """

    by_wave_sql = sql_common + """
    SELECT
        survey_year,
        survey_quarter,
        COUNT(*) AS a1_unique_keys,
        SUM(matched) AS matched_keys,
        ROUND(100.0 * SUM(matched) / NULLIF(COUNT(*), 0), 2) AS match_rate_pct
    FROM matched
    GROUP BY survey_year, survey_quarter
    ORDER BY survey_year, survey_quarter
    """

    combo_key_sets: list[list[str]] = []
    if "番号" in a1_cols and "番号" in b1_cols:
        combo_key_sets.append(["番号"])
    if all(k in a1_cols and k in b1_cols for k in ["番号", "調査回"]):
        combo_key_sets.append(["番号", "調査回"])
    if all(k in a1_cols and k in b1_cols for k in ["番号", "調査回", "調査種別"]):
        combo_key_sets.append(["番号", "調査回", "調査種別"])

    combo_rates: list[dict] = []
    for keys in combo_key_sets:
        kcols = ", ".join(_quote_ident(k) for k in keys)
        join_expr = " AND ".join(
            f"a.{_quote_ident(k)} = b.{_quote_ident(k)}"
            for k in keys
        )
        combo_sql = f"""
        WITH a_keys AS (
            SELECT DISTINCT {kcols}
            FROM read_parquet('{A1_PARQUET}')
        ),
        b_keys AS (
            SELECT DISTINCT {kcols}
            FROM read_parquet('{B1_PARQUET}')
        )
        SELECT
            COUNT(*) AS a1_unique_keys,
            SUM(CASE WHEN b.{_quote_ident(keys[0])} IS NULL THEN 0 ELSE 1 END) AS matched_keys,
            ROUND(
                100.0 * SUM(CASE WHEN b.{_quote_ident(keys[0])} IS NULL THEN 0 ELSE 1 END)
                / NULLIF(COUNT(*), 0),
                2
            ) AS match_rate_pct
        FROM a_keys a
        LEFT JOIN b_keys b
          ON {join_expr}
        """
        cdf = con.execute(combo_sql).fetchdf()
        if cdf.empty:
            combo_rates.append({
                "keys": keys,
                "a1_unique_keys": 0,
                "matched_keys": 0,
                "match_rate_pct": 0.0,
            })
        else:
            c = cdf.iloc[0].to_dict()
            combo_rates.append({
                "keys": keys,
                "a1_unique_keys": int(c.get("a1_unique_keys", 0) or 0),
                "matched_keys": int(c.get("matched_keys", 0) or 0),
                "match_rate_pct": float(c.get("match_rate_pct", 0) or 0),
            })

    type_distribution = {"a1": [], "b1": []}
    if "調査種別" in a1_cols and "調査種別" in b1_cols:
        a1_type_sql = f"""
        SELECT CAST("調査種別" AS VARCHAR) AS value, COUNT(*) AS cnt
        FROM read_parquet('{A1_PARQUET}')
        GROUP BY 1
        ORDER BY cnt DESC, value
        LIMIT 10
        """
        b1_type_sql = f"""
        SELECT CAST("調査種別" AS VARCHAR) AS value, COUNT(*) AS cnt
        FROM read_parquet('{B1_PARQUET}')
        GROUP BY 1
        ORDER BY cnt DESC, value
        LIMIT 10
        """
        a1_type_df = con.execute(a1_type_sql).fetchdf()
        b1_type_df = con.execute(b1_type_sql).fetchdf()
        type_distribution = {
            "a1": [
                {"value": str(r["value"]), "count": int(r["cnt"])}
                for _, r in a1_type_df.iterrows()
            ],
            "b1": [
                {"value": str(r["value"]), "count": int(r["cnt"])}
                for _, r in b1_type_df.iterrows()
            ],
        }

    try:
        summary_df = con.execute(summary_sql).fetchdf()
        by_segment_df = con.execute(by_segment_sql).fetchdf()
        by_wave_df = con.execute(by_wave_sql).fetchdf()
    except Exception as e:
        logger.error("join-match-rate SQL error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))

    summary = (
        summary_df.iloc[0].to_dict() if not summary_df.empty else {
            "a1_unique_keys": 0,
            "matched_keys": 0,
            "match_rate_pct": 0,
        }
    )

    return {
        "join_keys": join_keys,
        "summary": {
            "a1_unique_keys": int(summary.get("a1_unique_keys", 0) or 0),
            "matched_keys": int(summary.get("matched_keys", 0) or 0),
            "unmatched_keys": int((summary.get("a1_unique_keys", 0) or 0) - (summary.get("matched_keys", 0) or 0)),
            "match_rate_pct": float(summary.get("match_rate_pct", 0) or 0),
        },
        "by_segment": [
            {
                "visitor_group": str(r["visitor_group"]),
                "a1_unique_keys": int(r["a1_unique_keys"]),
                "matched_keys": int(r["matched_keys"]),
                "unmatched_keys": int(r["a1_unique_keys"] - r["matched_keys"]),
                "match_rate_pct": float(r["match_rate_pct"]),
            }
            for _, r in by_segment_df.iterrows()
        ],
        "by_wave": [
            {
                "survey_year": str(r["survey_year"]),
                "survey_quarter": str(r["survey_quarter"]),
                "a1_unique_keys": int(r["a1_unique_keys"]),
                "matched_keys": int(r["matched_keys"]),
                "unmatched_keys": int(r["a1_unique_keys"] - r["matched_keys"]),
                "match_rate_pct": float(r["match_rate_pct"]),
            }
            for _, r in by_wave_df.iterrows()
        ],
        "combo_rates": combo_rates,
        "type_distribution": type_distribution,
    }


# ──────────────────────────────────────────────────────────────
# /api/sankey
# ──────────────────────────────────────────────────────────────

@router.get("/sankey")
def get_sankey(
    survey_year:    Optional[List[str]] = Query(default=None),
    survey_quarter: Optional[List[str]] = Query(default=None),
    nationality:    Optional[List[str]] = Query(default=None),
    visit_count:    Optional[List[str]] = Query(default=None),
    purpose:        Optional[List[str]] = Query(default=None),
    top_n:          int              = Query(default=30, description="上位 N 経路"),
    focus_node:     Optional[str]       = Query(default=None, description="このノードを通過する経路のみ返す"),
):
    """
    Sankey ダイアグラム用の経路データを返す。
    B1 Parquet の itinerary_path 列（カンマ区切り訪問順）と
    WEIGHT_PH1_CALIB を使用する。
    """
    _parquet_exists(B1_PARQUET)
    filter_clause = _build_filter_clause(
        survey_year, survey_quarter, nationality, visit_count, purpose
    )
    con = get_connection()

    # 利用可能な列を確認
    b1_cols = con.execute(
        f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet('{B1_PARQUET}') LIMIT 0)"
    ).fetchdf()["column_name"].tolist()

    weight_col = "WEIGHT_PH1_CALIB" if "WEIGHT_PH1_CALIB" in b1_cols else "WEIGHT_F1" if "WEIGHT_F1" in b1_cols else "WEIGHT"
    entry_col  = "C1_入国" if "C1_入国" in b1_cols else "FS1"
    exit_col   = "C1_出国" if "C1_出国" in b1_cols else "FS1"

    # C1_1 〜 C1_13 列（訪問先テキスト名）を動的検出
    import re as _re
    c1_visit_cols = sorted(
        [c for c in b1_cols if _re.match(r'^C1_\d+$', c)],
        key=lambda c: int(c.split('_')[1])
    )
    if not c1_visit_cols:
        raise HTTPException(status_code=404, detail="C1_1〜C1_13 訪問先列が見つかりません。")

    # 非該当・欠損コードのセット
    BAD = "'nan', 'None', '非該当', '-99', ''"

    def _ok(alias: str) -> str:
        """NULL でなく非該当コードでもない条件"""
        return f"({alias} IS NOT NULL AND {alias} NOT IN ({BAD}))"

    n = len(c1_visit_cols[:13])

    # raw CTE: 各訪問地をキャスト
    raw_cols = [f'CAST("{entry_col}" AS VARCHAR) AS p0'] + \
               [f'CAST("{c}" AS VARCHAR) AS p{i+1}' for i, c in enumerate(c1_visit_cols[:13])]
    raw_cols_str = ",\n        ".join(raw_cols)

    # cln CTE: 非該当を NULL に変換
    cln_cols = [f"CASE WHEN p0 IN ({BAD}) THEN NULL ELSE p0 END AS p0"] + \
               [f"CASE WHEN p{i+1} IN ({BAD}) THEN NULL ELSE p{i+1} END AS p{i+1}" for i in range(n)]
    cln_cols_str = ",\n        ".join(cln_cols)

    # 隣接ペアの UNION ALL を動的生成: p0→p1, p1→p2, ..., p(n-1)→pn
    union_parts: list[str] = []
    # a) entry → 第1訪問地
    union_parts.append(
        f"SELECT p0 AS source, p1 AS target, SUM(w) AS value\n"
        f"    FROM cln WHERE {_ok('p0')} AND {_ok('p1')}\n"
        f"    GROUP BY p0, p1"
    )
    # b) 第j → 第j+1 訪問地
    for j in range(1, n):
        union_parts.append(
            f"SELECT p{j} AS source, p{j+1} AS target, SUM(w) AS value\n"
            f"    FROM cln WHERE {_ok(f'p{j}')} AND {_ok(f'p{j+1}')}\n"
            f"    GROUP BY p{j}, p{j+1}"
        )
    union_sql = "\n    UNION ALL\n    ".join(union_parts)

    sql = f"""
    WITH raw AS (
        SELECT
        {raw_cols_str},
        CAST("{weight_col}" AS DOUBLE) AS w
        FROM read_parquet('{B1_PARQUET}')
        {filter_clause}
        WHERE "{weight_col}" IS NOT NULL AND "{weight_col}" > 0
    ),
    cln AS (
        SELECT {cln_cols_str}, w
        FROM raw
    ),
    links AS (
        {union_sql}
    )
    SELECT source, target, SUM(value) AS value
    FROM links
    WHERE source IS NOT NULL AND target IS NOT NULL
      AND source != target
    GROUP BY source, target
    ORDER BY SUM(value) DESC
    LIMIT {top_n}
    """

    try:
        rows = con.execute(sql).fetchdf()
    except Exception as e:
        logger.error("sankey SQL error: %s\nSQL: %s", e, sql)
        # シンプルフォールバック: itinerary_path 列使用
        return _sankey_fallback(con, filter_clause, top_n)

    if rows.empty:
        return {"nodes": [], "links": []}

    # focus_node 指定時はそのノードを通過するリンクのみ残す
    if focus_node:
        rows = rows[(rows["source"] == focus_node) | (rows["target"] == focus_node)]
        if rows.empty:
            return {"nodes": [], "links": []}

    # Plotly Sankey 形式へ変換
    all_nodes = list(set(rows["source"].tolist() + rows["target"].tolist()))
    node_idx  = {n: i for i, n in enumerate(all_nodes)}

    return {
        "nodes": all_nodes,
        "links": [
            {
                "source": node_idx[r["source"]],
                "target": node_idx[r["target"]],
                "value":  float(r["value"]),
                "source_label": r["source"],
                "target_label": r["target"],
            }
            for _, r in rows.iterrows()
        ],
    }


def _sankey_fallback(con: duckdb.DuckDBPyConnection, filter_clause: str, top_n: int) -> dict:
    """itinerary_path 列からフォールバック集計。"""
    try:
        sql = f"""
        SELECT
            split_part(itinerary_path, ',', 1) AS source,
            split_part(itinerary_path, ',', 2) AS target,
            SUM(WEIGHT) AS value
        FROM read_parquet('{B1_PARQUET}')
        {filter_clause}
        WHERE itinerary_path IS NOT NULL AND itinerary_path != ''
          AND WEIGHT > 0
        GROUP BY source, target
        ORDER BY value DESC
        LIMIT {top_n}
        """
        rows = con.execute(sql).fetchdf()
        if rows.empty:
            return {"nodes": [], "links": []}

        all_nodes = list(set(rows["source"].tolist() + rows["target"].tolist()))
        node_idx  = {n: i for i, n in enumerate(all_nodes)}
        return {
            "nodes": all_nodes,
            "links": [
                {
                    "source": node_idx[r["source"]],
                    "target": node_idx[r["target"]],
                    "value":  float(r["value"]),
                }
                for _, r in rows.iterrows()
            ],
        }
    except Exception:
        return {"nodes": [], "links": []}


# ──────────────────────────────────────────────────────────────
# /api/senshu-flow  泉州地域 前後フロー分析
# ──────────────────────────────────────────────────────────────

@router.get("/senshu-flow")
def get_senshu_flow(
    survey_year:    Optional[List[str]] = Query(default=None),
    survey_quarter: Optional[List[str]] = Query(default=None),
    nationality:    Optional[List[str]] = Query(default=None),
    top_n:          int              = Query(default=15),
):
    """
    泉州地域（segment_rules.json の泉州地域滞在層条件）の
    直前訪問地・直後訪問地を集計して返す。
    B1 Parquet の C1_入国, C1_1〜C1_13, C1_出国 を使用。
    """
    _parquet_exists(B1_PARQUET)
    import re as _re

    # 泉州地域キーワードを segment_rules.json から取得
    rules = load_rules()
    senshu_seg = next(
        (s for s in rules.get("segments", []) if "泉州" in s.get("name", "")),
        None,
    )
    if not senshu_seg:
        raise HTTPException(404, "泉州地域セグメントが segment_rules.json に定義されていません")
    keywords = [c["value"] for c in senshu_seg.get("conditions", []) if c.get("operator") == "contains"]
    if not keywords:
        raise HTTPException(404, "泉州地域セグメントに contains 条件がありません")

    con = get_connection()
    b1_cols = con.execute(
        f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet('{B1_PARQUET}') LIMIT 0)"
    ).fetchdf()["column_name"].tolist()

    weight_col = "WEIGHT_PH1_CALIB" if "WEIGHT_PH1_CALIB" in b1_cols else "WEIGHT"
    entry_col  = "C1_入国" if "C1_入国" in b1_cols else None
    exit_col   = "C1_出国" if "C1_出国" in b1_cols else None
    c1_visit_cols = sorted(
        [c for c in b1_cols if _re.match(r'^C1_\d+$', c)],
        key=lambda c: int(c.split("_")[1]),
    )
    path_cols = (
        ([entry_col] if entry_col else [])
        + c1_visit_cols
        + ([exit_col] if exit_col else [])
    )

    # フィルタ適用して必要列のみ取得
    filter_parts: list[str] = []
    if survey_year:
        filter_parts.append("survey_year IN (" + ",".join(f"'{v}'" for v in survey_year) + ")")
    if survey_quarter:
        filter_parts.append("survey_quarter IN (" + ",".join(f"'{v}'" for v in survey_quarter) + ")")
    if nationality:
        filter_parts.append("国籍･地域_c IN (" + ",".join(f"'{v}'" for v in nationality) + ")")
    where = ("WHERE " + " AND ".join(filter_parts)) if filter_parts else ""

    needed_cols = [f'"{c}"' for c in path_cols if c] + [f'"{weight_col}"']
    try:
        df = con.execute(
            f"SELECT {', '.join(needed_cols)} FROM read_parquet('{B1_PARQUET}') {where}"
        ).fetchdf()
    except Exception as e:
        raise HTTPException(500, str(e))

    BAD = {"nan", "None", "非該当", "-99", "", "nan\n"}

    def is_senshu(val: str) -> bool:
        return bool(val) and val not in BAD and any(kw in val for kw in keywords)

    def is_valid(val: str) -> bool:
        return bool(val) and val not in BAD and val.lower() != "nan" and val.strip() != ""

    before_counts: dict[str, float] = {}
    after_counts:  dict[str, float] = {}

    path_data = df[path_cols].fillna("").astype(str).values
    weights   = df[weight_col].fillna(0).astype(float).values

    for row_vals, w in zip(path_data, weights):
        if w <= 0:
            continue
        for i, place in enumerate(row_vals):
            if is_senshu(place):
                if i > 0:
                    prev = row_vals[i - 1]
                    if is_valid(prev) and not is_senshu(prev):
                        before_counts[prev] = before_counts.get(prev, 0.0) + w
                if i < len(row_vals) - 1:
                    nxt = row_vals[i + 1]
                    if is_valid(nxt) and not is_senshu(nxt):
                        after_counts[nxt] = after_counts.get(nxt, 0.0) + w
                break  # 各行で最初のヒットのみ

    def top(d: dict, n: int) -> list:
        return [
            {"place": p, "count": int(round(v))}
            for p, v in sorted(d.items(), key=lambda x: x[1], reverse=True)[:n]
        ]

    return {
        "senshu_keywords": keywords,
        "before": top(before_counts, top_n),
        "after":  top(after_counts, top_n),
    }


# ──────────────────────────────────────────────────────────────
# /api/segments
# ──────────────────────────────────────────────────────────────

@router.get("/segments")
def get_segment_summary(
    survey_year:    Optional[List[str]] = Query(default=None),
    survey_quarter: Optional[List[str]] = Query(default=None),
    nationality:    Optional[List[str]] = Query(default=None),
):
    """各 visitor_group の加重件数サマリを返す。"""
    _parquet_exists(A1_PARQUET)
    rules         = load_rules()
    case_when     = build_case_when(rules)
    filter_clause = _build_filter_clause(survey_year, survey_quarter, nationality, None, None)
    con = get_connection()

    sql = f"""
    SELECT
        {case_when},
        SUM(WEIGHT) AS weighted_count,
        COUNT(*)    AS sample_count
    FROM read_parquet('{A1_PARQUET}')
    {filter_clause}
    WHERE WEIGHT IS NOT NULL AND WEIGHT > 0
    GROUP BY visitor_group
    ORDER BY weighted_count DESC
    """
    try:
        rows = con.execute(sql).fetchdf()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return rows.to_dict(orient="records")
