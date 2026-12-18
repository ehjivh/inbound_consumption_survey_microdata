import { useState } from 'react'
import {
  detectIngest, fetchIngestReport, isTauriEnvironment, pickFolderInTauri,
  registerIngestFolder, scanIngestFolder, uploadIngest,
} from '../api'
import { SOURCE_CREDIT, datasetLabel } from '../format'
import type { AggregateSettingsInput } from '../types'
import SettingsBar from './SettingsBar'

type Candidate = {
  csv_path: string
  xlsx_path: string | null
  identity: {
    dataset_id: string | null
    period_label: string | null
    release: string | null
    evidence: string[]
  }
}
export type IngestDataset = {
  dataset_id: string
  rows: number
  columns: number
  updated_at: string
  versions: unknown[]
}

type Props = {
  datasets: IngestDataset[]
  settings: AggregateSettingsInput
  onOpenSettings: () => void
  onChanged: () => Promise<void>
  onGoCompare: () => void
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '-'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('ja-JP')
}

function highMissingVariables(report: any): Array<{ name: string; b: any }> {
  const byVar = report?.missing_by_variable ?? {}
  return Object.entries(byVar)
    .map(([name, b]) => ({ name, b: b as any }))
    .filter(({ b }) => Boolean(b?.warning))
    .sort((a, b) => {
      const ra = Math.max(a.b?.missing_rate ?? -1, a.b?.missing_rate_weighted ?? -1)
      const rb = Math.max(b.b?.missing_rate ?? -1, b.b?.missing_rate_weighted ?? -1)
      return rb - ra
    })
}

/** データ管理: 一覧、フォルダ取り込み、個別アップロード、取り込みレポート。 */
export default function DataManagement({ datasets, settings, onOpenSettings, onChanged, onGoCompare }: Props) {
  const [folder, setFolder] = useState('')
  const [candidates, setCandidates] = useState<Candidate[]>([])
  const [confirmedPaths, setConfirmedPaths] = useState<Set<string>>(new Set())
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [report, setReport] = useState<any>(null)
  // 個別アップロード
  const [csvFile, setCsvFile] = useState<File | null>(null)
  const [xlsxFile, setXlsxFile] = useState<File | null>(null)
  const [survey, setSurvey] = useState('A1')
  const [year, setYear] = useState(2024)
  const [quarter, setQuarter] = useState(2)
  const [release, setRelease] = useState('')
  const [detectNote, setDetectNote] = useState('')

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(''); setMessage('')
    try { await fn() } catch (e: any) {
      setError(e?.response?.data?.detail ?? '処理に失敗しました。入力内容を確認してください。')
    } finally { setBusy(false) }
  }

  const runDetect = async (nextCsv: File | null, nextXlsx: File | null) => {
    if (!nextCsv && !nextXlsx) {
      setDetectNote('')
      return
    }
    try {
      const detected = await detectIngest(nextCsv?.name ?? '', nextXlsx?.name ?? '')
      if (detected.survey) setSurvey(detected.survey)
      if (detected.year) setYear(Number(detected.year))
      if (detected.quarter) setQuarter(Number(detected.quarter))
      setRelease(detected.release ?? '')
      const ev: string[] = detected.evidence ?? []
      if (ev.length > 0) {
        setDetectNote(`ファイル名から自動判定しました（${ev.join('、')}）。内容を確認してから「取り込む」を押してください。`)
      } else {
        setDetectNote('ファイル名から調査種別・期を自動判定できませんでした。調査種別・年・四半期・速報区分を手動で確認してください。')
      }
    } catch {
      setDetectNote('自動判定に失敗しました。調査種別・年・四半期・速報区分を手動で確認してください。')
    }
  }

  const onScan = () => run(async () => {
    const data = await scanIngestFolder(folder)
    setCandidates(data.candidates ?? [])
    setConfirmedPaths(new Set())
    if (!(data.candidates ?? []).length) {
      setMessage('候補が見つかりませんでした。個票CSVと変数リストxlsxが入ったフォルダを指定してください。')
    }
  })
  const onRegister = () => run(async () => {
    const selected = candidates.filter((c) => confirmedPaths.has(c.csv_path))
    const ids = Array.from(new Set(
      selected.map((c) => c.identity.dataset_id).filter(Boolean) as string[]))
    const paths = selected.map((c) => c.csv_path)
    const data = await registerIngestFolder(folder, ids, paths)
    setMessage(`${data.reports?.length ?? 0}件を取り込みました。「地域比較」タブで分析できます。`)
    setCandidates([]); setConfirmedPaths(new Set())
    await onChanged()
  })
  const onUpload = () => run(async () => {
    if (!csvFile || !xlsxFile) {
      setError('個票CSVと変数リストxlsxの両方を選んでください。')
      return
    }
    const res = await uploadIngest(csvFile, xlsxFile, survey, year, quarter, release || undefined)
    if (res?.report) setReport(res.report)
    setMessage(`${datasetLabel(res?.report?.dataset_id ?? `${survey}_${year}Q${quarter}`)}を取り込みました。「地域比較」タブで分析できます。`)
    await onChanged()
  })
  const toggle = (csvPath: string) => {
    const next = new Set(confirmedPaths)
    if (next.has(csvPath)) next.delete(csvPath); else next.add(csvPath)
    setConfirmedPaths(next)
  }

  const highMissing = report ? highMissingVariables(report) : []
  const colMatch = report && report.columns === report.expected_columns
    && (report.missing_columns?.length ?? 0) === 0
    && (report.extra_columns?.length ?? 0) === 0

  return (
    <section className="panel">
      <h2 className="panel-title">データ管理（調査データの取り込み）</h2>
      <p>{SOURCE_CREDIT}。個票データはこのPC内でのみ処理され、外部へ送信されません。
        観光庁からダウンロードした個票CSVと変数リスト（xlsx）を、期ごとに取り込んでください。</p>
      <SettingsBar
        settings={settings}
        onOpenSettings={onOpenSettings}
        note="新規取り込み時の欠損率警告閾値に適用されます。取り込み済みレポートの判定は取り込み時点の閾値のまま保持されます"
      />
      {datasets.length === 0 ? (
        <p>まだ取り込まれていません。下のどちらかの方法で取り込んでください。</p>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table-compact">
              <thead><tr><th>データ</th><th>回答者数</th><th>列数</th><th>取り込み回数</th><th>更新日時</th><th /></tr></thead>
              <tbody>{datasets.map((d) => (
                <tr key={d.dataset_id}>
                  <td>{datasetLabel(d.dataset_id)}</td>
                  <td>{d.rows.toLocaleString('ja-JP')}人</td><td>{d.columns}</td>
                  <td>{d.versions.length}</td><td>{formatDateTime(d.updated_at)}</td>
                  <td><button className="btn-ghost" onClick={() => run(async () =>
                    setReport(await fetchIngestReport(d.dataset_id)))}>取り込みレポート</button></td>
                </tr>))}
              </tbody>
            </table>
          </div>
          <div className="action-row">
            <button className="btn-primary" onClick={onGoCompare}>地域比較へ進む</button>
          </div>
        </>
      )}
      {report && (
        <div className="detail-panel" style={{ marginTop: 14 }}>
          <div className="detail-title">
            取り込みレポート要約（{datasetLabel(report.dataset_id ?? '')}
            {report.identity?.release ? `・${report.identity.release}` : ''}）
          </div>
          <p className="meta-note">
            回答者数: {(report.rows ?? 0).toLocaleString('ja-JP')}人／
            列数: {report.columns ?? '-'}列（変数リスト期待列数: {report.expected_columns ?? '-'}列、
            {colMatch ? '一致' : `欠落${report.missing_columns?.length ?? 0}件・追加${report.extra_columns?.length ?? 0}件`}）／
            取り込み日時: {formatDateTime(report.ingested_at)}
          </p>
          {report.imputation_note && (
            <p className="meta-note">補完注記: {report.imputation_note}</p>
          )}
          {(report.missing_columns?.length ?? 0) > 0 && (
            <p className="message error">
              変数リストにありCSVにない列（{report.missing_columns.length}件）:
              {' '}{report.missing_columns.slice(0, 10).join('、')}
              {report.missing_columns.length > 10 ? ' ほか' : ''}
            </p>
          )}
          {(report.extra_columns?.length ?? 0) > 0 && (
            <p className="meta-note">
              変数リストにないCSV列（{report.extra_columns.length}件・保持済み）:
              {' '}{report.extra_columns.slice(0, 10).join('、')}
              {report.extra_columns.length > 10 ? ' ほか' : ''}
            </p>
          )}
          {(report.warnings?.length ?? 0) > 0 ? (
            <ul>
              {report.warnings.map((w: string) => (
                <li key={w} className="message error">{w}</li>
              ))}
            </ul>
          ) : (
            <p className="message ok">取り込み上の警告はありません。</p>
          )}
          {highMissing.length > 0 && (
            <>
              <p className="meta-note">
                欠損率が取り込み時点の閾値（{((report.missing_rate_threshold ?? 0.1) * 100).toFixed(1)}%）を超えた主な列
                （全{highMissing.length}件中 上位{Math.min(15, highMissing.length)}件。
                設定変更後にこのレポートへ反映したい場合は、同じ期を再取り込みしてください）:
              </p>
              <div className="table-wrap detail-table-wrap">
                <table className="table-compact">
                  <thead>
                    <tr>
                      <th>変数名</th><th>有効n</th><th>不明n</th><th>非該当n</th><th>空欄n</th>
                      <th>欠損率（非加重）</th><th>欠損率（加重）</th>
                    </tr>
                  </thead>
                  <tbody>
                    {highMissing.slice(0, 15).map(({ name, b }) => (
                      <tr key={name}>
                        <td>{name}</td>
                        <td>{(b.n_valid ?? 0).toLocaleString('ja-JP')}</td>
                        <td>{(b.n_unknown ?? 0).toLocaleString('ja-JP')}</td>
                        <td>{(b.n_not_applicable ?? 0).toLocaleString('ja-JP')}</td>
                        <td>{(b.n_blank ?? 0).toLocaleString('ja-JP')}</td>
                        <td>{b.missing_rate != null ? `${(b.missing_rate * 100).toFixed(1)}%` : '-'}</td>
                        <td>{b.missing_rate_weighted != null ? `${(b.missing_rate_weighted * 100).toFixed(1)}%` : '-'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          <details style={{ marginTop: 8 }}>
            <summary>詳細JSONを開く（技術確認用）</summary>
            <pre style={{ whiteSpace: 'pre-wrap', maxHeight: 300, overflow: 'auto' }}>
              {JSON.stringify(report, null, 2)}
            </pre>
          </details>
        </div>
      )}

      <h3>方法1: ダウンロードしたフォルダごと取り込む</h3>
      <p>ダウンロードしたフォルダの場所（パス）を貼り付けて「判定する」を押すと、
        調査の種類と期を自動判定します。内容を確認してチェックしたものだけが取り込まれます。</p>
      <div className="action-row">
        <input value={folder} onChange={(e) => setFolder(e.target.value)}
          placeholder="フォルダのパス（例: C:\Users\...\インバウンド消費動向調査）" style={{ flex: 1 }} />
        {isTauriEnvironment() && (
          <button
            type="button"
            className="btn-ghost"
            disabled={busy}
            onClick={() => run(async () => {
              const picked = await pickFolderInTauri()
              if (picked) setFolder(picked)
            })}
          >
            フォルダを選択
          </button>
        )}
        <button className="btn-secondary" onClick={onScan} disabled={!folder || busy}>判定する</button>
        <button className="btn-primary" onClick={onRegister}
          disabled={confirmedPaths.size === 0 || busy}>確認した期を取り込む</button>
      </div>
      {candidates.map((c) => (
        <label key={c.csv_path} style={{ display: 'block', marginTop: 6 }}>
          <input type="checkbox" disabled={!c.identity.dataset_id || !c.xlsx_path}
            checked={confirmedPaths.has(c.csv_path)}
            onChange={() => toggle(c.csv_path)} />
          {' '}
          {c.identity.dataset_id ? datasetLabel(c.identity.dataset_id) : '判定不能'}
          （{c.identity.period_label ?? '-'} / {c.identity.release ?? '速報区分不明'}）
          {c.xlsx_path ? '' : ' ※変数リストが見つかりません'}
          <small> 判定根拠: {c.identity.evidence.join('、') || 'なし'}</small>
        </label>
      ))}

      <h3>方法2: ファイルを個別に選んで取り込む</h3>
      <p className="meta-note">CSV・変数リストを選ぶと、ファイル名から調査種別・期・速報区分を自動判定します。内容を確認・修正してから「取り込む」を押してください。</p>
      <div className="action-row">
        <label>個票CSV <input type="file" accept=".csv"
          onChange={(e) => {
            const next = e.target.files?.[0] ?? null
            setCsvFile(next)
            void runDetect(next, xlsxFile)
          }} /></label>
        <label>変数リストxlsx <input type="file" accept=".xlsx"
          onChange={(e) => {
            const next = e.target.files?.[0] ?? null
            setXlsxFile(next)
            void runDetect(csvFile, next)
          }} /></label>
        <label>調査種別
          <select value={survey} onChange={(e) => setSurvey(e.target.value)}>
            <option value="A1">全国調査（A1）</option>
            <option value="B1">地域調査（B1）</option>
            <option value="B2">クルーズ調査（B2）</option>
          </select>
        </label>
        <label>年
          <input type="number" value={year} min={2000} max={2100} style={{ width: 90 }}
            onChange={(e) => setYear(Number(e.target.value))} aria-label="年" />
        </label>
        <label>四半期
          <select value={quarter} onChange={(e) => setQuarter(Number(e.target.value))}>
            <option value={1}>1-3月期</option><option value={2}>4-6月期</option>
            <option value={3}>7-9月期</option><option value={4}>10-12月期</option>
          </select>
        </label>
        <label>速報区分
          <select value={release} onChange={(e) => setRelease(e.target.value)}>
            <option value="">未指定（不明）</option>
            <option value="1次速報">1次速報</option>
            <option value="2次速報">2次速報</option>
            <option value="確報">確報</option>
          </select>
        </label>
        <button className="btn-primary" onClick={onUpload} disabled={busy || !csvFile || !xlsxFile}>
          取り込む
        </button>
      </div>
      {detectNote && <p className="meta-note">{detectNote}</p>}
      {busy && <p>処理中です。大きなファイルでは時間がかかります…</p>}
      {message && <div className="message ok">{message}</div>}
      {error && <div className="message error">{error}</div>}
    </section>
  )
}
