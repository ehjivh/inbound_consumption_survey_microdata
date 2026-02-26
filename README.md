# インバウンド消費動向調査 可視化ダッシュボード

訪日外国人消費動向調査の個票データを用いて、  
**関西空港（KIX）および大阪泉州地域**での旅行者の行動・消費を分析する Streamlit アプリ。

## ディレクトリ構成

```
inbound_consumption_survey_microdata/
├── app.py                   # Streamlit メインアプリ
├── requirements.txt
├── README.md
├── data/
│   ├── raw/                 # ← 個票 CSV をここに配置
│   ├── processed/           # 処理済み Parquet（自動生成）
│   └── metadata/
│       ├── a1_inbound_survey_metadata.json
│       ├── b1_inbound_survey_metadata.json
│       └── places.json
└── src/
    ├── data_loader.py       # CSV 自動検知・結合
    ├── preprocessor.py      # メタデータ適用・Parquet キャッシュ
    └── analyzer.py          # 集計・Plotly グラフ生成
```

## セットアップ

### 1. 依存パッケージのインストール

```bash
pip install -r requirements.txt
```

### 2. データの配置

個票 CSV ファイルを `data/raw/` フォルダへコピーする：

```bash
# 例（PowerShell）
Copy-Item "2024.4-6\A1全国調査\202404-06-A1_個票.csv"          data\raw\
Copy-Item "2024.4-6\B1地域調査\2024-04-06-B1_個票データ1.csv"   data\raw\
Copy-Item "2024.7-9\A1全国調査\A1_個票データ.csv"               data\raw\
# ……以降も同様
```

> **ポイント**: `data/raw/` にファイルを追加するだけでパイプラインに自動反映される。
> コードの変更は不要。

### 3. アプリの起動

```bash
streamlit run app.py
```

## 機能概要

| 機能                         | 説明                                                           |
| ---------------------------- | -------------------------------------------------------------- |
| サイドバーフィルタ           | 調査回・国籍・関西空港利用有無で対象データを絞り込む           |
| 費目別消費額（棒グラフ）     | 宿泊費/飲食費/交通費/娯楽/買物等の平均消費額を積み上げ表示     |
| 滞在泊数分布（ヒストグラム） | KIX 経由・大阪府訪問者の泊数分布、泉州地域訪問者を別タブで比較 |
| Parquet キャッシュ           | データを `data/processed/` にキャッシュして高速再読み込み      |

## データパイプライン

```
data/raw/*.csv
    │
    ▼ data_loader.py（全 CSV を結合）
    │
    ▼ preprocessor.py（カテゴリラベル変換・派生列追加・Parquet 保存）
    │
    ▼ analyzer.py（フィルタ・集計・Plotly グラフ生成）
    │
    ▼ app.py（Streamlit UI）
```

## 泉州地域の定義

本アプリでは以下のエリアを「泉州地域」と定義します：

- 堺市、岸和田市、泉大津市、貝塚市、泉佐野市、和泉市、高石市、  
  泉南市、阪南市、忠岡町、熊取町、田尻町、岬町
- 観光スポット：堺、泉佐野、りんくうタウン、堺泉北港

> **注意**: 関西空港（KIX）は除外しています。  
> 空港での乗降のみで泉州エリア（上記市町村・スポット）への立ち寄り・宿泊がない場合は泉州地域訪問者とみなしません。

## 出典

訪日外国人消費動向調査（国土交通省 観光庁）  
<https://www.mlit.go.jp/kankocho/siryou/toukei/syouhityousa.html>
