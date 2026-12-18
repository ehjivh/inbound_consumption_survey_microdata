# リリース手順書（Tauri v2 単体アプリ配布）

本書は、インバウンド消費動向調査 個票分析アプリ（`inbound_app_v2`）を Windows（x64）および macOS（arm64 / Apple Silicon）向けの単体アプリとしてビルドし、GitHub Releases で無料配布するための手順をまとめたものです。

- 配布するのは**ソフトウェアのみ**であり、個票データ・実集計値は一切同梱しません。
- OSコード署名・公証は任意です（未署名配布でも無料で配布可能です）。
- 自動更新の改ざん防止のため、**Tauri updater 署名（公開鍵・秘密鍵ペア）は必須**とします（仕様書第9.1節）。

---

## 1. ワークフローのリポジトリルートへの配置

GitHub Actions のワークフロー本体は `.github/workflows/release.yml` に置いてあります。
リポジトリルートでのリリース自動化を有効にする際は、レビュー・確認のうえリポジトリルート直下の `.github/workflows/release.yml` へコピー（または配置）してください。

```bash
mkdir -p .github/workflows
cp .github/workflows/release.yml .github/workflows/release.yml
```

ワークフローの対象マトリクスは次の2構成です（仕様書第9.1節 必須対象）。

| OS / Runner | Target Triple | 主な成果物 |
|---|---|---|
| `windows-latest` (x64) | `x86_64-pc-windows-msvc` | NSIS (`.exe`), MSI (`.msi`), updater `.sig` |
| `macos-latest` (arm64) | `aarch64-apple-darwin` | DMG (`.dmg`), App bundle (`.app.tar.gz`), updater `.sig` |

※ `includeUpdaterJson: true` により、署名付き自動更新マニフェスト `latest.json` がリリースに自動添付されます。

---

## 2. Tauri updater 署名鍵の生成と保管方法

> **厳守**: **秘密鍵（`.key` ファイルの内容）およびパスワードは、絶対にリポジトリへコミット・プッシュしないでください。** 誤ってコミットした場合は直ちに鍵を失効・再生成してください。

### 2.1 鍵ペアの生成（メンテナのローカル端末で1回だけ実施）

Tauri CLI を用いて、リポジトリ外の安全な場所（例: `~/.tauri/`）へ鍵ペアを生成します。

```bash
# Node.js がある場合
npx @tauri-apps/cli signer generate -w ~/.tauri/inbound-microdata.key

# または Rust の tauri-cli を使う場合
cargo tauri signer generate -w ~/.tauri/inbound-microdata.key
```

実行するとパスワード入力を求められ、次の2ファイルが生成されます。
- `~/.tauri/inbound-microdata.key`（**秘密鍵**: 厳重保管、外部公開・リポジトリ収録禁止）
- `~/.tauri/inbound-microdata.key.pub`（**公開鍵**: アプリ設定へ記載可）

### 2.2 公開鍵の設定（リポジトリへ記載）

`~/.tauri/inbound-microdata.key.pub` の内容（1行のBase64文字列）をコピーし、
`inbound_app_v2/src-tauri/tauri.conf.json` の `plugins.updater.pubkey`（現在のプレースホルダ `REPLACE_WITH_TAURI_UPDATER_PUBLIC_KEY`）を置き換えます。

```json
"plugins": {
  "updater": {
    "endpoints": [
      "https://github.com/ehjivh/inbound_consumption_survey_microdata/releases/latest/download/latest.json"
    ],
    "pubkey": "<ここに .key.pub の内容を貼り付け>"
  }
}
```

### 2.3 秘密鍵とパスワードの GitHub Secrets 登録

GitHub リポジトリの **Settings → Secrets and variables → Actions → New repository secret** で、次の2つを登録します。

| Secret 名 | 設定する値 |
|---|---|
| `TAURI_SIGNING_PRIVATE_KEY` | `~/.tauri/inbound-microdata.key` のファイル全文 |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | 鍵生成時に設定したパスワード（未設定時は空文字） |

ローカルの `~/.tauri/inbound-microdata.key` は、パスワードマネージャ等の安全なバックアップ先へ控えを残したうえで管理してください。

---

## 3. リリース実行手順

1. **バージョン番号の更新**（以下の3ファイルを一致させる）:
   - `inbound_app_v2/src-tauri/tauri.conf.json` (`version`)
   - `inbound_app_v2/src-tauri/Cargo.toml` (`package.version`)
   - `inbound_app_v2/frontend/package.json` (`version`)
2. **事前確認（ローカル）**:
   - バックエンドテスト全件合格（`pytest inbound_app_v2/backend/tests`）
   - フロントエンドビルド成功（`cd inbound_app_v2/frontend && npm run build`）
   - 個票CSV・実集計値・秘密鍵が変更に含まれていないこと（`git status` / `git diff` 確認）
3. **タグの作成とプッシュ**:
   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```
4. **ドラフトリリースの確認と公開**:
   - Actions 完了後、GitHub Releases に **Draft（下書き）** が作成されます。
   - Windows（NSIS `.exe` / MSI `.msi`）・macOS（`.dmg` / `.app.tar.gz`）・`.sig`・`latest.json` がそろっていることを確認し、実機スモークテスト（起動・データ取り込み・分析・CSV出力・終了時のサイドカー停止）を行ったうえで **Publish release** を押します。

---

## 4. ローカルでの単体ビルド確認手順

CI を待たずに手元の Windows / macOS でビルド確認する手順です。

### 前提ツール
- Python 3.12（`requirements.txt` + `pyinstaller`）
- Node.js 22 以上（npm）
- Rust ツールチェーン（`rustup` / `cargo`）
- Tauri CLI（`npx @tauri-apps/cli` または `cargo install tauri-cli --version "^2"`）

### 手順
```bash
# 1. Python サイドカーを PyInstaller (onedir) でビルドし src-tauri/binaries/ へ配置
cd inbound_app_v2/backend
pip install -r requirements.txt pyinstaller
python build_sidecar.py

# 2. フロントエンドの依存導入とビルド
cd ../frontend
npm ci
npm run build

# 3. Tauri v2 ビルド（updater 署名を試す場合のみ環境変数を設定）
cd ..
npx @tauri-apps/cli build
```

---

## 5. OSコード署名・公証について（任意）

本アプリは無料配布を前提とし、OSコード署名・macOS公証を必須としません（仕様書第9.1節）。
将来、配布対象を広げ OS 警告を消す必要が生じた場合のみ、以下を追加設定できます。

- **macOS 公証**: Apple Developer Program 加入後、`APPLE_CERTIFICATE`・`APPLE_CERTIFICATE_PASSWORD`・`APPLE_SIGNING_IDENTITY`・`APPLE_ID`・`APPLE_PASSWORD`・`APPLE_TEAM_ID` を GitHub Secrets に追加。
- **Windows コード署名**: Azure Artifact Signing またはコード署名証明書を導入し、`tauri.conf.json` の `bundle.windows` 署名設定と対応 Secrets を追加。
