# インバウンド消費動向 高速可視化システム

観光庁「インバウンド消費動向調査」個票データを高速処理し、DMO が定義した条件ルールに基づく動的セグメンテーションを実行するデスクトップアプリケーションです。

## システム構成

| 層             | 技術                                             |
| -------------- | ------------------------------------------------ |
| フロントエンド | React 18 + TypeScript + Tailwind CSS + Plotly.js |
| バックエンド   | FastAPI (Python)                                 |
| データ処理     | DuckDB（CSVのインメモリ高速集計、Parquet変換）   |
| 設定管理       | JSONベースの動的ルールエンジン                   |
| デスクトップ化 | Electron + PyInstaller                           |

---

## 🚀 開発環境セットアップ

### 前提条件
- Python 3.11+
- Node.js 20+

### 1. Python 環境のセットアップ

```powershell
cd inbound_app/backend
pip install -r requirements.txt
```

### 2. フロントエンドのセットアップ

```powershell
cd inbound_app/frontend
npm install
```

---

## ▶️ 開発サーバー起動

### バックエンド（ターミナル 1）

```powershell
cd inbound_app/backend
uvicorn main:app --reload --port 8000
```

API ドキュメント: http://localhost:8000/docs

### フロントエンド（ターミナル 2）

```powershell
cd inbound_app/frontend
npm run dev
```

ブラウザ: http://localhost:5173

---

## 📦 プロダクションビルド（.exe）

```powershell
# 1. フロントエンドビルド
cd inbound_app/frontend && npm run build

# 2. PyInstaller でバックエンドをexe化
pip install pyinstaller
pyinstaller backend.spec --distpath dist/backend --workpath build

# 3. Electron でデスクトップアプリ化
cd inbound_app
npm install
npm run build:electron
```

インストーラーは `inbound_app/release/` に出力されます。

---

## 🗂 ディレクトリ構造

```
inbound_app/
  backend/
    main.py              # FastAPI エントリポイント
    database.py          # DuckDB接続管理
    sql_generator.py     # CASE WHEN 動的SQL生成
    segment_rules.json   # セグメント定義（GUI で編集可）
    routers/
      upload.py          # /api/upload  CSVアップロード
      settings.py        # /api/settings セグメント設定CRUD
      analysis.py        # /api/trends, /api/expenditure, /api/sankey
  frontend/
    src/
      api/client.ts      # バックエンドAPIクライアント
      store/useStore.ts  # Zustandグローバルストア
      components/
        Sidebar.tsx      # サイドバー（フィルタ）
        charts/
          TrendChart.tsx       # 時系列 Line Chart
          ExpenditureChart.tsx # 費目別 Stacked Bar + Treemap
          SankeyChart.tsx      # 周遊ルート Sankey
      pages/
        Dashboard.tsx    # メインダッシュボード
        Upload.tsx       # データアップロード
        Settings.tsx     # セグメント設定GUI
  electron/
    main.js              # Electron メインプロセス
    preload.js           # コンテキストブリッジ
  data/
    parquet/             # 変換済み Parquet ファイル（自動生成）
  package.json           # Electron + ビルドスクリプト
```

---

## 📊 API エンドポイント一覧

| メソッド | パス                        | 説明                          |
| -------- | --------------------------- | ----------------------------- |
| POST     | `/api/upload`               | CSV アップロード・Parquet変換 |
| GET      | `/api/upload/status`        | アップロード済みデータ状況    |
| GET      | `/api/settings`             | セグメントルール取得          |
| PUT      | `/api/settings`             | セグメントルール更新          |
| GET      | `/api/settings/preview-sql` | 生成SQL確認                   |
| GET      | `/api/filters`              | フィルタ選択肢取得            |
| GET      | `/api/trends`               | 時系列集計（加重平均）        |
| GET      | `/api/expenditure`          | 費目別消費集計                |
| GET      | `/api/sankey`               | 周遊ルートデータ              |
| GET      | `/api/segments`             | セグメント別サマリ            |

---

## ⚖️ ウエイトバック集計ロジック

仕様書に従い、すべての平均値算出にウエイト変数を使用します：

```sql
-- A1全国調査: WEIGHT による加重平均
SUM(消費額 * WEIGHT) / SUM(WEIGHT) AS avg_expenditure

-- B1地域調査: WEIGHT_PH1_CALIB による一相目集計
SUM(WEIGHT_PH1_CALIB) AS weighted_visitors
```
