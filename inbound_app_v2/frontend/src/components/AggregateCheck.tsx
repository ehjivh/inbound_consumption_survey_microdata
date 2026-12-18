import { useEffect, useState } from 'react'
import { fetchAggregateIndicators } from '../api'
import { SOURCE_CREDIT, datasetLabel, formatCell, type CellLike } from '../format'
import type { IngestDataset } from './DataManagement'

type Cell = CellLike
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


/** Phase 2 集計エンジンの最小確認画面。対比表・ランキングはPhase 3。 */
export default function AggregateCheck({ datasets }: { datasets: IngestDataset[] }) {
  const [datasetId, setDatasetId] = useState('')
  const [groupBy, setGroupBy] = useState('nationality')
  const [groups, setGroups] = useState<Group[]>([])
  const [message, setMessage] = useState('')

  useEffect(() => {
    if (!datasetId && datasets.length) setDatasetId(datasets[0].dataset_id)
  }, [datasets, datasetId])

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
      <h2 className="panel-title">基本指標（全体の姿を見る）</h2>
      <p>{SOURCE_CREDIT}。各値に有効回答数と無回答等の割合を併記します。</p>
      <div className="action-row">
        <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
          {datasets.map((d) => <option key={d.dataset_id} value={d.dataset_id}>{datasetLabel(d.dataset_id)}</option>)}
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
        <div className="table-wrap"><table>
          <thead>
            <tr><th>グループ</th>{ROWS.map(([key, label]) => <th key={key}>{label}</th>)}</tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={`${g.dataset_id}-${g.group.key}`}>
                <td>{g.group.label}</td>
                {ROWS.map(([key]) => <td key={key}>{formatCell(g.indicators[key])}</td>)}
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
    </section>
  )
}
