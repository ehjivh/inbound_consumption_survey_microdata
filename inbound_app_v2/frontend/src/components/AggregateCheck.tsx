import { useEffect, useState } from 'react'
import { fetchAggregateIndicators } from '../api'
import { SOURCE_CREDIT, datasetLabel, formatCell, type CellLike } from '../format'
import type { IngestDataset } from './DataManagement'

type Cell = CellLike
type Group = {
  group: { key: string; label: string }
  dataset_id: string
  note?: string
  indicators: Record<string, Cell>
}

const BASE_ROWS: Array<[string, string]> = [
  ['visitors', '訪問者数（推計）'],
  ['avg_nights', '平均泊数'],
  ['spending_total_per_person', '1人当たり旅行支出'],
  ['spending_per_night', '1泊当たり支出'],
  ['repeater_rate', 'リピーター率'],
]

/** 基本指標画面: ウェイトバック集計の主要指標をグループ別に確認する。 */
export default function AggregateCheck({ datasets }: { datasets: IngestDataset[] }) {
  const [datasetId, setDatasetId] = useState('')
  const [groupBy, setGroupBy] = useState('nationality')
  const [groups, setGroups] = useState<Group[]>([])
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!datasetId && datasets.length) setDatasetId(datasets[0].dataset_id)
  }, [datasets, datasetId])

  const onRun = async () => {
    setBusy(true); setError(''); setMessage('')
    try {
      const data = await fetchAggregateIndicators([datasetId], groupBy)
      setGroups(data.groups ?? [])
      setMessage(data.weighted_label ?? '')
    } catch (e: any) {
      setError(e?.response?.data?.detail
        ?? '集計に失敗しました。取り込み済みデータセットを確認してください。')
    } finally {
      setBusy(false)
    }
  }

  const showVisitRate = groupBy === 'prefecture'
    || groups.some((g) => g.indicators?.visit_rate?.value != null)
  const columns: Array<[string, string]> = showVisitRate
    ? [BASE_ROWS[0], ['visit_rate', '訪問率'], ...BASE_ROWS.slice(1)]
    : BASE_ROWS
  const uniqueNotes = Array.from(new Set(groups.map((g) => g.note).filter(Boolean) as string[]))

  return (
    <section className="panel">
      <h2 className="panel-title">基本指標（全体の姿を見る）</h2>
      <p>{SOURCE_CREDIT}。各値に有効回答数・無回答等の割合・小標本や欠損率の警告を併記します。</p>
      {datasets.length === 0 && (
        <p className="message error">先に「データ管理」タブで調査データを取り込んでください。</p>
      )}
      <div className="action-row">
        <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)} aria-label="データセット">
          {datasets.map((d) => <option key={d.dataset_id} value={d.dataset_id}>{datasetLabel(d.dataset_id)}</option>)}
        </select>
        <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)} aria-label="集計単位">
          <option value="none">全体</option>
          <option value="nationality">国籍・地域別</option>
          <option value="purpose">来訪目的別</option>
          <option value="prefecture">都道府県別</option>
        </select>
        <button className="btn-primary" onClick={onRun} disabled={!datasetId || busy}>
          {busy ? '集計中…' : '集計する'}
        </button>
        {message && <span className="meta-note">{message}</span>}
      </div>
      {error && <div className="message error">{error}</div>}
      {uniqueNotes.map((n) => (
        <p key={n} className="meta-note" style={{ marginTop: 8 }}>{n}</p>
      ))}
      {groups.length > 0 && (
        <div className="table-wrap" style={{ marginTop: 10 }}>
          <table>
            <thead>
              <tr>
                <th>グループ</th>
                {columns.map(([key, label]) => <th key={key}>{label}</th>)}
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={`${g.dataset_id}-${g.group.key}`}>
                  <td>
                    {g.group.label}
                    {uniqueNotes.length > 1 && g.note && (
                      <div className="meta-note">{g.note}</div>
                    )}
                  </td>
                  {columns.map(([key]) => {
                    const cell = g.indicators?.[key]
                    const flags = (cell?.flags ?? []).filter((f) =>
                      !(cell?.value == null && f === '表示抑制（標本不足）'))
                    return (
                      <td key={key}>
                        <div>{formatCell(cell)}</div>
                        {flags.length > 0 && (
                          <div className="flag-warn">{flags.join(' / ')}</div>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
