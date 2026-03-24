"""
routers/overview.py
===================
全国マクロ概況とデータ辞書を提供する API。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb
from fastapi import APIRouter, HTTPException

from database import A1_PARQUET, B1_PARQUET, get_connection

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/overview", tags=["overview"])

_METADATA_DIR = Path(__file__).resolve().parents[3] / "data" / "metadata"
_A1_METADATA = _METADATA_DIR / "a1_inbound_survey_metadata.json"
_B1_METADATA = _METADATA_DIR / "b1_inbound_survey_metadata.json"


def _parquet_exists(path: Path) -> None:
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Parquet が見つかりません。先にデータをアップロードしてください: {path.name}",
        )


def _get_columns(con: duckdb.DuckDBPyConnection, parquet_path: Path) -> List[str]:
    return con.execute(
        f"SELECT column_name FROM (DESCRIBE SELECT * FROM read_parquet('{parquet_path}') LIMIT 0)"
    ).fetchdf()["column_name"].tolist()


def _pick_first(columns: List[str], candidates: List[str]) -> Optional[str]:
    for c in candidates:
        if c in columns:
            return c
    return None


def _period_expr(columns: List[str], alias: str = "") -> tuple[str, str]:
    pfx = f"{alias}." if alias else ""
    year_expr = "'unknown'"
    quarter_expr = "'unknown'"

    if "survey_year" in columns:
        year_expr = f"CAST({pfx}survey_year AS VARCHAR)"
    elif "調査回" in columns:
        year_expr = "'unknown'"

    if "survey_quarter" in columns:
        quarter_expr = f"CAST({pfx}survey_quarter AS VARCHAR)"
    elif "調査回" in columns:
        quarter_expr = f"CAST({pfx}\"調査回\" AS VARCHAR)"

    return year_expr, quarter_expr


def _a1_spend_columns(columns: List[str]) -> List[str]:
    preferred = ["F_a", "F_b", "F_c", "F_d", "F_e", "F_f"]
    found = [c for c in preferred if c in columns]
    if found:
        return found

    fallback = [c for c in ["F1_1", "F1_2", "F1_3", "F1_4", "F1_5", "F1_6"] if c in columns]
    return fallback


def _load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"メタデータが見つかりません: {path}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _dictionary_rows() -> List[Dict[str, Any]]:
    a1 = _load_json(_A1_METADATA)
    b1 = _load_json(_B1_METADATA)

    def _to_rows(source: str, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        variables = payload.get("variables", {})
        for var_name, meta in variables.items():
            label = str(meta.get("label", ""))
            vtype = str(meta.get("type", "不明"))
            cats = meta.get("categories", {})
            cat_list: List[Dict[str, str]] = []
            if isinstance(cats, dict):
                cat_list = [
                    {"code": str(k), "label": str(v)}
                    for k, v in cats.items()
                ]
            out.append(
                {
                    "source": source,
                    "variable": str(var_name),
                    "label": label,
                    "type": vtype,
                    "categories": cat_list,
                }
            )
        return out

    rows = _to_rows("A1", a1) + _to_rows("B1", b1)
    rows.sort(key=lambda r: (r["variable"], r["source"]))
    return rows


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


@router.get("/trends")
def get_overview_trends() -> Dict[str, Any]:
    """全国の総訪問者数・推計総消費額の時系列推移を返す。"""
    con = get_connection()

    rows: Dict[tuple[str, str], Dict[str, Any]] = {}

    # 総訪問者数（B1優先）
    if B1_PARQUET.exists():
        b1_cols = _get_columns(con, B1_PARQUET)
        visitor_weight = _pick_first(b1_cols, ["WEIGHT_PH1_CALIB", "WEIGHT_F1", "WEIGHT"])
        if visitor_weight is not None:
            y_expr, q_expr = _period_expr(b1_cols)
            v_sql = f"""
            SELECT
              {y_expr} AS survey_year,
              {q_expr} AS survey_quarter,
              SUM(COALESCE(TRY_CAST("{visitor_weight}" AS DOUBLE), 0)) AS total_visitors
            FROM read_parquet('{B1_PARQUET}')
            GROUP BY 1, 2
            """
            for y, q, vis in con.execute(v_sql).fetchall():
                key = (str(y), str(q))
                rows.setdefault(key, {"survey_year": str(y), "survey_quarter": str(q), "total_visitors": 0.0, "total_expenditure": 0.0})
                rows[key]["total_visitors"] = float(vis or 0)

    if not rows:
        # B1が無い場合はA1から代替算出
        _parquet_exists(A1_PARQUET)
        a1_cols = _get_columns(con, A1_PARQUET)
        a1_weight = _pick_first(a1_cols, ["WEIGHT", "WEIGHT_H"])
        if a1_weight is not None:
            y_expr, q_expr = _period_expr(a1_cols)
            v_sql = f"""
            SELECT
              {y_expr} AS survey_year,
              {q_expr} AS survey_quarter,
              SUM(COALESCE(TRY_CAST("{a1_weight}" AS DOUBLE), 0)) AS total_visitors
            FROM read_parquet('{A1_PARQUET}')
            GROUP BY 1, 2
            """
            for y, q, vis in con.execute(v_sql).fetchall():
                key = (str(y), str(q))
                rows.setdefault(key, {"survey_year": str(y), "survey_quarter": str(q), "total_visitors": 0.0, "total_expenditure": 0.0})
                rows[key]["total_visitors"] = float(vis or 0)

    # 推計総消費額（A1）
    _parquet_exists(A1_PARQUET)
    a1_cols = _get_columns(con, A1_PARQUET)
    spend_cols = _a1_spend_columns(a1_cols)
    spend_weight = _pick_first(a1_cols, ["WEIGHT", "WEIGHT_H"])
    if spend_cols and spend_weight is not None:
        y_expr, q_expr = _period_expr(a1_cols)
        spend_expr = " + ".join([f"COALESCE(TRY_CAST(\"{c}\" AS DOUBLE), 0)" for c in spend_cols])
        s_sql = f"""
        SELECT
          {y_expr} AS survey_year,
          {q_expr} AS survey_quarter,
          SUM(({spend_expr}) * COALESCE(TRY_CAST("{spend_weight}" AS DOUBLE), 0)) AS total_expenditure
        FROM read_parquet('{A1_PARQUET}')
        GROUP BY 1, 2
        """
        for y, q, exp in con.execute(s_sql).fetchall():
            key = (str(y), str(q))
            rows.setdefault(key, {"survey_year": str(y), "survey_quarter": str(q), "total_visitors": 0.0, "total_expenditure": 0.0})
            rows[key]["total_expenditure"] = float(exp or 0)

    data = sorted(rows.values(), key=lambda r: (r["survey_year"], r["survey_quarter"]))
    return {"data": data}


@router.get("/composition")
def get_overview_composition() -> Dict[str, Any]:
    """国籍・来訪目的の市場構成比を返す。"""
    _parquet_exists(A1_PARQUET)
    con = get_connection()
    a1_cols = _get_columns(con, A1_PARQUET)

    weight_col = _pick_first(a1_cols, ["WEIGHT", "WEIGHT_H"])
    if weight_col is None:
        raise HTTPException(status_code=404, detail="A1に重み列（WEIGHT系）が見つかりません。")

    result: Dict[str, Any] = {"nationality": [], "purpose": []}

    if "国籍･地域_c" in a1_cols:
        nat_sql = f"""
        WITH base AS (
          SELECT
            CAST("国籍･地域_c" AS VARCHAR) AS code,
            SUM(COALESCE(TRY_CAST("{weight_col}" AS DOUBLE), 0)) AS w
          FROM read_parquet('{A1_PARQUET}')
          GROUP BY 1
        ), tot AS (
          SELECT SUM(w) AS w_total FROM base
        )
        SELECT code, w, CASE WHEN w_total > 0 THEN 100.0 * w / w_total ELSE 0 END AS share_pct
        FROM base, tot
        ORDER BY w DESC
        LIMIT 20
        """
        result["nationality"] = [
            {"code": str(code), "weighted_visitors": float(w or 0), "share_pct": float(p or 0)}
            for code, w, p in con.execute(nat_sql).fetchall()
        ]

    if "B1" in a1_cols:
        purpose_sql = f"""
        WITH base AS (
          SELECT
            CAST("B1" AS VARCHAR) AS code,
            SUM(COALESCE(TRY_CAST("{weight_col}" AS DOUBLE), 0)) AS w
          FROM read_parquet('{A1_PARQUET}')
          GROUP BY 1
        ), tot AS (
          SELECT SUM(w) AS w_total FROM base
        )
        SELECT code, w, CASE WHEN w_total > 0 THEN 100.0 * w / w_total ELSE 0 END AS share_pct
        FROM base, tot
        ORDER BY w DESC
        LIMIT 20
        """
        result["purpose"] = [
            {"code": str(code), "weighted_visitors": float(w or 0), "share_pct": float(p or 0)}
            for code, w, p in con.execute(purpose_sql).fetchall()
        ]

    return result


@router.get("/prefectures")
def get_overview_prefectures() -> Dict[str, Any]:
    """都道府県別の訪問率・消費額ランキングを返す。"""
    _parquet_exists(A1_PARQUET)
    con = get_connection()
    a1_cols = _get_columns(con, A1_PARQUET)

    pref_cols = sorted(
        [c for c in a1_cols if re.match(r"^D1_pref_\d+$", c)],
        key=lambda x: int(x.split("_")[-1]),
    )
    if not pref_cols:
        raise HTTPException(status_code=404, detail="A1に都道府県列（D1_pref_*）が見つかりません。")

    weight_col = _pick_first(a1_cols, ["WEIGHT", "WEIGHT_H"])
    if weight_col is None:
        raise HTTPException(status_code=404, detail="A1に重み列（WEIGHT系）が見つかりません。")

    spend_cols = _a1_spend_columns(a1_cols)
    spend_expr = " + ".join([f"COALESCE(TRY_CAST(\"{c}\" AS DOUBLE), 0)" for c in spend_cols]) if spend_cols else "0"

    values_sql = ",\n                ".join(
        [f"('{c.split('_')[-1]}', CAST(\"{c}\" AS VARCHAR))" for c in pref_cols]
    )
    pref_select_sql = ", ".join([f'"{c}"' for c in pref_cols])

    sql = f"""
    WITH respondents AS (
      SELECT
        ROW_NUMBER() OVER () AS rid,
        COALESCE(TRY_CAST("{weight_col}" AS DOUBLE), 0) AS w,
        ({spend_expr}) AS spend,
                {pref_select_sql}
      FROM read_parquet('{A1_PARQUET}')
      WHERE COALESCE(TRY_CAST("{weight_col}" AS DOUBLE), 0) > 0
    ),
    visited AS (
      SELECT
        rid,
        w,
        spend,
                v.pref_id
      FROM respondents
      CROSS JOIN LATERAL (
        VALUES
          {values_sql}
            ) AS v(pref_id, flag_val)
            WHERE v.flag_val IS NOT NULL
                AND (
                    COALESCE(TRY_CAST(v.flag_val AS DOUBLE), 0) > 0
                    OR LOWER(v.flag_val) IN ('true', 't', 'yes', 'y')
                )
    ),
    dedup AS (
      SELECT
        rid,
        pref_id,
        MAX(w) AS w,
        MAX(spend) AS spend
      FROM visited
      GROUP BY rid, pref_id
    ),
    total AS (
      SELECT SUM(w) AS total_w FROM respondents
    )
    SELECT
      pref_id,
      SUM(w) AS weighted_visitors,
      SUM(spend * w) AS est_expenditure,
      CASE WHEN total_w > 0 THEN 100.0 * SUM(w) / total_w ELSE 0 END AS visit_rate_pct
    FROM dedup, total
    GROUP BY pref_id, total_w
    ORDER BY weighted_visitors DESC
    LIMIT 10
    """

    rows = con.execute(sql).fetchall()

    pref_map: Dict[str, str] = {}
    try:
        a1_meta = _load_json(_A1_METADATA)
        pref_map = {str(k): str(v) for k, v in a1_meta.get("prefectures", {}).items()}
    except Exception:
        pref_map = {}

    data = [
        {
            "prefecture_id": str(pid),
            "prefecture_name": pref_map.get(str(pid), str(pid)),
            "weighted_visitors": float(vis or 0),
            "est_expenditure": float(exp or 0),
            "visit_rate_pct": float(rate or 0),
        }
        for pid, vis, exp, rate in rows
    ]
    return {"data": data}


@router.get("/dictionary")
def get_overview_dictionary() -> Dict[str, Any]:
    """A1/B1 メタデータを統合した変数辞書を返す。"""
    rows = _dictionary_rows()

    return {"items": rows, "total": len(rows)}


@router.get("/dictionary-stats")
def get_overview_dictionary_stats(
    source: str = "A1",
    max_variables: int = 8,
    top_n: int = 10,
) -> Dict[str, Any]:
    """辞書のカテゴリ定義を使って、カテゴリ変数の加重分布をまとめて返す。"""
    src = source.upper().strip()
    if src not in ("A1", "B1"):
        raise HTTPException(status_code=400, detail="source は A1 または B1 を指定してください。")

    parquet = A1_PARQUET if src == "A1" else B1_PARQUET
    _parquet_exists(parquet)

    con = get_connection()
    cols = _get_columns(con, parquet)
    weight_col = _pick_first(cols, ["WEIGHT", "WEIGHT_H"] if src == "A1" else ["WEIGHT_PH1_CALIB", "WEIGHT_F1", "WEIGHT"])
    if weight_col is None:
        raise HTTPException(status_code=404, detail=f"{src}に重み列（WEIGHT系）が見つかりません。")

    all_rows = _dictionary_rows()
    candidates = [
        r for r in all_rows
        if r.get("source") == src
        and isinstance(r.get("categories"), list)
        and len(r.get("categories", [])) > 0
        and str(r.get("variable", "")) in cols
    ]

    if not candidates:
        return {"source": src, "variables": []}

    # カテゴリ定義が豊富な順に可視化対象を選ぶ。
    candidates.sort(key=lambda r: len(r.get("categories", [])), reverse=True)
    picked = candidates[: max(1, min(max_variables, 20))]

    clean_exclude = ("", "-99", "999", "9999", "None", "nan", "NaN")
    result_vars: List[Dict[str, Any]] = []

    for row in picked:
        variable = str(row["variable"])
        vlabel = str(row.get("label", ""))
        ident = _quote_ident(variable)

        sql = f"""
        WITH base AS (
          SELECT
            CAST({ident} AS VARCHAR) AS code,
            SUM(COALESCE(TRY_CAST("{weight_col}" AS DOUBLE), 0)) AS w
          FROM read_parquet('{parquet}')
          WHERE CAST({ident} AS VARCHAR) IS NOT NULL
            AND CAST({ident} AS VARCHAR) NOT IN {clean_exclude}
          GROUP BY 1
        ), tot AS (
          SELECT SUM(w) AS w_total FROM base
        )
        SELECT
          code,
          w,
          CASE WHEN w_total > 0 THEN 100.0 * w / w_total ELSE 0 END AS share_pct
        FROM base, tot
        ORDER BY w DESC
        LIMIT {max(1, min(top_n, 25))}
        """

        rows = con.execute(sql).fetchall()
        cat_map = {
            str(c.get("code")): str(c.get("label"))
            for c in row.get("categories", [])
            if isinstance(c, dict)
        }
        points = [
            {
                "code": str(code),
                "label": cat_map.get(str(code), str(code)),
                "weighted_count": float(w or 0),
                "share_pct": float(p or 0),
            }
            for code, w, p in rows
        ]
        if points:
            result_vars.append(
                {
                    "variable": variable,
                    "label": vlabel,
                    "type": str(row.get("type", "不明")),
                    "category_count": len(row.get("categories", [])),
                    "points": points,
                }
            )

    return {"source": src, "variables": result_vars}
