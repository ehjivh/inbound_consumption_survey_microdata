import { useEffect, useState } from 'react'
import { updateSettings } from '../api'
import { DEFAULT_APP_SETTINGS, SOURCE_CREDIT, formatSettingsSummary } from '../format'
import type { AggregateSettingsInput } from '../types'

type Props = {
  settings: AggregateSettingsInput
  onSaved: (next: AggregateSettingsInput) => void
}

/** 設定画面（D-08・付記2-3）: 小標本閾値・挙動・欠損率警告閾値・加重設定を一元管理する。 */
export default function SettingsView({ settings, onSaved }: Props) {
  const [weighted, setWeighted] = useState(settings.weighted)
  const [smallNThreshold, setSmallNThreshold] = useState(String(settings.small_n_threshold))
  const [smallNMode, setSmallNMode] = useState<'warn' | 'suppress'>(settings.small_n_mode)
  const [missingRatePct, setMissingRatePct] = useState(
    String(Math.round(settings.missing_rate_threshold * 1000) / 10),
  )
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    setWeighted(settings.weighted)
    setSmallNThreshold(String(settings.small_n_threshold))
    setSmallNMode(settings.small_n_mode)
    setMissingRatePct(String(Math.round(settings.missing_rate_threshold * 1000) / 10))
  }, [settings])

  const onSave = async () => {
    setError('')
    setMessage('')
    const parsedN = Number(smallNThreshold)
    if (!Number.isInteger(parsedN) || parsedN < 1 || parsedN > 1000) {
      setError('小標本閾値は 1〜1000 の整数で入力してください。')
      return
    }
    const parsedPct = Number(missingRatePct)
    if (!Number.isFinite(parsedPct) || parsedPct < 0 || parsedPct > 100) {
      setError('欠損率警告閾値は 0〜100 の数値（%）で入力してください。')
      return
    }
    setBusy(true)
    try {
      const res = await updateSettings({
        weighted,
        small_n_threshold: parsedN,
        small_n_mode: smallNMode,
        missing_rate_threshold: Number((parsedPct / 100).toFixed(4)),
      })
      onSaved(res.settings)
      setMessage('設定を保存しました。保存後に実行する全画面の集計と今後の新規取り込みに反映されます。表示中の結果は再実行してください。')
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '設定の保存に失敗しました。入力値を確認してください。')
    } finally {
      setBusy(false)
    }
  }

  const onReset = async () => {
    setError('')
    setMessage('')
    setBusy(true)
    try {
      const res = await updateSettings(DEFAULT_APP_SETTINGS)
      onSaved(res.settings)
      setMessage('既定値（小標本閾値30・警告付き表示・欠損率警告10%・ウェイトバック集計）に戻しました。')
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '既定値への復元に失敗しました。')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel">
      <h2 className="panel-title">設定（小標本・欠損率・集計方式）</h2>
      <p>
        {SOURCE_CREDIT}。ここで保存した設定は利用者環境（<code>data_local/settings.json</code>）に永続化され、
        「地域比較」「人ベース」「時系列」「基本指標」の全画面と、CSVエクスポートおよびドリルダウンの抑制判定に共通適用されます。
      </p>

      <div className="notice-box" style={{ marginBottom: 14 }}>
        <strong>保存済みの現在の設定:</strong> {formatSettingsSummary(settings)}
      </div>

      <div className="step-box">
        <div className="detail-title">1. 小標本セルの閾値と挙動（D-08）</div>
        <p className="meta-note">
          有効回答数（構成比では該当件数）がこの閾値未満の値は、標本が小さく誤差が大きくなりやすいため、
          「警告を付けて表示」するか「数値を隠して表示抑制」するかを選べます。
          個票ドリルダウンでは、該当件数がこの閾値未満の場合は常に個票行を表示しません。
        </p>
        <div className="action-row">
          <label style={{ minWidth: 220 }}>
            小標本閾値（1〜1000の整数、既定: 30）
            <input
              type="number"
              min={1}
              max={1000}
              step={1}
              value={smallNThreshold}
              onChange={(e) => setSmallNThreshold(e.target.value)}
            />
          </label>
          <label style={{ minWidth: 280 }}>
            小標本セルの挙動（既定: 警告付き表示）
            <select
              value={smallNMode}
              onChange={(e) => setSmallNMode(e.target.value as 'warn' | 'suppress')}
            >
              <option value="warn">警告付き表示（数値と「小標本警告」を表示）</option>
              <option value="suppress">表示抑制（数値を隠して「表示抑制（標本不足）」と表示）</option>
            </select>
          </label>
        </div>
        <p className="meta-note" style={{ marginTop: 6 }}>
          例: 閾値が {smallNThreshold || '30'} の場合、有効回答が {smallNThreshold || '30'} 件未満の値は
          {smallNMode === 'suppress'
            ? '「表示抑制（標本不足）」として数値を表示せず、CSV出力でも値欄を空欄にします。'
            : '数値とあわせて「小標本警告」を付け、CSV出力のフラグ列にも記録します。'}
        </p>
      </div>

      <div className="step-box">
        <div className="detail-title">2. 欠損率警告の閾値（付記2-3）</div>
        <p className="meta-note">
          不明（-98）と空欄の割合（非加重・加重のどちらか高い方）がこの割合を超える項目に「欠損率警告」を付けます。
          地域比較・セグメント比較・時系列比較では、両群／両期の欠損率差がこの閾値を超える場合も注意フラグを付けます。
        </p>
        <div className="action-row">
          <label style={{ minWidth: 240 }}>
            欠損率警告閾値（0〜100%、既定: 10%）
            <input
              type="number"
              min={0}
              max={100}
              step={1}
              value={missingRatePct}
              onChange={(e) => setMissingRatePct(e.target.value)}
            />
          </label>
        </div>
        <p className="meta-note" style={{ marginTop: 6 }}>
          ※ 変更後の欠損率警告閾値は、保存後に実行するすべての集計に反映され（表示中の結果は再実行が必要です）、
          「データ管理」から新しく取り込むデータセットの取り込みレポート判定にも使われます。
          既に取り込み済みのレポートに記録された判定は自動再計算されません（必要に応じて再取り込みしてください）。
        </p>
      </div>

      <div className="step-box">
        <div className="detail-title">3. 集計方式（ウェイトバック／非加重）</div>
        <p className="meta-note">
          観光庁の公表値と同じ推計方式である「ウェイトバック集計」が標準です。
          オフにした場合は全画面で単純集計となり、結果とCSVに「非加重（参考）」フラグが付きます。
        </p>
        <div className="action-row" style={{ alignItems: 'center' }}>
          <label style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
            <input
              type="checkbox"
              checked={weighted}
              onChange={(e) => setWeighted(e.target.checked)}
            />
            <span>ウェイトバック集計を使う（標準・推奨）</span>
          </label>
        </div>
      </div>

      <div className="action-row" style={{ marginTop: 14 }}>
        <button type="button" className="btn-primary" onClick={onSave} disabled={busy}>
          {busy ? '保存中…' : '設定を保存'}
        </button>
        <button type="button" className="btn-ghost" onClick={onReset} disabled={busy}>
          既定値に戻す
        </button>
      </div>
      {message && <div className="message ok">{message}</div>}
      {error && <div className="message error">{error}</div>}
    </section>
  )
}
