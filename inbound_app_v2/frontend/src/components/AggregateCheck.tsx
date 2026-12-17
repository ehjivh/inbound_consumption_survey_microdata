import { useEffect, useState } from 'react'
import { fetchAggregateIndicators, fetchIngestDatasets } from '../api'

type Cell = {
  value: number | null
  unit: string
  n_valid: number
  n_total: number
  missing_rate: number | null
  flags: string[]
}
type Group = {
  group: { key: string; label: string }
  dataset_id: string
  indicators: Record<string, Cell>
}

const ROWS: Array<[string, string]> = [
  ['visitors', '訪問者数（推計）'],
  ['avg_nights', '平均泊数'],
  ['spending_total_per_person', '1人当たり旅行支出'],
  ['spending_per_night', '1泊当たり支出'],
  ['repeater_rate', 'リピーター率'],
]

function format(cell?: Cell): string {
  if (!cell) return '-'
  if (cell.value === null) return cell.flags.join(' / ') || '算出不能'
  const v = cell.unit === '割合'
    ? `${(cell.value * 100).toFixed(1)}%`
    : Math.round(cell.value).toLocaleString('ja-JP')
  const missing = cell.missing_rate === null
    ? ''
    : ` 欠損${(cell.missing_rate * 100).toFixed(1)}%`
  return `${v}（n=${cell.n_valid}/${cell.n_total}${missing}）${cell.flags.length ? ' ' + cell.flags.join(' / ') : ''}`
}

/** Phase 2 集計エンジンの最小確認画面。対比表・ランキングはPhase 3。 */
export default function AggregateCheck() {
  const [datasets, setDatasets] = useState<string[]>([])
  const [datasetId, setDatasetId] = useState('')
  const [groupBy, setGroupBy] = useState('nationality')
  const [groups, setGroups] = useState<Group[]>([])
  const [message, setMessage] = useState('')

  useEffect(() => {
    fetchIngestDatasets()
      .then((data) => {
        const ids = (data.datasets ?? []).map((d: { dataset_id: string }) => d.dataset_id)
        setDatasets(ids)
        if (ids.length) setDatasetId(ids[0])
      })
      .catch(() => setMessage('取り込み済み一覧を取得できませんでした'))
  }, [])

  const onRun = async () => {
    try {
      const data = await fetchAggregateIndicators([datasetId], groupBy)
      setGroups(data.groups ?? [])
      setMessage(data.weighted_label ?? '')
    } catch {
      setMessage('集計に失敗しました。取り込み済みデータセットを確認してください')
    }
  }

  return (
    <section className="panel">
      <h2 className="panel-title">0.5 基本指標（ウェイトバック集計）</h2>
      <p>観光庁「インバウンド消費動向調査」個票データより算出。各値に有効nと欠損率を併記します。</p>
      <div className="action-row">
        <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
          {datasets.map((id) => <option key={id} value={id}>{id}</option>)}
        </select>
        <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
          <option value="none">全体</option>
          <option value="nationality">国籍・地域別</option>
          <option value="purpose">来訪目的別</option>
          <option value="prefecture">都道府県別</option>
        </select>
        <button className="btn-primary" onClick={onRun} disabled={!datasetId}>集計する</button>
        <span>{message}</span>
      </div>
      {groups.length > 0 && (
        <table>
          <thead>
            <tr><th>グループ</th>{ROWS.map(([key, label]) => <th key={key}>{label}</th>)}</tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={`${g.dataset_id}-${g.group.key}`}>
                <td>{g.group.label}</td>
                {ROWS.map(([key]) => <td key={key}>{format(g.indicators[key])}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
