/**
 * pages/Dashboard.tsx
 * メインダッシュボード
 */

import { useEffect, useState, useCallback } from 'react'
import { api, TrendRow, ExpenditureRow, SankeyData } from '@/api/client'
import { useStore } from '@/store/useStore'
import TrendChart from '@/components/charts/TrendChart'
import ExpenditureChart, { TreemapChart } from '@/components/charts/ExpenditureChart'
import SankeyChart from '@/components/charts/SankeyChart'

type MetricKey = 'avg_expenditure' | 'avg_nights'

export default function Dashboard() {
  const { filters, dmoName, setGlobalError } = useStore()
  const [trends,       setTrends]       = useState<TrendRow[]>([])
  const [expenditure,  setExpenditure]  = useState<ExpenditureRow[]>([])
  const [drillData,    setDrillData]    = useState<ExpenditureRow[] | null>(null)
  const [drillCat,     setDrillCat]     = useState<string | null>(null)
  const [sankey,       setSankey]       = useState<SankeyData>({ nodes: [], links: [] })
  const [loading,      setLoading]      = useState(false)
  const [metric,       setMetric]       = useState<MetricKey>('avg_expenditure')
  const [drillSegment, setDrillSegment] = useState<string | null>(null)

  const fetch = useCallback(async () => {
    setLoading(true)
    setGlobalError(null)
    const params = Object.fromEntries(
      Object.entries(filters).filter(([, v]) => v.length > 0)
    ) as Record<string, string[]>
    try {
      const [t, e, s] = await Promise.all([
        api.getTrends(params).catch(() => [] as TrendRow[]),
        api.getExpenditure(params).catch(() => [] as ExpenditureRow[]),
        api.getSankey(params).catch(() => ({ nodes: [], links: [] } as SankeyData)),
      ])
      setTrends(t)
      setExpenditure(e)
      setSankey(s)
    } catch (err) {
      setGlobalError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }, [filters, setGlobalError])

  useEffect(() => { fetch() }, [fetch])

  // ドリルダウン
  const handleCatClick = async (cat: string) => {
    const params = Object.fromEntries(
      Object.entries(filters).filter(([, v]) => v.length > 0)
    ) as Record<string, string[]>
    const drill = await api.getExpenditure(params, cat).catch(() => null)
    if (drill) { setDrillData(drill); setDrillCat(cat) }
    if (expenditure.length) setDrillSegment(expenditure[0].visitor_group as string)
  }

  return (
    <div className="p-6 space-y-6">
      {/* ヘッダー */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-gray-800">✈️ {dmoName}</h1>
          <p className="text-xs text-gray-500 mt-0.5">出典: 観光庁「インバウンド消費動向調査」個票データ</p>
        </div>
        <div className="flex gap-2 items-center">
          <label className="text-xs text-gray-600">指標:</label>
          <select
            className="input w-44 text-xs"
            value={metric}
            onChange={e => setMetric(e.target.value as MetricKey)}
          >
            <option value="avg_expenditure">1人当たり消費額（円）</option>
            <option value="avg_nights">平均宿泊数（泊）</option>
          </select>
          <button onClick={fetch} className="btn-primary text-xs" disabled={loading}>
            {loading ? '更新中…' : '🔄 更新'}
          </button>
        </div>
      </div>

      {/* 時系列 */}
      <section className="card">
        <h2 className="text-sm font-semibold text-gray-700 mb-3">📈 時系列動向</h2>
        {trends.length > 0
          ? <TrendChart
              data={trends}
              metric={metric}
              title={metric === 'avg_expenditure' ? '1人当たり総消費額（加重平均）' : '平均宿泊数（加重平均）'}
              yLabel={metric === 'avg_expenditure' ? '消費額（円）' : '宿泊数（泊）'}
            />
          : <EmptyState label="A1調査データをアップロードしてください" />
        }
      </section>

      {/* 費目別 & Treemap */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <section className="card">
          <h2 className="text-sm font-semibold text-gray-700 mb-3">
            📊 費目別消費構造
            <span className="text-xs text-gray-400 font-normal ml-2">（費目クリックで内訳表示）</span>
          </h2>
          {expenditure.length > 0
            ? <ExpenditureChart data={expenditure} onCategoryClick={handleCatClick} />
            : <EmptyState label="A1調査データをアップロードしてください" />
          }
        </section>

        <section className="card">
          <h2 className="text-sm font-semibold text-gray-700 mb-3">🗂 費目内訳（Treemap）</h2>
          {drillData && drillCat && drillSegment
            ? (
              <div>
                <div className="flex gap-2 mb-2">
                  {drillData.map(r => (
                    <button
                      key={r.visitor_group as string}
                      onClick={() => setDrillSegment(r.visitor_group as string)}
                      className={`text-xs px-2 py-1 rounded border ${drillSegment === r.visitor_group ? 'bg-brand-600 text-white border-brand-600' : 'border-gray-300 text-gray-600'}`}
                    >
                      {r.visitor_group as string}
                    </button>
                  ))}
                </div>
                <TreemapChart data={drillData} category={drillCat} segment={drillSegment} />
              </div>
            )
            : <EmptyState label="左グラフの費目バーをクリックすると内訳を表示します" />
          }
        </section>
      </div>

      {/* Sankey */}
      <section className="card">
        <h2 className="text-sm font-semibold text-gray-700 mb-3">🗺 周遊ルート（Sankey）</h2>
        <SankeyChart data={sankey} />
      </section>
    </div>
  )
}

function EmptyState({ label }: { label: string }) {
  return (
    <div className="py-16 text-center text-gray-400 text-sm border-2 border-dashed border-gray-200 rounded-lg">
      {label}
    </div>
  )
}
