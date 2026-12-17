import { useEffect, useState } from 'react'
import { fetchIngestDatasets, scanIngestFolder, registerIngestFolder } from '../api'

type Candidate = {
  csv_path: string
  xlsx_path: string | null
  identity: { dataset_id: string | null; period_label: string | null; release: string | null; evidence: string[] }
}
type Dataset = { dataset_id: string; rows: number; columns: number; updated_at: string; versions: unknown[] }

/** Phase 1 データ管理画面の骨格: 一覧、フォルダ走査、判定確認、取り込み。 */
export default function DataManagement() {
  const [datasets, setDatasets] = useState<Dataset[]>([])
  const [folder, setFolder] = useState('')
  const [candidates, setCandidates] = useState<Candidate[]>([])
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set())
  const [message, setMessage] = useState('')

  const reload = async () => {
    const data = await fetchIngestDatasets()
    setDatasets(data.datasets ?? [])
  }
  useEffect(() => { reload().catch(() => setMessage('取り込み済み一覧を取得できませんでした')) }, [])

  const onScan = async () => {
    const data = await scanIngestFolder(folder)
    setCandidates(data.candidates ?? [])
    setConfirmed(new Set())
  }
  const onRegister = async () => {
    const data = await registerIngestFolder(folder, Array.from(confirmed))
    setMessage(`${data.reports?.length ?? 0}件を取り込みました`)
    await reload()
  }
  const toggle = (id: string) => {
    const next = new Set(confirmed)
    if (next.has(id)) next.delete(id); else next.add(id)
    setConfirmed(next)
  }

  return (
    <section className="panel">
      <h2 className="panel-title">0. データ管理（期×調査の取り込み）</h2>
      <p>観光庁「インバウンド消費動向調査」個票データより算出。個票はこのPC内でのみ処理されます。</p>
      {datasets.length === 0 ? <p>取り込み済みデータセットはありません。</p> : (
        <table><thead><tr><th>データセット</th><th>行数</th><th>列数</th><th>版</th><th>更新</th></tr></thead>
          <tbody>{datasets.map((d) => (
            <tr key={d.dataset_id}><td>{d.dataset_id}</td><td>{d.rows}</td><td>{d.columns}</td>
              <td>{d.versions.length}</td><td>{d.updated_at}</td></tr>))}
          </tbody></table>
      )}
      <div className="action-row">
        <input value={folder} onChange={(e) => setFolder(e.target.value)}
          placeholder="ダウンロード済みフォルダのパス" style={{ flex: 1 }} />
        <button className="btn-secondary" onClick={onScan} disabled={!folder}>判定する</button>
        <button className="btn-primary" onClick={onRegister} disabled={confirmed.size === 0}>確認した期を取り込む</button>
      </div>
      {candidates.map((c) => (
        <label key={c.csv_path} style={{ display: 'block' }}>
          <input type="checkbox" disabled={!c.identity.dataset_id || !c.xlsx_path}
            checked={!!c.identity.dataset_id && confirmed.has(c.identity.dataset_id)}
            onChange={() => c.identity.dataset_id && toggle(c.identity.dataset_id)} />
          {c.identity.dataset_id ?? '判定不能'}（{c.identity.period_label ?? '-'} / {c.identity.release ?? '速報区分不明'}）
          {' '}{c.csv_path}{c.xlsx_path ? '' : ' ※変数リストなし'}
          <small> {c.identity.evidence.join('、')}</small>
        </label>
      ))}
      {message && <div className="message ok">{message}</div>}
    </section>
  )
}
