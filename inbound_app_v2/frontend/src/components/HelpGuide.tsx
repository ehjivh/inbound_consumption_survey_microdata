import { useState } from 'react'
import {
  checkTauriUpdates,
  getInjectedApiConfig,
  installTauriUpdate,
  isTauriEnvironment,
} from '../api'
import { SOURCE_CREDIT } from '../format'

type Props = {
  onGoData: () => void
  onGoCompare: () => void
  onGoSettings: () => void
}

/** アプリ内ヘルプ（利用手順・読み方・出典義務・禁止事項・単体アプリ運用）。README.md と整合させる。 */
export default function HelpGuide({ onGoData, onGoCompare, onGoSettings }: Props) {
  const isTauri = isTauriEnvironment()
  const runtimeCfg = getInjectedApiConfig()
  const [updateBusy, setUpdateBusy] = useState(false)
  const [updateStatus, setUpdateStatus] = useState('')
  const [updateError, setUpdateError] = useState('')
  const [pendingVersion, setPendingVersion] = useState<string | null>(null)

  const handleCheckUpdate = async () => {
    setUpdateBusy(true)
    setUpdateError('')
    setUpdateStatus('')
    setPendingVersion(null)
    try {
      const res = await checkTauriUpdates()
      if (res.available && res.version) {
        setPendingVersion(res.version)
        setUpdateStatus(`新しいバージョン ${res.version} が利用可能です（現在: ${res.currentVersion}）。`)
      } else {
        setUpdateStatus(`最新バージョンです（現在: ${res.currentVersion}）。`)
      }
    } catch (e: unknown) {
      setUpdateError(e instanceof Error ? e.message : String(e))
    } finally {
      setUpdateBusy(false)
    }
  }

  const handleInstallUpdate = async () => {
    setUpdateBusy(true)
    setUpdateError('')
    try {
      const installed = await installTauriUpdate()
      if (installed) {
        setUpdateStatus('更新を適用しました。アプリを再起動してください。取り込み済みデータは保持されます。')
        setPendingVersion(null)
      } else {
        setUpdateStatus('適用可能な更新はありませんでした。')
      }
    } catch (e: unknown) {
      setUpdateError(e instanceof Error ? e.message : String(e))
    } finally {
      setUpdateBusy(false)
    }
  }

  return (
    <section className="panel">
      <h2 className="panel-title">使い方・利用上の注意</h2>
      <p>
        {SOURCE_CREDIT}。このアプリは<strong>ソフトウェアのみを配布</strong>し、
        個票データを同梱しません。取り込んだデータはこのPC内（ローカル環境）でのみ処理され、
        外部サーバーへ送信されません。
      </p>

      <div className="step-box">
        <div className="detail-title">1. はじめに：データの取得から分析までの手順</div>
        <ol style={{ margin: '6px 0 0', paddingLeft: 20, lineHeight: 1.7, fontSize: '0.88rem' }}>
          <li>
            <strong>データの取得（利用者本人が観光庁から入手）</strong>:
            観光庁「インバウンド消費動向調査」の個票データは、リクエストフォームに登録した利用者本人が観光庁からダウンロードします。
            対象は2024年4-6月期以降の四半期データで、期ごとに<strong>個票CSVと変数リスト（xlsx）の組</strong>を用意してください。
          </li>
          <li>
            <strong>取り込み（「1. データ管理」タブ）</strong>:
            ダウンロードしたフォルダを指定する「フォルダ一括取り込み」または「個別アップロード」で取り込みます。
            自動判定された調査種別（A1・B1等）・年・四半期・速報区分を確認してから実行してください。
            取り込み後は「取り込みレポート」で列の整合・欠損状況・補完注記を確認できます。
          </li>
          <li>
            <strong>分析（「2. 地域比較」「3. 人ベース」「4. 時系列」「5. 基本指標」）</strong>:
            <ul style={{ margin: '4px 0', paddingLeft: 18 }}>
              <li><strong>地域比較</strong>: 対象地域と「その地域以外（既定）」「全国」「別地域」「同都道府県の他地域」を並べて比較します。都道府県ごとの目標標準誤差率区分（5%／10%／20%）も表示されます。</li>
              <li><strong>人ベース</strong>: 全国調査（A1）を主経路として、国籍・地域（主軸）や性年代・訪日回数などの複数軸で支出・買物16品目・娯楽12品目・訪問先・満足度を集計・比較します。</li>
              <li><strong>時系列</strong>: 同一調査種別の複数期を並べ、四半期推移・前年同期比（既定）・直前期比（参考・季節性注意）・欠損率推移・暦年集計（4四半期そろいの年のみ）を確認します。新しい期を追加取り込みすると自動で系列が伸びます。</li>
              <li><strong>基本指標</strong>: 全体・国籍別・来訪目的別・都道府県別の主要指標を一覧で確認します。</li>
            </ul>
          </li>
          <li>
            <strong>結果の持ち出し（CSVダウンロード）</strong>:
            各画面の「CSV ダウンロード」から、Excelで文字化けしないUTF-8（BOM付き）形式で出力できます。
          </li>
        </ol>
        <div className="action-row">
          <button type="button" className="btn-primary" onClick={onGoData}>1. データ管理を開く</button>
          <button type="button" className="btn-secondary" onClick={onGoCompare}>2. 地域比較を開く</button>
          <button type="button" className="btn-ghost" onClick={onGoSettings}>6. 設定を開く</button>
        </div>
      </div>

      <div className="step-box">
        <div className="detail-title">2. 数値の読み方と欠損・補完の扱い</div>
        <ul style={{ margin: '6px 0 0', paddingLeft: 20, lineHeight: 1.7, fontSize: '0.88rem' }}>
          <li>
            <strong>調査種別の使い分け（合算禁止）</strong>:
            全国調査（A1）は国籍・品目・満足度の詳細分析、地域調査（B1）は都道府県別の訪問者数・泊数・消費単価の分析に適しています。
            母集団とウェイト体系が異なるため、A1・B1・B2を合算しません。
          </li>
          <li>
            <strong>有効回答数（有効n）と小標本警告・表示抑制</strong>:
            すべてのセルに非加重の有効回答数（構成比では該当件数と分母件数）を併記します。
            既定では30件未満のセルに「小標本警告」が付きます。「6. 設定」タブで閾値（1〜1000）や挙動（警告付き表示／表示抑制）を変更できます。
          </li>
          <li>
            <strong>欠損の区別（不明 -98・非該当 -99・空欄・0円）</strong>:
            不明（-98）と空欄は欠損として扱い、欠損率が閾値（既定10%）を超えると「欠損率警告」が付きます。
            非該当（-99）は原則として分母から外しますが、<strong>金額変数の -99 は未支出（0円相当）</strong>として全回答者分母に含めます（観光庁公表値の定義と一致）。
            購入率・全員平均は全回答者が分母、購入者単価は購入者（金額&gt;0）のみが分母です。
          </li>
          <li>
            <strong>補完済みデータの注意</strong>:
            地域調査（B1）等では、提供データ自体に欠測値補完（「集計後（②欠測値補完後）」等）が施されている場合があります。
            補完の有無と方法は観光庁「利用の手引き」で確認してください。個票上で補完済み値と実回答を区別できない場合は、取り込みレポートおよび分析画面に注記を表示します。
          </li>
          <li>
            <strong>解釈の姿勢</strong>:
            本アプリは自動文章化や定型要約を行いません。差の大きさと有効回答数・欠損率を並べた根拠表をもとに、利用者ご自身で解釈を行ってください。
          </li>
        </ul>
      </div>

      <div className="step-box">
        <div className="detail-title">3. 出典表記の義務</div>
        <p style={{ margin: '6px 0 0', lineHeight: 1.7, fontSize: '0.88rem' }}>
          集計結果・グラフ・CSVを報告書や資料へ引用・転載する際は、必ず次の出典を明記してください。
          画面・グラフ・CSVの先頭メタデータ行および出典列には自動で付与されており、削除・非表示にする設定は設けていません。
          CSVを加工する場合も、出典行・出典列を削除せず成果物に明記してください。
        </p>
        <div className="notice-box" style={{ marginTop: 8 }}>
          <strong>出典表記:</strong> {SOURCE_CREDIT}
        </div>
      </div>

      <div className="step-box">
        <div className="detail-title">4. 禁止事項とドリルダウンの制限</div>
        <ul style={{ margin: '6px 0 0', paddingLeft: 20, lineHeight: 1.7, fontSize: '0.88rem' }}>
          <li>
            <strong>個票データの第三者提供禁止</strong>:
            ダウンロードした個票CSVを、観光庁への申請・登録をしていない第三者へ共有・再配布してはいけません。
          </li>
          <li>
            <strong>個人特定の禁止</strong>:
            他のデータとの照合等により、特定の回答者個人を識別しようとする利用は禁止されています。
          </li>
          <li>
            <strong>個票ドリルダウン（旧画面・参考）の用途限定と安全制限</strong>:
            ドリルダウンは集計の裏付け確認用に限定しています。
            表示・CSV出力ともに<strong>上限100件</strong>をサーバー側で強制し、
            識別子（<code>record_id</code>・<code>source_file</code>等）や自由記述（F1・F2・F3の生テキスト列）は表示・出力しません（絞り込み条件にも指定不可）。
            また、該当件数が設定の小標本閾値未満の場合は、標本不足のため個票行を表示せず該当件数のみを返します。
            自由記述項目は集計結果（<code>F1_c</code>・<code>F2_c</code>の構成比等）での確認を主としてください。
          </li>
        </ul>
      </div>

      <div className="step-box">
        <div className="detail-title">5. 単体アプリ（Windows / macOS）の初回起動・データ保存先・更新</div>
        <ul style={{ margin: '6px 0 0', paddingLeft: 20, lineHeight: 1.7, fontSize: '0.88rem' }}>
          <li>
            <strong>初回起動時のOS警告回避（未署名配布時）</strong>:
            OSコード署名・公証は任意のため、未署名版では初回起動時にOSの保護警告が表示される場合があります。
            Windows（SmartScreen）は「<strong>詳細情報</strong>」→「<strong>実行</strong>」、
            macOS（Gatekeeper）はアプリを「<strong>右クリック → 開く</strong>」または
            「<strong>システム設定 → プライバシーとセキュリティ → このまま開く</strong>」で許可してください。
            WindowsでWebView2ランタイムが未導入（オフライン環境等）の場合は、Microsoft公式のWebView2ランタイムを別途導入してください。
          </li>
          <li>
            <strong>データフォルダの場所（更新しても消えません）</strong>:
            取り込んだParquetキャッシュ・地域定義・設定はアプリ本体の外にある利用者データフォルダに保存されます（環境変数 <code>INBOUND_DATA_DIR</code> で変更可）。
            <ul style={{ margin: '4px 0', paddingLeft: 18 }}>
              <li>Windows: <code>%APPDATA%\jp.inbound.microdata-analyzer\data_local</code></li>
              <li>macOS: <code>~/Library/Application Support/jp.inbound.microdata-analyzer/data_local</code></li>
              <li>ローカルWeb開発時: <code>inbound_app_v2/data_local</code></li>
              {runtimeCfg?.dataDir && (
                <li><strong>現在の保存先:</strong> <code>{runtimeCfg.dataDir}</code></li>
              )}
            </ul>
          </li>
          <li>
            <strong>セキュリティ（ローカル完結）</strong>:
            単体アプリではバックエンドを <code>127.0.0.1</code> の空きポートでのみ起動し、起動ごとのランダムトークン（<code>X-API-Token</code>）で同一PC上の他プロセスからのアクセスを防ぎます。
          </li>
          <li>
            <strong>アプリの更新方法</strong>:
            単体アプリは GitHub Releases による署名付き自動更新（Tauri updater）に対応しています。更新を適用しても利用者データフォルダ内の個票キャッシュ・設定は消えません。
          </li>
        </ul>
        {isTauri && (
          <div style={{ marginTop: 10 }}>
            <div className="action-row">
              <button
                type="button"
                className="btn-secondary"
                disabled={updateBusy}
                onClick={handleCheckUpdate}
              >
                {updateBusy ? '確認中...' : '更新を確認'}
              </button>
              {pendingVersion && (
                <button
                  type="button"
                  className="btn-primary"
                  disabled={updateBusy}
                  onClick={handleInstallUpdate}
                >
                  v{pendingVersion} をダウンロードして更新
                </button>
              )}
            </div>
            {updateStatus && <p className="message ok" style={{ marginTop: 6 }}>{updateStatus}</p>}
            {updateError && <p className="message error" style={{ marginTop: 6 }}>{updateError}</p>}
          </div>
        )}
      </div>

      <p className="meta-note" style={{ marginTop: 12 }}>
        インストール手順、updater署名鍵の生成・保管方法（秘密鍵はリポジトリに入れず GitHub Secrets へ保管）、
        リリース手順の詳細は <code>README.md</code> および <code>docs/RELEASE.md</code> を参照してください。
      </p>
    </section>
  )
}
