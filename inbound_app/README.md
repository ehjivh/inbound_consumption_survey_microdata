# インバウンド消費動向 高速可視化システム

観光庁「インバウンド消費動向調査」個票データを高速処理し、DMO が定義した条件ルールに基づく動的セグメンテーションを実行するデスクトップアプリケーションです。

## 🆕 今回追加した機能

### 1. ミクロ分析

- 共起ネットワーク分析:
  - 対象セグメントの旅行者が「どの品目を同時に購入しているか」を集計
  - 品目ノードと共起エッジを可視化し、線の太さで同時購入の多さを表現
- 個票ペルソナ表示:
  - セグメントに合致する個票をランダム5件サンプリング
  - 各カードで「実際の消費レシート（費目別実額）」と「訪問地タイムライン（順序付きリスト）」を表示

### 2. 全国マクロ概況・データ辞書分析

- Macro Dashboard:
  - 四半期トレンド（総訪問者数・推計総消費額）
  - 国籍・地域別構成比
  - 来訪目的別構成比
  - 都道府県別訪問率ランキング
- Dictionary Analytics:
  - A1/B1統合データ辞書の検索・展開表示
  - 辞書メタ情報の可視化（ソース別件数、型別構成、カテゴリ定義数上位）
  - 辞書カテゴリ定義に連動した実データ分布の可視化（A1/B1）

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

## 📦 プロダクションビルド

### Windows（.exe）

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

### macOS（.dmg / .zip）

`inbound_app/package.json` に以下の Mac 向け設定を追加済みです。

- npm scripts:
  - `build:electron:mac` : `electron-builder --mac --arm64`（Apple Silicon 推奨・既定）
  - `build:electron:mac:x64` : `electron-builder --mac --x64`（Intel Mac 用）
  - `build:electron:mac:universal` : `electron-builder --mac --universal`（ユニバーサル）
  - `build:backend` : `python3 -m pip install pyinstaller && python3 -m PyInstaller ../backend.spec ...`
  - `build:mac` : フロントエンド + バックエンド + Electron(mac) を一括ビルド
- electron-builder build 設定:
  - `mac.target`: `dmg`, `zip`
  - `mac.category`: `public.app-category.business`

実行コマンド:

```bash
cd inbound_app
npm run build:mac
```

成果物は `inbound_app/release/` に出力されます。

補足（配布向け）:

- 署名・公証を行う場合は、Apple Developer 証明書と notarization の設定が別途必要です。
- 社内利用などで署名なし配布する場合、初回起動時に Gatekeeper の警告が表示されることがあります。
- Apple Silicon（M1/M2/M3）環境では、`x64` 版ではなく `arm64` 版成果物を配布・インストールしてください（Rosetta 実行による不安定化を回避）。
- 既にインストール済みアプリが Rosetta 実行になっている場合は、一度削除して arm64 成果物を再インストールしてください。
- `sh: pyinstaller: command not found` が出る場合は、`npm run build:backend` を単体実行して Python 側依存の導入に成功するか確認してください。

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
      analysis.py        # /api/trends, /api/expenditure, /api/sankey, /api/analysis/*
      overview.py        # /api/overview/* 全国マクロ・辞書分析API
  frontend/
    src/
      api/client.ts      # バックエンドAPIクライアント
      store/useStore.ts  # Zustandグローバルストア
      components/
        Sidebar.tsx      # サイドバー（フィルタ）
        PersonaCardView.tsx     # 個票ペルソナカード表示
        charts/
          TrendChart.tsx       # 時系列 Line Chart
          ExpenditureChart.tsx # 費目別 Stacked Bar + Treemap
          SankeyChart.tsx      # 周遊ルート Sankey
          ExpenditureNetwork.tsx # 品目共起ネットワーク図
      pages/
        Dashboard.tsx    # メインダッシュボード
        DataOverview.tsx # 全国マクロ概況・辞書統計可視化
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

| メソッド | パス                             | 説明                                 |
| -------- | -------------------------------- | ------------------------------------ |
| POST     | `/api/upload`                    | CSV アップロード・Parquet変換        |
| GET      | `/api/upload/status`             | アップロード済みデータ状況           |
| GET      | `/api/settings`                  | セグメントルール取得                 |
| PUT      | `/api/settings`                  | セグメントルール更新                 |
| GET      | `/api/settings/preview-sql`      | 生成SQL確認                          |
| GET      | `/api/filters`                   | フィルタ選択肢取得                   |
| GET      | `/api/trends`                    | 時系列集計（加重平均）               |
| GET      | `/api/expenditure`               | 費目別消費集計                       |
| GET      | `/api/sankey`                    | 周遊ルートデータ                     |
| GET      | `/api/segments`                  | セグメント別サマリ                   |
| GET      | `/api/analysis/co-occurrence`    | 品目共起ネットワーク抽出             |
| GET      | `/api/analysis/persona-sample`   | 個票ペルソナサンプル抽出             |
| GET      | `/api/overview/trends`           | 全国マクロ時系列（訪問者数・消費額） |
| GET      | `/api/overview/composition`      | 全国市場構成（国籍・来訪目的）       |
| GET      | `/api/overview/prefectures`      | 都道府県別訪問率ランキング           |
| GET      | `/api/overview/dictionary`       | A1/B1統合データ辞書                  |
| GET      | `/api/overview/dictionary-stats` | 辞書連動カテゴリ分布統計             |

### ミクロ分析APIの主なパラメータ

- `/api/analysis/co-occurrence`
  - `segment_name` (必須): 対象セグメント名
  - `min_pair_count` (任意): 最小共起回数
  - `top_n_pairs` (任意): 返却する上位ペア数
  - 既存フィルタ (`survey_year`, `survey_quarter`, `nationality`, `visit_count`, `purpose`) も指定可
- `/api/analysis/persona-sample`
  - `segment_name` (必須): 対象セグメント名
  - `sample_size` (任意, デフォルト 5): 抽出件数
  - 既存フィルタも指定可

### Overview APIの主なパラメータ

- `/api/overview/dictionary-stats`
  - `source`（任意, デフォルト `A1`）: `A1` または `B1`
  - `max_variables`（任意, デフォルト `8`）: 可視化対象にする変数数（上限20）
  - `top_n`（任意, デフォルト `10`）: 変数ごとに表示するカテゴリ件数（上限25）

### ダッシュボードでの使い方（ミクロ分析）

1. データアップロード後、ダッシュボード下部の「ミクロ消費パターン分析」を開く
2. 対象セグメントを選択する
3. 左側で品目共起ネットワークを確認する（線が太いほど同時購入が多い）
4. 右側で個票ペルソナ5件のレシートと訪問タイムラインを確認する

### ダッシュボードでの使い方（全国マクロ・辞書分析）

1. サイドバーから「全国マクロ/辞書」を開く
2. `Macro Dashboard` タブで全国の時系列・構成比・都道府県ランキングを確認する
3. `Dictionary Analytics` タブで辞書メタ情報とカテゴリ分布を確認する
4. 下部の変数カタログで変数を検索し、カテゴリ定義を展開して確認する

---

## ⚖️ ウエイトバック集計ロジック

仕様書に従い、すべての平均値算出にウエイト変数を使用します：

```sql
-- A1全国調査: WEIGHT による加重平均
SUM(消費額 * WEIGHT) / SUM(WEIGHT) AS avg_expenditure

-- B1地域調査: WEIGHT_PH1_CALIB による一相目集計
SUM(WEIGHT_PH1_CALIB) AS weighted_visitors
```
