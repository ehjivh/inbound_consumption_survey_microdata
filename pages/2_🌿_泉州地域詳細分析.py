"""
pages/2_🌿_泉州地域詳細分析.py
================================
泉州地域訪問者に焦点を当てた詳細分析ページ。
- 旅行者属性（国籍・年齢・性別・目的・同行者・リピーター）
- 消費詳細（費目別・他地域比較）
- 旅程分析（どこから来て、どこへ行くか）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

SRC_DIR = Path(__file__).parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from analyzer import (
    get_kix_visitors,
    get_senshu_visitors,
    get_osaka_visitors,
    get_nationality_options,
    filter_df,
    # 消費
    plot_senshu_spending_vs_osaka,
    compute_spending_summary_table,
    plot_senshu_nights,
    # 属性
    plot_senshu_attr_nationality,
    plot_senshu_attr_age_gender,
    plot_senshu_attr_purpose,
    plot_senshu_attr_companion,
    plot_senshu_attr_repeat,
    # 旅程
    plot_senshu_before_after,
    plot_senshu_exit_port,
    plot_senshu_visit_timing,
    # 訪問先・出発地
    plot_senshu_destinations_by_pref,
    plot_senshu_destinations_top_cities,
    plot_senshu_origin_countries,
    plot_senshu_origin_countries_bar,
)
from preprocessor import InboundDataProcessor

st.set_page_config(
    page_title="泉州地域 詳細分析 | インバウンド消費ダッシュボード",
    page_icon="🌿",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ─────────────────────────────────────────────────────────────
# データ読み込み
# ─────────────────────────────────────────────────────────────

@st.cache_data(show_spinner="データを読み込み中…")
def _load_data() -> pd.DataFrame:
    proc = InboundDataProcessor()
    return proc.load_and_process()


@st.cache_data(show_spinner=False)
def _load_places() -> dict:
    p = Path(__file__).parent.parent / "data" / "metadata" / "places.json"
    if p.exists():
        with p.open(encoding="utf-8") as f:
            return json.load(f)
    return {}


# ─────────────────────────────────────────────────────────────
# メイン
# ─────────────────────────────────────────────────────────────

def main() -> None:
    st.title("🌿 泉州地域訪問者 詳細分析")
    st.caption(
        "関西空港（KIX）を利用し、**泉州エリア（堺市・岸和田市等）を実際に訪問・滞在**した旅行者に"
        "焦点を当てた分析ページです。"
        "  →  [定義の詳細は「定義・解説」ページを参照](1_📖_定義・解説)"
    )

    # データ読み込み
    df_all: pd.DataFrame
    places: dict
    try:
        df_all   = _load_data()
        places   = _load_places()
    except FileNotFoundError as e:
        st.error(f"データが見つかりません: {e}")
        st.stop()
        return  # type-checker hint

    # ── サイドバー ────────────────────────────────────────────
    st.sidebar.header("🔧 フィルタ設定")

    survey_options: list[str] = []
    if "調査回" in df_all.columns:
        survey_options = sorted(df_all["調査回"].dropna().unique().tolist())
    selected_rounds = st.sidebar.multiselect(
        "📅 調査回",
        options=survey_options,
        default=survey_options,
        key="senshu_selected_rounds",
    )

    nat_options = get_nationality_options(df_all)
    selected_nat = st.sidebar.multiselect(
        "🌏 国籍",
        options=nat_options,
        default=[],
        placeholder="全国籍（未選択 = 全て）",
        key="senshu_selected_nat",
    )

    st.sidebar.divider()
    with st.sidebar.expander("💾 データ再処理"):
        if st.button("キャッシュを削除して再処理"):
            _load_data.clear()
            InboundDataProcessor().load_and_process(force=True)
            st.rerun()

    # フィルタ適用
    df = filter_df(
        df_all,
        survey_rounds=selected_rounds if selected_rounds else None,
        nationalities=selected_nat if selected_nat else None,
    )

    # 泉州地域訪問者を抽出
    senshu_df = get_senshu_visitors(get_kix_visitors(df))

    # ── サマリ指標 ─────────────────────────────────────────
    n_all     = len(df)
    n_kix     = int(df["is_kix"].sum())      if "is_kix"         in df.columns else "—"
    n_osaka   = int(df["visited_osaka"].sum()) if "visited_osaka"  in df.columns else "—"
    n_senshu  = len(senshu_df)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("総サンプル数",       f"{n_all:,}")
    c2.metric("KIX利用者",          f"{n_kix:,}")
    c3.metric("大阪府訪問者",        f"{n_osaka:,}")
    c4.metric("🌿 泉州地域訪問者",   f"{n_senshu:,}", help="泉州エリア（市町村・観光スポット）に立ち寄り・宿泊した旅行者")

    if n_senshu == 0:
        st.warning(
            "泉州地域訪問者が見つかりません。  \n"
            "`data/raw/` に個票 CSV を配置し、キャッシュを削除して再処理してください。"
        )
        st.stop()

    st.divider()

    # ════════════════════════════════════════════════════════
    # セクション 1: 旅行者の属性
    # ════════════════════════════════════════════════════════
    st.header("👤 旅行者の属性", divider="green")
    st.caption(f"泉州地域訪問者（N = {n_senshu:,}）の属性をKIX利用者全体と比較します。")

    attr_tabs = st.tabs([
        "🌏 国籍・地域",
        "👥 性別・年齢",
        "🎯 来訪目的",
        "🧳 同行者",
        "🔁 リピーター",
    ])

    with attr_tabs[0]:
        fig_nat = plot_senshu_attr_nationality(df)
        st.plotly_chart(fig_nat, use_container_width=True)

        col_a, col_b = st.columns(2)
        with col_a:
            st.markdown("**棒グラフ（人数）**")
            fig_nat_bar = plot_senshu_origin_countries_bar(df)
            st.plotly_chart(fig_nat_bar, use_container_width=True)
        with col_b:
            st.markdown("**円グラフ（構成比）**")
            fig_nat_pie = plot_senshu_origin_countries(df)
            st.plotly_chart(fig_nat_pie, use_container_width=True)

    with attr_tabs[1]:
        fig_age = plot_senshu_attr_age_gender(df)
        st.plotly_chart(fig_age, use_container_width=True)

    with attr_tabs[2]:
        fig_purpose = plot_senshu_attr_purpose(df)
        st.plotly_chart(fig_purpose, use_container_width=True)

    with attr_tabs[3]:
        companion_col, _ = st.columns([1, 1])
        with companion_col:
            fig_companion = plot_senshu_attr_companion(df)
            st.plotly_chart(fig_companion, use_container_width=True)

    with attr_tabs[4]:
        fig_repeat = plot_senshu_attr_repeat(df)
        st.plotly_chart(fig_repeat, use_container_width=True)

    st.divider()

    # ════════════════════════════════════════════════════════
    # セクション 2: 消費詳細
    # ════════════════════════════════════════════════════════
    st.header("💰 消費の詳細", divider="green")
    st.caption(
        "泉州地域訪問者の消費パターンを、**大阪府訪問者（泉州除く）**および"
        "**KIX利用者全体**と比較します。"
    )

    # サマリテーブル
    summary_tbl = compute_spending_summary_table(df)
    if not summary_tbl.empty:
        st.dataframe(
            summary_tbl.style.format({
                col: "{:,.0f}" for col in summary_tbl.columns
                if col not in ("区分",)
            }).highlight_max(
                subset=[c for c in summary_tbl.columns if c not in ("区分", "N")],
                color="#d1fae5",
            ),
            use_container_width=True,
            hide_index=True,
        )

    spend_tabs = st.tabs(["📊 費目別比較（棒グラフ）", "🌃 滞在泊数分布"])

    with spend_tabs[0]:
        fig_spend_cmp = plot_senshu_spending_vs_osaka(df)
        st.plotly_chart(fig_spend_cmp, use_container_width=True)

    with spend_tabs[1]:
        fig_nights = plot_senshu_nights(df)
        st.plotly_chart(fig_nights, use_container_width=True)
        n_nights = senshu_df["泊数"].dropna() if "泊数" in senshu_df.columns else pd.Series(dtype=float)
        if not n_nights.empty:
            c_med, c_avg, c_max = st.columns(3)
            c_med.metric("泊数 中央値", f"{n_nights.median():.1f} 泊")
            c_avg.metric("泊数 平均",    f"{n_nights.mean():.1f} 泊")
            c_max.metric("泊数 最大",    f"{int(n_nights.max())} 泊")

    st.divider()

    # ════════════════════════════════════════════════════════
    # セクション 3: 訪問先（どこへ行ったか）
    # ════════════════════════════════════════════════════════
    st.header("🗾 訪問先（どこへ行ったか）", divider="green")
    st.caption(
        "泉州地域訪問者が旅程全体で訪問した都道府県・都市を集計します。"
        "大阪府（泉州）は緑でハイライトされています。"
    )

    dest_tabs = st.tabs(["🏯 都道府県別", "🏙️ 都市・スポット別"])

    with dest_tabs[0]:
        top_pref = st.slider("表示都道府県数", 5, 47, 20, key="s_pref_2")
        fig_spref = plot_senshu_destinations_by_pref(df, top_n=top_pref)
        st.plotly_chart(fig_spref, use_container_width=True)
        st.caption("※ 大阪府は泉州の定義上必ず含まれます。他都道府県との組み合わせパターンを確認できます。")

    with dest_tabs[1]:
        top_city = st.slider("表示都市・スポット数", 5, 50, 20, key="s_city_2")
        fig_scity = plot_senshu_destinations_top_cities(df, places_data=places, top_n=top_city)
        st.plotly_chart(fig_scity, use_container_width=True)

    st.divider()

    # ════════════════════════════════════════════════════════
    # セクション 4: 旅程分析（前後の行動）
    # ════════════════════════════════════════════════════════
    st.header("🗺️ 旅程分析（次にどこへ行くか・その後どうするか）", divider="green")
    st.caption(
        "泉州地域の**直前・直後**に訪れた場所と、旅程全体での泉州訪問タイミング、"
        "帰国出発港を分析します。"
    )

    itin_tabs = st.tabs([
        "⬅️ 泉州訪問の直前",
        "➡️ 泉州訪問の直後",
        "⏰ 旅程上のタイミング",
        "✈️ 帰国出発港",
    ])

    with itin_tabs[0]:
        top_before = st.slider("表示件数", 5, 30, 15, key="before_n")
        fig_before = plot_senshu_before_after(df, direction="before", places_data=places, top_n=top_before)
        st.plotly_chart(fig_before, use_container_width=True)
        st.caption("旅程の順番（D1_*_code列）で、泉州地域コードの直前に記録された訪問地を集計しています。")

    with itin_tabs[1]:
        top_after = st.slider("表示件数", 5, 30, 15, key="after_n")
        fig_after = plot_senshu_before_after(df, direction="after", places_data=places, top_n=top_after)
        st.plotly_chart(fig_after, use_container_width=True)
        st.caption("旅程の順番（D1_*_code列）で、泉州地域コードの直後に記録された訪問地を集計しています。")

    with itin_tabs[2]:
        fig_timing = plot_senshu_visit_timing(df)
        st.plotly_chart(fig_timing, use_container_width=True)
        st.caption(
            "旅程全体を0〜100%として、泉州を何%の段階で訪問しているかを示します。"
            "0%に近いほど旅程の最初、100%に近いほど最後に訪問しています。"
        )

    with itin_tabs[3]:
        exit_col, _ = st.columns([1, 1])
        with exit_col:
            fig_exit = plot_senshu_exit_port(df)
            st.plotly_chart(fig_exit, use_container_width=True)
        st.caption(
            "調査港（FS1）は出国時の港を示します。KIX 以外の港からの帰国は、"
            "泉州訪問後に他地域へ移動した可能性を示します。"
        )

    st.divider()

    # ── フィルタ後データプレビュー ─────────────────────────────
    with st.expander("📋 泉州地域訪問者のデータを確認する"):
        st.dataframe(senshu_df.head(500), use_container_width=True)
        st.caption(f"表示: 先頭 500 行 / 泉州地域訪問者 全 {n_senshu:,} 行")


main()
