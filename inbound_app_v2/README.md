# インバウンド消費動向調査 可視化アプリ v2

本ディレクトリは、要件定義書に基づいて新規実装した独立版アプリです。
既存ディレクトリの実装には依存していません。

- raw フォルダ: 取り込み対象となる個票 CSV の配置例
- metadata フォルダ: メタデータ JSON の例（未アップロード時のデフォルト）

## 1. 技術構成

- バックエンド: FastAPI + Polars
- フロントエンド: React + TypeScript + Vite + ECharts
- 動作形態: ローカル環境内で完結（外部送信なし）

## 2. ディレクトリ構成

- backend
  - app/main.py: FastAPI エントリポイント
  - app/datastore.py: CSV 統合、クレンジング、集計ロジック
  - app/routers: API ルーター
  - requirements.txt: Python 依存
- frontend
  - src/App.tsx: ダッシュボード UI
  - src/api.ts: API クライアント
  - src/styles.css: スタイル
  - package.json: Node 依存
- metadata
  - inbound_survey_metadata.json
  - places.json
  - prefectures.json
- raw
  - 四半期別の個票 CSV 例

## 3. セットアップ

前提:
- Python 3.10 以上
- Node.js 18 以上

### 3.1 バックエンド依存インストール

```bash
cd inbound_app_v2/backend
python -m pip install -r requirements.txt
```

### 3.2 フロントエンド依存インストール

```bash
cd inbound_app_v2/frontend
npm install
```

## 4. 起動方法

### 4.1 バックエンド起動

```bash
cd inbound_app_v2/backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 4.2 フロントエンド起動

別ターミナルで実行:

```bash
cd inbound_app_v2/frontend
npm run dev
```

ブラウザで以下を開く:
- http://127.0.0.1:5173

## 5. API 接続設定

フロントエンドは開発時、Vite の `/api` プロキシ経由で `http://127.0.0.1:8000` に接続します（CORS回避）。
接続先を明示的に変更する場合は `frontend/.env.local` を作成して以下を指定します。

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

## 6. データ投入手順

### 6.1 raw フォルダ一括読み込み

画面上の「raw フォルダを読み込む」を押すと、`inbound_app_v2/raw` 配下の CSV（変数リスト除く）を自動読み込みします。

### 6.2 任意ファイルアップロード

画面上で複数 CSV を選択してアップロード可能です。
必要に応じて以下 JSON を同時アップロードできます。

- inbound_survey_metadata
- places
- prefectures

アップロードしない場合、`inbound_app_v2/metadata` のデフォルトを利用します。

## 7. 機能一覧

- グローバルフィルタ
  - 調査年・四半期
  - 国籍・地域
  - 入国港
  - 出国港
  - 訪問先都道府県
- 観光動態（Sankey）
  - 入国港起点 / 出国港起点 切り替え
  - 入国港 → 訪問地（第1、第2...）→ 出国港の段階ルート表示
- 消費動向分析
  - 費目別（宿泊費、飲食費、交通費、娯楽等サービス費、買物代）
  - グラフの費目をクリックして費目別詳細（グループ別合計・1人あたり）を表示
- 満足度分析
  - 満足理由の集計と比較
- 個人属性分析
  - 性別・年代（性年代）の分布を可視化
- 時系列推移
  - 四半期別の訪問者数・平均消費額・満足度指標
- 個票ドリルダウン
  - ペルソナ文付きの一覧
- CSV ダウンロード
  - 各可視化・ドリルダウン結果を出力

## 8. 主な API

- GET `/api/system/status`
- POST `/api/data/load-default`
- POST `/api/data/upload`
- GET `/api/data/filters`
- POST `/api/analysis/flow`
- POST `/api/analysis/spending`
- POST `/api/analysis/satisfaction`
- POST `/api/analysis/timeseries`
- POST `/api/analysis/attributes`
- POST `/api/analysis/drilldown`
- POST `/api/export/csv`

### 8.1 YAML仕様ファイル

- API詳細仕様（OpenAPI 3.0）は `inbound_app_v2/openapi.yaml` に記載しています。
- Swagger Editor などに貼り付けると、リクエスト/レスポンスを確認できます。

## 9. パフォーマンスと運用メモ

- 複数四半期の大容量 CSV は初回ロードに時間を要します。
- フィルタ結果はメモリ内再集計のため、再ロードなしで切り替え可能です。
- 完全ローカル処理のため、個票データは外部送信されません。

## 10. トラブルシュート

- バックエンドに接続できない
  - 8000 ポートで FastAPI が起動しているか確認
- フロントエンドで API エラー
  - `VITE_API_BASE_URL` 設定を確認
- CSV 読み込みが失敗する
  - 文字コード UTF-8 を推奨
  - 変数リスト Excel は入力対象外
- 依存関係エラー
  - backend: `python -m pip install -r requirements.txt`
  - frontend: `npm install`

## 5. Phase 1 取り込み基盤（2026-12-18）

期×調査（個票CSV＋変数リストxlsx）単位の取り込みを `/api/ingest` 系APIで提供する。
既存の `/api/data` 系APIはそのまま残る。

- フォルダ走査と判定確認: `POST /api/ingest/scan-folder` → 判定結果を確認 →
  `POST /api/ingest/register-folder`（確認済み dataset_id のみ取り込む）
- 個別アップロード: `POST /api/ingest/upload`（CSV＋xlsx＋確認済みの調査種別・年・四半期）
- 一覧・レポート・スキーマ: `GET /api/ingest/datasets`、
  `GET /api/ingest/datasets/{id}/report`、`GET /api/ingest/datasets/{id}/schema`
- 保存先は利用者環境内の `data_local/`（環境変数 `INBOUND_DATA_DIR` で変更可）。
  Parquetキャッシュ、取り込みレポート（行数・列数・変数ごとの欠損内訳・ウェイト合計・
  ハッシュ・版履歴）、スキーマJSONを置く。個票データはリポジトリへ収録しない。
- 欠損は不明（-98）・非該当（-99）・空欄・0円を区別し、取り込みレポートに
  変数ごとの全体n・有効n・不明n・非該当n・空欄nと欠損率（非加重・加重）を出す。
  欠損率の警告閾値は既定10％である。
- 出典: 観光庁「インバウンド消費動向調査」個票データより算出

テスト（合成データ＋変数リスト実物があればその解析）:

```bash
cd inbound_app_v2/backend
python -m pytest tests -q
```

## 6. Phase 2 集計エンジン（2026-12-18）

ウェイトバック集計を標準とする基本指標セットを `/api/aggregate` 系APIで提供する。
既存の `/api/analysis` 系APIはそのまま残る。

- 指標カタログ: `GET /api/aggregate/catalog?survey=A1|B1`
  （算出可能／不能と理由、グループ化の選択肢）
- 基本指標: `POST /api/aggregate/indicators`
  （dataset_ids、filters、group_by、prefecture_no、settings）
  - A1は設問別ウェイト（A〜G=`WEIGHT`、H=`WEIGHT_H` 等）、
    B1は第1相 `WEIGHT_PH1_CALIB`、都道府県別支出は第2相ウェイト×費目別比推定係数
    （分子にのみ係数を乗じ、分母は第2相ウェイト合計）、F1・F2は専用ウェイト。
  - 訪問者数・訪問率・平均泊数・1人当たり／1泊当たり支出・費目別支出
    （購入率・購入者単価・全員平均）・構成比・満足度・再訪意向等。
    算出不能な指標は理由つきで明示する。
  - 全セルに全体n・有効n・不明n・非該当n・空欄n、欠損率（非加重・加重）、
    分母の定義、小標本フラグ、感度範囲を併記する。
    金額変数の-99は未支出（0円相当）として分母に含める（公表値照合で確認）。
  - 小標本閾値（既定30）と警告／表示抑制、欠損率警告閾値（既定10％）は
    settings で変更できる。単純集計は settings.weighted=false の場合のみで、
    「非加重（参考）」と明示される。
- 出典: 観光庁「インバウンド消費動向調査」個票データより算出
