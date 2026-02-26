"""
app.py
======
インバウンド消費動向調査 可視化ダッシュボード（Streamlit）

起動方法::

    streamlit run app.py

前提: data/raw/ に個票 CSV、data/metadata/ に JSON メタデータが存在すること。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

# src/ を Python パスに追加
SRC_DIR = Path(__file__).parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from analyzer import (
    filter_df,
    get_nationality_options,
    get_segment_counts,
    plot_nights_distribution,
    plot_senshu_nights,
    plot_spending_bar,
    summary_stats,
    # ── 比較分析 ──
    plot_region_comparison_spending,
    plot_region_comparison_nights,
    plot_region_comparison_stats,
    # ── KIX利用者 訪問先・出発地 ──
    plot_destinations_by_pref,
    plot_destinations_top_cities,
    plot_origin_countries,
    plot_origin_countries_pie,
    # ── 泉州地域訪問者 訪問先・出発地 ──
    plot_senshu_destinations_by_pref,
    plot_senshu_destinations_top_cities,
    plot_senshu_origin_countries,
    plot_senshu_origin_countries_bar,
)
from preprocessor import InboundDataProcessor

# ─────────────────────────────────────────────────────────────
# ページ設定
# ─────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="インバウンド消費動向ダッシュボード",
    page_icon="✈️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─────────────────────────────────────────────────────────────
# データ読み込み（@st.cache_data でキャッシュ）
# ─────────────────────────────────────────────────────────────

@st.cache_data(show_spinner="データを読み込み中…")
def load_data() -> pd.DataFrame:
    """前処理済み DataFrame をキャッシュ付きで返す。"""
    proc = InboundDataProcessor()
    return proc.load_and_process()


@st.cache_data(show_spinner=False)
def load_places() -> dict:
    """places.json を読み込んでキャッシュする。"""
    import json
    places_path = Path(__file__).parent / "data" / "metadata" / "places.json"
    if places_path.exists():
        with places_path.open(encoding="utf-8") as f:
            raw = json.load(f)
        # コード → name のフラット辞書に変換
        return {k: v for k, v in raw.items()}
    return {}


# ─────────────────────────────────────────────────────────────
# アプリ本体
# ─────────────────────────────────────────────────────────────

def main() -> None:
    # ── タイトル ──────────────────────────────────────────────
    st.title("✈️ インバウンド消費動向ダッシュボード")
    st.caption(
        "出典：訪日外国人消費動向調査 個票データ　|　"
        "分析対象：関西空港（KIX）・大阪府・泉州地域　|　"
        "[📖 定義・解説はこちら](1_📖_定義・解説)"
    )

    # ── データ読み込み ────────────────────────────────────────
    try:
        df_all = load_data()
        places_data = load_places()
    except FileNotFoundError as e:
        st.error(
            f"**データが見つかりません。**\n\n{e}\n\n"
            "`data/raw/` に個票 CSV ファイルを配置してから再起動してください。"
        )
        _show_setup_guide()
        st.stop()

    # ── サイドバー：フィルタ ──────────────────────────────────
    st.sidebar.header("フィルタ設定")

    # 調査回
    survey_round_options: list[str] = []
    if "調査回" in df_all.columns:
        survey_round_options = sorted(df_all["調査回"].dropna().unique().tolist())
    selected_rounds = st.sidebar.multiselect(
        "📅 調査回",
        options=survey_round_options,
        default=survey_round_options,
        help="分析対象の調査期間を選択してください。",
    )

    # 国籍
    nationality_options = get_nationality_options(df_all)
    selected_nationalities = st.sidebar.multiselect(
        "🌏 国籍",
        options=nationality_options,
        default=[],
        placeholder="全国籍（未選択 = 全て）",
        help="特定の国籍に絞る場合に選択してください。空の場合は全国籍が対象です。",
    )

    # 関西空港利用有無
    kix_filter = st.sidebar.radio(
        "✈️ 関西空港（FS1）",
        options=["全利用者", "関西空港のみ"],
        index=0,
        horizontal=True,
    )
    kix_only = kix_filter == "関西空港のみ"

    st.sidebar.divider()

    # グループ軸（棒グラフ用）
    group_options = {
        "集計なし（全体平均）": None,
        "国籍別": _find_nat_col(df_all),
        "調査回別": "調査回",
    }
    group_label = st.sidebar.selectbox("📊 消費グラフのグループ軸", options=list(group_options.keys()))
    group_col: str | None = group_options[group_label]

    st.sidebar.divider()
    with st.sidebar.expander("💾 データを再処理"):
        if st.button("キャッシュを削除して再処理"):
            load_data.clear()
            proc = InboundDataProcessor()
            proc.load_and_process(force=True)
            st.rerun()

    # ── フィルタ適用 ─────────────────────────────────────────
    df = filter_df(
        df_all,
        survey_rounds=selected_rounds if selected_rounds else None,
        nationalities=selected_nationalities if selected_nationalities else None,
        kix_only=kix_only,
    )

    # ── メトリクスカード（定義統一後） ──────────────────────────
    seg_counts = get_segment_counts(df)
    mc1, mc2, mc3, mc4 = st.columns(4)
    mc1.metric("総サンプル数",        f"{seg_counts['全サンプル']:,}")
    mc2.metric("✈️ KIX利用者",         f"{seg_counts['KIX利用者']:,}")
    mc3.metric("🏙️ 大阪府訪問者",      f"{seg_counts['大阪府訪問者']:,}",
               help="定義: KIX利用者 または 大阪府訪問・滞在（D1_pref_27=1）")
    mc4.metric("🌿 泉州地域訪問者",    f"{seg_counts['泉州地域訪問者']:,}",
               help="定義: KIX通過のみを除き、泉州エリア（市町村・観光スポット）へ実際に立ち寄った旅行者")

    st.divider()

    # ── グラフ 1：費目別平均消費額（積み上げ棒グラフ）──────────
    st.subheader("📊 費目別 平均消費額（積み上げ棒グラフ）")
    _render_info(df, "消費額集計対象")

    fig_spend = plot_spending_bar(df, group_col=group_col)
    st.plotly_chart(fig_spend, use_container_width=True)

    with st.expander("費目の説明"):
        st.markdown(
            """
| 費目 | 変数 | 内容 |
|------|------|------|
| 宿泊費 | F_a | ホテル・旅館等の宿泊費 |
| 飲食費 | F_b | レストラン・カフェ等の飲食代 |
| 交通費 | F_c | 鉄道・バス・タクシー・航空等 |
| 娯楽等サービス費 | F_d | テーマパーク・観光施設・ツアー等 |
| 買物代 | F_e | 土産・衣料・電気製品等 |
| その他 | F_f | 上記以外の支出 |
"""
        )

    st.divider()

    # ── グラフ 2：大阪府・泉州地域での滞在泊数分布 ─────────────
    st.subheader("🌃 大阪府・泉州地域での滞在泊数分布")

    tab1, tab2 = st.tabs([
        "🏙️ 大阪府訪問者（KIX利用者 OR 大阪府訪問・滞在）",
        "🌿 泉州地域訪問者（KIX通過のみ除外・泉州エリア立ち寄り）",
    ])

    with tab1:
        fig_osaka = plot_nights_distribution(
            df,
            filter_kix=False,
            filter_osaka=True,
            title="大阪府訪問者の滞在泊数分布（定義: KIX利用 OR 大阪府訪問・滞在）",
        )
        st.plotly_chart(fig_osaka, use_container_width=True)
        n_osaka = int(df["visited_osaka"].sum()) if "visited_osaka" in df.columns else "不明"
        st.caption(f"対象: 大阪府訪問者（KIX利用者を含む）  N = {n_osaka:,}")

    with tab2:
        fig_senshu = plot_senshu_nights(df)
        st.plotly_chart(fig_senshu, use_container_width=True)
        n_senshu = int(df["visited_senshu"].sum()) if "visited_senshu" in df.columns else "不明"
        st.caption(
            f"泉州地域（定義: 堺市・岸和田市・泉大津市・貝塚市・泉佐野市・和泉市・"
            f"泉南市等に立ち寄り・宿泊、関西空港のみ除外）  N = {n_senshu:,}"
        )

    st.divider()

    # ── グラフ 3：泉州地域 vs 大阪府 vs KIX全体 比較 ───────────
    st.subheader("🔍 地域別比較分析（泉州地域 / 大阪府（泉州除く） / KIX全体）")
    st.caption(
        "**大阪府訪問者** = KIX利用者 + 大阪府訪問・滞在者  |  "
        "**泉州地域訪問者** = 泉州エリア（市町村・観光スポット）に立ち寄り・宿泊  |  "
        "**大阪府（泉州除く）** = 大阪府訪問者から泉州地域訪問者を除いたグループ"
    )

    # サマリ統計テーブル
    region_stats_df = plot_region_comparison_stats(df)
    st.dataframe(region_stats_df, use_container_width=True, hide_index=True)

    cmp_tab1, cmp_tab2 = st.tabs(["💰 費目別消費額比較", "🌃 滞在泊数分布比較"])

    with cmp_tab1:
        fig_cmp_spend = plot_region_comparison_spending(df)
        st.plotly_chart(fig_cmp_spend, use_container_width=True)

    with cmp_tab2:
        fig_cmp_nights = plot_region_comparison_nights(df)
        st.plotly_chart(fig_cmp_nights, use_container_width=True)

    st.divider()

    # ── グラフ 4：KIX利用者の訪問先（どこへ行ったか） ─────────
    st.subheader("🗾 KIX利用者はどこへ行ったか？（訪問先分析）")
    st.caption(
        "関西空港を利用した旅行者が訪問した都道府県・都市を集計します。"
        "泉州エリア（大阪府）は緑でハイライトしています。"
    )

    dest_tab1, dest_tab2 = st.tabs(["🏯 都道府県別訪問分布", "🏙️ 都市・スポット別ランキング"])

    with dest_tab1:
        top_n_pref = st.slider("表示する都道府県数", min_value=5, max_value=47, value=20, key="top_pref")
        fig_pref = plot_destinations_by_pref(df, top_n=top_n_pref)
        st.plotly_chart(fig_pref, use_container_width=True)

    with dest_tab2:
        top_n_city = st.slider("表示する都市・スポット数", min_value=5, max_value=50, value=20, key="top_city")
        fig_city = plot_destinations_top_cities(df, places_data=places_data, top_n=top_n_city)
        st.plotly_chart(fig_city, use_container_width=True)

    st.divider()

    # ── グラフ 5：KIX利用者の出発国（どこから来たか） ──────────
    st.subheader("🌏 KIX利用者はどこから来たか？（国籍・出発国分析）")
    st.caption("関西空港を利用した旅行者の国籍・居住地域を分析します。")

    orig_tab1, orig_tab2 = st.tabs([
        "📊 KIX全体（棒グラフ）",
        "🥧 KIX全体（円グラフ）",
    ])

    with orig_tab1:
        top_n_nat = st.slider("表示する国・地域数", min_value=5, max_value=21, value=15, key="top_nat")
        fig_orig_bar = plot_origin_countries(df, top_n=top_n_nat)
        st.plotly_chart(fig_orig_bar, use_container_width=True)

    with orig_tab2:
        fig_orig_pie = plot_origin_countries_pie(df, top_n=10)
        st.plotly_chart(fig_orig_pie, use_container_width=True)

    st.divider()

    # ── グラフ 6：泉州地域訪問者の行動分析 ────────────────────
    st.subheader("🌿 泉州地域訪問者はどこへ行き、どこから来たか？")
    n_senshu_kix = 0
    if "visited_senshu" in df.columns and "is_kix" in df.columns:
        n_senshu_kix = int(
            (df["visited_senshu"].fillna(False) & df["is_kix"].fillna(False)).sum()
        )
    st.caption(
        f"関西空港（KIX）を利用し、かつ泉州エリア（市町村・観光スポット）に立ち寄った旅行者を対象とします。"
        f"  N = **{n_senshu_kix:,}** 人"
    )

    senshu_analysis_tab1, senshu_analysis_tab2 = st.tabs([
        "🗾 どこへ行ったか（訪問先）",
        "🌏 どこから来たか（出発国）",
    ])

    with senshu_analysis_tab1:
        s_dest_subtab1, s_dest_subtab2 = st.tabs(["🏯 都道府県別", "🏙️ 都市・スポット別"])

        with s_dest_subtab1:
            top_n_s_pref = st.slider(
                "表示する都道府県数", min_value=5, max_value=47, value=20, key="top_s_pref"
            )
            fig_s_pref = plot_senshu_destinations_by_pref(df, top_n=top_n_s_pref)
            st.plotly_chart(fig_s_pref, use_container_width=True)
            st.caption("※ 大阪府（泉州）は定義上必ず上位に入ります。他府県との周遊パターンを確認してください。")

        with s_dest_subtab2:
            top_n_s_city = st.slider(
                "表示する都市・スポット数", min_value=5, max_value=50, value=20, key="top_s_city"
            )
            fig_s_city = plot_senshu_destinations_top_cities(
                df, places_data=places_data, top_n=top_n_s_city
            )
            st.plotly_chart(fig_s_city, use_container_width=True)

    with senshu_analysis_tab2:
        s_orig_subtab1, s_orig_subtab2 = st.tabs(["📊 棒グラフ", "🥧 円グラフ"])

        with s_orig_subtab1:
            top_n_s_nat = st.slider(
                "表示する国・地域数", min_value=5, max_value=21, value=15, key="top_s_nat"
            )
            fig_s_bar = plot_senshu_origin_countries_bar(df, top_n=top_n_s_nat)
            st.plotly_chart(fig_s_bar, use_container_width=True)

        with s_orig_subtab2:
            fig_s_pie = plot_senshu_origin_countries(df)
            st.plotly_chart(fig_s_pie, use_container_width=True)

    st.divider()

    # ── データテーブル（デバッグ用） ─────────────────────────────
    with st.expander("📋 フィルタ後データを確認する"):
        st.dataframe(df.head(500), use_container_width=True)
        st.caption(f"表示: 先頭 500 行 / 全 {len(df):,} 行")


# ─────────────────────────────────────────────────────────────
# ヘルパー
# ─────────────────────────────────────────────────────────────

def _render_info(df: pd.DataFrame, label: str = "") -> None:
    st.caption(f"{label}: {len(df):,} 件")


def _find_nat_col(df: pd.DataFrame) -> str | None:
    for c in ["国籍･地域_c", "国籍・地域_c", "国籍_c"]:
        if c in df.columns:
            return c
    return None


def _show_setup_guide() -> None:
    st.markdown(
        """
## セットアップ手順

1. 個票 CSV ファイルを `data/raw/` フォルダに配置してください。
2. 必要なライブラリをインストールしてください:
   ```
   pip install -r requirements.txt
   ```
3. アプリを再起動してください:
   ```
   streamlit run app.py
   ```

### ファイル配置例
```
data/
  raw/
    202404-06-A1_個票.csv
    202404-06-B1_個票データ1.csv
    （以下、追加された CSV ファイルを全て配置）
  metadata/
    a1_inbound_survey_metadata.json
```
"""
    )


if __name__ == "__main__":
    main()
