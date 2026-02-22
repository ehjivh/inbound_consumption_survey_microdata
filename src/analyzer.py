"""
analyzer.py
===========
集計・フィルタリング・可視化用ロジック。
Streamlit アプリ (app.py) および単体スクリプトから呼び出す。
"""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.graph_objects import Figure

from preprocessor import SPENDING_COLS

# ── 費目表示順 ─────────────────────────────────────────────
SPENDING_ORDER = list(SPENDING_COLS.values())   # 宿泊費, 飲食費, …

# 泉州地域の都道府県フラグ列（大阪府 = D1_pref_27）
OSAKA_FLAG_COL = "D1_pref_27"


# ─────────────────────────────────────────────────────────────
# フィルタリング
# ─────────────────────────────────────────────────────────────

def filter_df(
    df: pd.DataFrame,
    survey_rounds: list[str] | None = None,
    nationalities: list[str] | None = None,
    kix_only: bool = False,
) -> pd.DataFrame:
    """
    サイドバーの選択条件で DataFrame を絞り込む。

    Parameters
    ----------
    df : pd.DataFrame
        前処理済み全データ。
    survey_rounds : list[str] | None
        「調査回」の選択値リスト（None or 空 → 全期間）。
    nationalities : list[str] | None
        「国籍･地域_c」の選択値リスト（None or 空 → 全国籍）。
    kix_only : bool
        True のとき関西空港利用者のみに絞る。

    Returns
    -------
    pd.DataFrame
        フィルタ済み DataFrame。
    """
    result = df.copy()

    if survey_rounds:
        if "調査回" in result.columns:
            result = result[result["調査回"].isin(survey_rounds)]

    if nationalities:
        nat_col = _find_nationality_col(result)
        if nat_col:
            result = result[result[nat_col].isin(nationalities)]

    if kix_only and "is_kix" in result.columns:
        result = result[result["is_kix"] == True]  # noqa: E712

    return result


def get_kix_visitors(df: pd.DataFrame) -> pd.DataFrame:
    """関西空港（KIX）利用者のみ抽出する。"""
    if "is_kix" in df.columns:
        return df[df["is_kix"] == True]   # noqa: E712
    # フォールバック：FS1 列で直接フィルタ
    if "FS1" in df.columns:
        return df[df["FS1"].astype(str).str.contains("KIX|関西", na=False, case=False)]
    return df.copy()


def get_senshu_visitors(df: pd.DataFrame) -> pd.DataFrame:
    """泉州地域訪問者のみ抽出する。"""
    if "visited_senshu" in df.columns:
        return df[df["visited_senshu"] == True]   # noqa: E712
    return df.iloc[0:0].copy()  # 空


def get_osaka_visitors(df: pd.DataFrame) -> pd.DataFrame:
    """大阪府訪問者のみ抽出する。"""
    if "visited_osaka" in df.columns:
        return df[df["visited_osaka"] == True]   # noqa: E712
    if OSAKA_FLAG_COL in df.columns:
        return df[pd.to_numeric(df[OSAKA_FLAG_COL], errors="coerce") == 1]
    return df.copy()


# ─────────────────────────────────────────────────────────────
# 消費構造分析
# ─────────────────────────────────────────────────────────────

def compute_spending_mean(df: pd.DataFrame, group_col: str | None = None) -> pd.DataFrame:
    """
    費目別の平均消費額を計算する。

    Parameters
    ----------
    df : pd.DataFrame
        フィルタ済みデータ。
    group_col : str | None
        集計のグループ列（例: '国籍･地域_c'）。None なら全体平均。

    Returns
    -------
    pd.DataFrame
        長形式（tidy）の DataFrame。カラム: [group_col, '費目', '平均消費額（円）']。
    """
    existing_spend = [c for c in SPENDING_COLS if c in df.columns]
    if not existing_spend:
        return pd.DataFrame(columns=["費目", "平均消費額（円）"])

    rename_map = {c: SPENDING_COLS[c] for c in existing_spend}

    if group_col and group_col in df.columns:
        agg = (
            df.groupby(group_col)[existing_spend]
            .mean(numeric_only=True)
            .reset_index()
            .rename(columns=rename_map)
        )
        long = agg.melt(id_vars=[group_col], var_name="費目", value_name="平均消費額（円）")
        long["費目"] = pd.Categorical(long["費目"], categories=SPENDING_ORDER, ordered=True)
        return long.dropna(subset=["平均消費額（円）"])
    else:
        means = df[existing_spend].mean(numeric_only=True).rename(rename_map)
        return pd.DataFrame({"費目": means.index, "平均消費額（円）": means.values})


def plot_spending_bar(
    df: pd.DataFrame,
    group_col: str | None = None,
    title: str = "費目別平均消費額（積み上げ）",
) -> Figure:
    """
    費目別の平均消費額の積み上げ棒グラフを Plotly で描画する。

    Parameters
    ----------
    df : pd.DataFrame
        フィルタ済み全データ（前処理済み）。
    group_col : str | None
        X 軸のグループ列。None の場合は全体を 1 本の棒で表示。
    title : str
        グラフタイトル。

    Returns
    -------
    plotly.graph_objects.Figure
    """
    spend_df = compute_spending_mean(df, group_col=group_col)
    if spend_df.empty:
        fig = go.Figure()
        fig.update_layout(title="消費額データがありません")
        return fig

    x_col = group_col if group_col and group_col in spend_df.columns else None

    if x_col:
        fig = px.bar(
            spend_df,
            x=x_col,
            y="平均消費額（円）",
            color="費目",
            category_orders={"費目": SPENDING_ORDER},
            barmode="stack",
            title=title,
            labels={"平均消費額（円）": "平均消費額（円/人）"},
            template="plotly_white",
        )
    else:
        fig = px.bar(
            spend_df,
            x="費目",
            y="平均消費額（円）",
            color="費目",
            category_orders={"費目": SPENDING_ORDER},
            title=title,
            labels={"平均消費額（円）": "平均消費額（円/人）"},
            template="plotly_white",
        )
        fig.update_layout(showlegend=False)

    fig.update_layout(
        xaxis_title=None,
        yaxis_tickformat=",",
        legend_title="費目",
        height=500,
    )
    return fig


# ─────────────────────────────────────────────────────────────
# 滞在泊数分析
# ─────────────────────────────────────────────────────────────

def plot_nights_distribution(
    df: pd.DataFrame,
    filter_kix: bool = True,
    filter_osaka: bool = True,
    title: str | None = None,
) -> Figure:
    """
    大阪府（特に泉州地域）での滞在泊数の分布をヒストグラムで描画する。

    Parameters
    ----------
    df : pd.DataFrame
        前処理済みデータ。
    filter_kix : bool
        True なら関西空港利用者のみに絞る。
    filter_osaka : bool
        True なら大阪府訪問者のみに絞る。
    title : str | None
        グラフタイトル（None で自動設定）。
    """
    target = df.copy()
    label_parts: list[str] = []

    if filter_kix:
        target = get_kix_visitors(target)
        label_parts.append("関西空港利用者")

    if filter_osaka:
        target = get_osaka_visitors(target)
        label_parts.append("大阪府訪問者")

    nights_col = "泊数"
    if nights_col not in target.columns or target[nights_col].dropna().empty:
        fig = go.Figure()
        fig.update_layout(title="滞在泊数データがありません（該当列: 泊数）")
        return fig

    auto_title = f"{'・'.join(label_parts) if label_parts else '全旅行者'}の滞在泊数分布"
    fig = px.histogram(
        target.dropna(subset=[nights_col]),
        x=nights_col,
        nbins=30,
        title=title or auto_title,
        labels={nights_col: "泊数"},
        template="plotly_white",
        color_discrete_sequence=["#2563EB"],
    )
    fig.update_layout(
        xaxis_title="泊数",
        yaxis_title="人数",
        bargap=0.05,
        height=450,
    )
    return fig


def plot_senshu_nights(df: pd.DataFrame) -> Figure:
    """泉州地域訪問者（KIX 経由）の滞在泊数分布。"""
    kix_df  = get_kix_visitors(df)
    sens_df = get_senshu_visitors(kix_df)

    nights_col = "泊数"
    if nights_col not in sens_df.columns or sens_df[nights_col].dropna().empty:
        fig = go.Figure()
        fig.update_layout(title="泉州訪問者の泊数データがありません")
        return fig

    fig = px.histogram(
        sens_df.dropna(subset=[nights_col]),
        x=nights_col,
        nbins=20,
        title="関西空港経由・泉州地域訪問者の滞在泊数分布",
        labels={nights_col: "泊数"},
        template="plotly_white",
        color_discrete_sequence=["#16A34A"],
    )
    fig.update_layout(
        xaxis_title="泊数",
        yaxis_title="人数",
        bargap=0.05,
        height=450,
    )
    return fig


# ─────────────────────────────────────────────────────────────
# サマリ統計
# ─────────────────────────────────────────────────────────────

def summary_stats(df: pd.DataFrame) -> dict[str, int | float]:
    """アプリのメトリクスカード用のサマリ統計を返す。"""
    stats: dict[str, int | float] = {
        "総サンプル数": len(df),
    }

    if "is_kix" in df.columns:
        stats["関西空港利用者数"] = int(df["is_kix"].sum())

    if "visited_osaka" in df.columns:
        stats["大阪府訪問者数"] = int(df["visited_osaka"].sum())

    if "visited_senshu" in df.columns:
        stats["泉州地域訪問者数"] = int(df["visited_senshu"].sum())

    if "総消費額" in df.columns:
        stats["平均総消費額（円）"] = int(df["総消費額"].mean(skipna=True))  # type: ignore[arg-type]

    return stats


# ─────────────────────────────────────────────────────────────
# 内部ヘルパー
# ─────────────────────────────────────────────────────────────

def _find_nationality_col(df: pd.DataFrame) -> str | None:
    """国籍列の名前を柔軟に探す。"""
    candidates = ["国籍･地域_c", "国籍・地域_c", "国籍_c"]
    for c in candidates:
        if c in df.columns:
            return c
    return None


def get_nationality_options(df: pd.DataFrame) -> list[str]:
    """サイドバー国籍マルチセレクト用の選択肢を返す（NaN 除外・ソート済み）。"""
    col = _find_nationality_col(df)
    if not col:
        return []
    vals = df[col].dropna().unique().tolist()
    return sorted(str(v) for v in vals)
