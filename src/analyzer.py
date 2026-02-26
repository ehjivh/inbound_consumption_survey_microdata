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

# ── 都道府県 ID → 名称マッピング ────────────────────────────
PREF_NAMES: dict[int, str] = {
    1: "北海道", 2: "青森", 3: "岩手", 4: "宮城", 5: "秋田",
    6: "山形", 7: "福島", 8: "茨城", 9: "栃木", 10: "群馬",
    11: "埼玉", 12: "千葉", 13: "東京", 14: "神奈川", 15: "新潟",
    16: "富山", 17: "石川", 18: "福井", 19: "山梨", 20: "長野",
    21: "岐阜", 22: "静岡", 23: "愛知", 24: "三重", 25: "滋賀",
    26: "京都", 27: "大阪", 28: "兵庫", 29: "奈良", 30: "和歌山",
    31: "鳥取", 32: "島根", 33: "岡山", 34: "広島", 35: "山口",
    36: "徳島", 37: "香川", 38: "愛媛", 39: "高知", 40: "福岡",
    41: "佐賀", 42: "長崎", 43: "熊本", 44: "大分", 45: "宮崎",
    46: "鹿児島", 47: "沖縄",
}

# ── 地域グループ（比較用ラベル） ────────────────────────────
REGION_LABELS = {
    "senshu": "泉州地域訪問者",
    "osaka":  "大阪府訪問者（泉州除く）",
    "kix":    "KIX利用者全体",
}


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


# ─────────────────────────────────────────────────────────────
# 地域比較分析（泉州 vs 大阪 vs KIX全体）
# ─────────────────────────────────────────────────────────────

def _build_region_segments(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """
    泉州 / 大阪（泉州除く） / KIX全体 の 3 セグメントを返す。
    """
    kix_df    = get_kix_visitors(df)
    senshu_df = get_senshu_visitors(kix_df)

    # 大阪府訪問者のうち泉州を除く
    osaka_all = get_osaka_visitors(kix_df)
    if "visited_senshu" in osaka_all.columns:
        osaka_only = osaka_all[~osaka_all["visited_senshu"].fillna(False)]
    else:
        osaka_only = osaka_all

    return {
        "泉州地域訪問者":       senshu_df,
        "大阪府訪問者（泉州除く）": osaka_only,
        "KIX利用者全体":         kix_df,
    }


def plot_region_comparison_spending(df: pd.DataFrame) -> Figure:
    """
    泉州地域 / 大阪府（泉州除く）/ KIX全体 の費目別平均消費額を
    グループ棒グラフで比較する。
    """
    segments = _build_region_segments(df)
    existing_spend = [c for c in SPENDING_COLS if c in df.columns]
    if not existing_spend:
        fig = go.Figure()
        fig.update_layout(title="消費額データがありません")
        return fig

    rows: list[dict] = []
    for label, seg_df in segments.items():
        if seg_df.empty:
            continue
        means = seg_df[existing_spend].mean(numeric_only=True)
        for col, val in means.items():
            rows.append({
                "地域区分": label,
                "費目": SPENDING_COLS[col],
                "平均消費額（円）": val,
            })

    if not rows:
        fig = go.Figure()
        fig.update_layout(title="対象データがありません")
        return fig

    plot_df = pd.DataFrame(rows)
    plot_df["費目"] = pd.Categorical(plot_df["費目"], categories=SPENDING_ORDER, ordered=True)

    fig = px.bar(
        plot_df,
        x="費目",
        y="平均消費額（円）",
        color="地域区分",
        barmode="group",
        category_orders={"費目": SPENDING_ORDER},
        title="地域別 費目別平均消費額比較（泉州 vs 大阪 vs KIX全体）",
        labels={"平均消費額（円）": "平均消費額（円/人）"},
        template="plotly_white",
        color_discrete_sequence=["#16A34A", "#2563EB", "#DC2626"],
    )
    fig.update_layout(
        xaxis_title=None,
        yaxis_tickformat=",",
        legend_title="地域区分",
        height=500,
    )

    # 全体の合計を注釈
    for label, seg_df in segments.items():
        if seg_df.empty:
            continue
        total = seg_df[existing_spend].sum(axis=1, min_count=1).mean()
        if not pd.isna(total):
            fig.add_annotation(
                text=f"{label}：平均合計 {total:,.0f} 円",
                xref="paper", yref="paper",
                x=0, y=-0.15 - list(segments.keys()).index(label) * 0.07,
                showarrow=False, font=dict(size=11),
                align="left",
            )
    return fig


def plot_region_comparison_nights(df: pd.DataFrame) -> Figure:
    """
    泉州地域 / 大阪府（泉州除く）/ KIX全体 の滞在泊数分布を
    重ねヒストグラムで比較する。
    """
    segments = _build_region_segments(df)
    nights_col = "泊数"

    traces: list[go.Trace] = []
    colors = ["#16A34A", "#2563EB", "#DC2626"]
    for (label, seg_df), color in zip(segments.items(), colors):
        data = seg_df[nights_col].dropna() if nights_col in seg_df.columns else pd.Series(dtype=float)
        traces.append(go.Histogram(
            x=data,
            name=label,
            nbinsx=30,
            opacity=0.7,
            marker_color=color,
        ))

    fig = go.Figure(data=traces)
    fig.update_layout(
        barmode="overlay",
        title="地域別 滞在泊数分布比較（泉州 vs 大阪 vs KIX全体）",
        xaxis_title="泊数",
        yaxis_title="人数",
        template="plotly_white",
        legend_title="地域区分",
        height=450,
        bargap=0.05,
    )
    return fig


def plot_region_comparison_stats(df: pd.DataFrame) -> pd.DataFrame:
    """
    泉州 / 大阪（泉州除く）/ KIX全体 の基本統計を DataFrame で返す。
    表示用。
    """
    segments = _build_region_segments(df)
    existing_spend = [c for c in SPENDING_COLS if c in df.columns]
    rows: list[dict] = []
    for label, seg_df in segments.items():
        total_col = seg_df[existing_spend].sum(axis=1, min_count=1) if existing_spend else pd.Series(dtype=float)
        nights_col = seg_df["泊数"] if "泊数" in seg_df.columns else pd.Series(dtype=float)
        rows.append({
            "地域区分": label,
            "サンプル数": len(seg_df),
            "平均合計消費額（円）": f"{total_col.mean():,.0f}" if not total_col.empty else "—",
            "中央値泊数": f"{nights_col.median():.1f}" if not nights_col.empty and not nights_col.dropna().empty else "—",
            "平均泊数": f"{nights_col.mean():.1f}" if not nights_col.empty and not nights_col.dropna().empty else "—",
        })
    return pd.DataFrame(rows)


# ─────────────────────────────────────────────────────────────
# KIX利用者の訪問先（どこへ行ったか）
# ─────────────────────────────────────────────────────────────

def plot_destinations_by_pref(df: pd.DataFrame, top_n: int = 20) -> Figure:
    """
    KIX 利用者が訪問した都道府県の訪問ユニーク人数をランキング棒グラフで表示。
    D1_pref_{id} 列（各都道府県フラグ）を集計する。
    """
    kix_df = get_kix_visitors(df)
    if kix_df.empty:
        fig = go.Figure()
        fig.update_layout(title="KIX 利用者データがありません")
        return fig

    counts: list[dict] = []
    for pref_id, pref_name in PREF_NAMES.items():
        col = f"D1_pref_{pref_id}"
        if col in kix_df.columns:
            n = int((pd.to_numeric(kix_df[col], errors="coerce") == 1).sum())
            counts.append({"都道府県": pref_name, "訪問者数": n})

    if not counts:
        fig = go.Figure()
        fig.update_layout(title="訪問地データ（D1_pref_*）が見つかりません")
        return fig

    pref_df = (
        pd.DataFrame(counts)
        .query("訪問者数 > 0")
        .sort_values("訪問者数", ascending=False)
        .head(top_n)
    )

    if pref_df.empty:
        fig = go.Figure()
        fig.update_layout(title="訪問者データがありません")
        return fig

    # 泉州地域の都道府県（大阪府）をハイライト
    pref_df["色"] = pref_df["都道府県"].apply(
        lambda x: "泉州（大阪府）" if x == "大阪" else "その他都道府県"
    )

    fig = px.bar(
        pref_df,
        x="訪問者数",
        y="都道府県",
        orientation="h",
        color="色",
        color_discrete_map={"泉州（大阪府）": "#16A34A", "その他都道府県": "#2563EB"},
        title=f"KIX利用者の都道府県別訪問分布（上位 {top_n} 都道府県）",
        labels={"訪問者数": "訪問ユニーク人数"},
        template="plotly_white",
    )
    fig.update_layout(
        yaxis={"categoryorder": "total ascending"},
        xaxis_tickformat=",",
        legend_title="地域",
        height=max(400, top_n * 22),
    )
    return fig


def plot_destinations_top_cities(
    df: pd.DataFrame,
    places_data: dict | None = None,
    top_n: int = 20,
) -> Figure:
    """
    KIX 利用者の訪問都市ランキングを棒グラフで表示。
    D1_*_code 列の値を places_data（places.json）でラベル変換して集計する。
    """
    from preprocessor import D1_CODE_COLS

    kix_df = get_kix_visitors(df)
    if kix_df.empty:
        fig = go.Figure()
        fig.update_layout(title="KIX 利用者データがありません")
        return fig

    existing_code_cols = [c for c in D1_CODE_COLS if c in kix_df.columns]
    if not existing_code_cols:
        fig = go.Figure()
        fig.update_layout(title="訪問地コード列（D1_*_code）が見つかりません")
        return fig

    # 全行の訪問地コードを縦に積む（1人が複数箇所訪問）
    all_codes = pd.concat(
        [kix_df[col].dropna().astype(str).str.strip() for col in existing_code_cols],
        ignore_index=True,
    )
    all_codes = all_codes[all_codes.str.len() > 0]

    # places.json でラベル変換
    if places_data:
        all_labels = all_codes.map(lambda c: places_data.get(c, {}).get("name", c))
    else:
        all_labels = all_codes

    city_counts = (
        all_labels.value_counts()
        .head(top_n)
        .reset_index()
    )
    city_counts.columns = ["都市・スポット", "訪問回数（延べ）"]

    # 泉州地域スポットをハイライト
    SENSHU_NAMES = {
        "堺", "堺市", "岸和田", "岸和田市", "泉大津", "泉大津市",
        "貝塚", "貝塚市", "泉佐野", "泉佐野市", "和泉", "和泉市",
        "高石", "高石市", "泉南", "泉南市", "阪南", "阪南市",
        "忠岡", "熊取", "田尻", "岬", "りんくうタウン", "堺泉北港", "関西空港",
    }
    city_counts["色"] = city_counts["都市・スポット"].apply(
        lambda x: "泉州エリア" if any(s in x for s in SENSHU_NAMES) else "その他"
    )

    fig = px.bar(
        city_counts,
        x="訪問回数（延べ）",
        y="都市・スポット",
        orientation="h",
        color="色",
        color_discrete_map={"泉州エリア": "#16A34A", "その他": "#2563EB"},
        title=f"KIX利用者の訪問都市・スポットランキング（上位 {top_n}）",
        template="plotly_white",
    )
    fig.update_layout(
        yaxis={"categoryorder": "total ascending"},
        xaxis_tickformat=",",
        legend_title="エリア区分",
        height=max(400, top_n * 22),
    )
    return fig


# ─────────────────────────────────────────────────────────────
# KIX利用者の出発地（どこから来たか）
# ─────────────────────────────────────────────────────────────

def plot_origin_countries(df: pd.DataFrame, top_n: int = 21) -> Figure:
    """
    KIX 利用者の国籍別人数を水平棒グラフで表示。
    「どこから来たか」を示す。
    """
    kix_df = get_kix_visitors(df)
    nat_col = _find_nationality_col(kix_df)

    if nat_col is None or kix_df.empty:
        fig = go.Figure()
        fig.update_layout(title="国籍データがありません (国籍･地域_c 列が必要)")
        return fig

    nat_counts = (
        kix_df[nat_col]
        .dropna()
        .value_counts()
        .head(top_n)
        .reset_index()
    )
    nat_counts.columns = ["国籍・地域", "人数"]

    fig = px.bar(
        nat_counts,
        x="人数",
        y="国籍・地域",
        orientation="h",
        color="人数",
        color_continuous_scale="Blues",
        title=f"KIX利用者の出発国・地域別人数（上位 {top_n}）",
        template="plotly_white",
    )
    fig.update_layout(
        yaxis={"categoryorder": "total ascending"},
        xaxis_tickformat=",",
        coloraxis_showscale=False,
        height=max(400, top_n * 22),
    )
    return fig


def plot_origin_countries_pie(df: pd.DataFrame, top_n: int = 10) -> Figure:
    """
    KIX 利用者の国籍別構成比円グラフ。上位 top_n 以外は「その他」にまとめる。
    """
    kix_df = get_kix_visitors(df)
    nat_col = _find_nationality_col(kix_df)

    if nat_col is None or kix_df.empty:
        fig = go.Figure()
        fig.update_layout(title="国籍データがありません")
        return fig

    nat_counts = kix_df[nat_col].dropna().value_counts()
    top = nat_counts.head(top_n)
    other_n = nat_counts.iloc[top_n:].sum() if len(nat_counts) > top_n else 0
    if other_n > 0:
        top["その他"] = other_n

    fig = px.pie(
        names=top.index,
        values=top.values,
        title=f"KIX利用者の国籍・地域別構成比（上位 {top_n}）",
        template="plotly_white",
        hole=0.35,
    )
    fig.update_traces(textposition="inside", textinfo="percent+label")
    fig.update_layout(
        legend_title="国籍・地域",
        height=480,
    )
    return fig


def plot_senshu_origin_countries(df: pd.DataFrame) -> Figure:
    """
    泉州地域訪問者（KIX経由）の国籍別構成比円グラフ。
    全KIX利用者との比較用。
    """
    kix_df    = get_kix_visitors(df)
    senshu_df = get_senshu_visitors(kix_df)
    nat_col   = _find_nationality_col(senshu_df)

    if nat_col is None or senshu_df.empty:
        fig = go.Figure()
        fig.update_layout(title="泉州訪問者の国籍データがありません")
        return fig

    nat_counts = senshu_df[nat_col].dropna().value_counts().head(10)
    other_n = senshu_df[nat_col].dropna().value_counts().iloc[10:].sum()
    if other_n > 0:
        nat_counts["その他"] = other_n

    fig = px.pie(
        names=nat_counts.index,
        values=nat_counts.values,
        title="泉州地域訪問者（KIX経由）の国籍・地域別構成比",
        template="plotly_white",
        hole=0.35,
        color_discrete_sequence=px.colors.qualitative.Set2,
    )
    fig.update_traces(textposition="inside", textinfo="percent+label")
    fig.update_layout(

        legend_title="国籍・地域",
        height=480,
    )
    return fig
