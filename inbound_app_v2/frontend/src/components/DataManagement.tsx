import { useState } from 'react'
import {
  fetchIngestReport, registerIngestFolder, scanIngestFolder, uploadIngest,
} from '../api'
import { SOURCE_CREDIT, datasetLabel } from '../format'

type Candidate = {
  csv_path: string
  xlsx_path: string | null
  identity: { dataset_id: string | null; period_label: string | null; release: string | null; evidence: string[] }
}
export type IngestDataset = {
  dataset_id: string; rows: number; columns: number; updated_at: string; versions: unknown[]
}

type Props = {
  datasets: IngestDataset[]
  onChanged: () => Promise<void>
  onGoCompare: () => void
}

/** データ管理: 一覧、フォルダ取り込み、個別アップロード、取り込みレポート。 */
export default function DataManagement({ datasets, onChanged, onGoCompare }: Props) {
  const [folder, setFolder] = useState('')
  const [candidates, setCandidates] = useState<Candidate[]>([])
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set())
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

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError('')
    try { await fn() } catch (e: any) {
      setError(e?.response?.data?.detail ?? '処理に失敗しました。入力内容を確認してください。')
    } finally { setBusy(false) }
  }

  const onScan = () => run(async () => {
    const data = await scanIngestFolder(folder)
    setCandidates(data.candidates ?? [])
    setConfirmed(new Set())
    if (!(data.candidates ?? []).length) {
      setMessage('候補が見つかりませんでした。個票CSVと変数リストxlsxが入ったフォルダを指定してください。')
    }
  })
  const onRegister = () => run(async () => {
    const data = await registerIngestFolder(folder, Array.from(confirmed))
    setMessage(`${data.reports?.length ?? 0}件を取り込みました。「地域比較」タブで分析できます。`)
    setCandidates([]); setConfirmed(new Set())
    await onChanged()
  })
  const onUpload = () => run(async () => {
    if (!csvFile || !xlsxFile) {
      setError('個票CSVと変数リストxlsxの両方を選んでください。')
      return
    }
    await uploadIngest(csvFile, xlsxFile, survey, year, quarter)
    setMessage('取り込みました。「地域比較」タブで分析できます。')
    await onChanged()
  })
  const toggle = (id: string) => {
    const next = new Set(confirmed)
    if (next.has(id)) next.delete(id); else next.add(id)
    setConfirmed(next)
  }

  return (
    <section className="panel">
      <h2 className="panel-title">データ管理（調査データの取り込み）</h2>
      <p>{SOURCE_CREDIT}。個票データはこのPC内でのみ処理され、外部へ送信されません。
        観光庁からダウンロードした個票CSVと変数リスト（xlsx）を、期ごとに取り込んでください。</p>
      {datasets.length === 0 ? (
        <p>まだ取り込まれていません。下のどちらかの方法で取り込んでください。</p>
      ) : (
        <>
          <div className="table-wrap">
            <table><thead><tr><th>データ</th><th>回答者数</th><th>列数</th><th>取り込み回数</th><th>更新</th><th /></tr></thead>
              <tbody>{datasets.map((d) => (
                <tr key={d.dataset_id}>
                  <td>{datasetLabel(d.dataset_id)}</td>
                  <td>{d.rows.toLocaleString('ja-JP')}</td><td>{d.columns}</td>
                  <td>{d.versions.length}</td><td>{d.updated_at}</td>
                  <td><button onClick={() => run(async () =>
                    setReport(await fetchIngestReport(d.dataset_id)))}>取り込みレポート</button></td>
                </tr>))}
              </tbody></table>
          </div>
          <div className="action-row">
            <button className="btn-primary" onClick={onGoCompare}>地域比較へ進む</button>
          </div>
        </>
      )}
      {report && (
        <details open>
          <summary>取り込みレポート（{datasetLabel(report.dataset_id ?? '')}）</summary>
          <pre style={{ whiteSpace: 'pre-wrap' }}>{JSON.stringify(report, null, 2)}</pre>
        </details>
      )}

      <h3>方法1: ダウンロードしたフォルダごと取り込む</h3>
      <p>ダウンロードしたフォルダの場所（パス）を貼り付けて「判定する」を押すと、
        調査の種類と期を自動判定します。内容を確認してチェックしたものだけが取り込まれます。</p>
      <div className="action-row">
        <input value={folder} onChange={(e) => setFolder(e.target.value)}
          placeholder="フォルダのパス（例: C:\Users\...\インバウンド消費動向調査）" style={{ flex: 1 }} />
        <button className="btn-secondary" onClick={onScan} disabled={!folder || busy}>判定する</button>
        <button className="btn-primary" onClick={onRegister}
          disabled={confirmed.size === 0 || busy}>確認した期を取り込む</button>
      </div>
      {candidates.map((c) => (
        <label key={c.csv_path} style={{ display: 'block' }}>
          <input type="checkbox" disabled={!c.identity.dataset_id || !c.xlsx_path}
            checked={!!c.identity.dataset_id && confirmed.has(c.identity.dataset_id)}
            onChange={() => c.identity.dataset_id && toggle(c.identity.dataset_id)} />
          {c.identity.dataset_id ? datasetLabel(c.identity.dataset_id) : '判定不能'}
          （{c.identity.period_label ?? '-'} / {c.identity.release ?? '速報区分不明'}）
          {c.xlsx_path ? '' : ' ※変数リストが見つかりません'}
          <small> 判定根拠: {c.identity.evidence.join('、')}</small>
        </label>
      ))}

      <h3>方法2: ファイルを個別に選んで取り込む</h3>
      <div className="action-row">
        <label>個票CSV <input type="file" accept=".csv"
          onChange={(e) => setCsvFile(e.target.files?.[0] ?? null)} /></label>
        <label>変数リストxlsx <input type="file" accept=".xlsx"
          onChange={(e) => setXlsxFile(e.target.files?.[0] ?? null)} /></label>
        <select value={survey} onChange={(e) => setSurvey(e.target.value)}>
          <option value="A1">全国調査（A1）</option>
          <option value="B1">地域調査（B1）</option>
          <option value="B2">クルーズ調査（B2）</option>
        </select>
        <input type="number" value={year} style={{ width: 90 }}
          onChange={(e) => setYear(Number(e.target.value))} aria-label="年" />
        <select value={quarter} onChange={(e) => setQuarter(Number(e.target.value))}>
          <option value={1}>1-3月期</option><option value={2}>4-6月期</option>
          <option value={3}>7-9月期</option><option value={4}>10-12月期</option>
        </select>
        <button className="btn-primary" onClick={onUpload} disabled={busy}>取り込む</button>
      </div>
      {busy && <p>処理中です。大きなファイルでは時間がかかります…</p>}
      {message && <div className="message ok">{message}</div>}
      {error && <div className="message error">{error}</div>}
    </section>
  )
}
