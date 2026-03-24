/**
 * pages/Dashboard.tsx
 * メインダッシュボード
 */

import { useEffect, useState, useCallback } from 'react'
import {
  api,
  TrendRow,
  ExpenditureRow,
  SankeyData,
  SenshuFlowData,
  CoOccurrenceData,
  PersonaSampleRecord,
} from '@/api/client'
import { useStore } from '@/store/useStore'
import TrendChart from '@/components/charts/TrendChart'
import ExpenditureChart, { TreemapChart } from '@/components/charts/ExpenditureChart'
import SankeyChart from '@/components/charts/SankeyChart'
import SenshuFlowChart from '@/components/charts/SenshuFlowChart'
import ExpenditureNetwork from '@/components/charts/ExpenditureNetwork'
import PersonaCardView from '@/components/PersonaCardView'

type MetricKey = 'avg_expenditure' | 'avg_nights'

export default function Dashboard() {
  const { filters, dmoName, setGlobalError } = useStore()
  const [trends,          setTrends]          = useState<TrendRow[]>([])
  const [expenditure,     setExpenditure]     = useState<ExpenditureRow[]>([])
  const [drillData,       setDrillData]       = useState<ExpenditureRow[] | null>(null)
  const [drillCat,        setDrillCat]        = useState<string | null>(null)
  const [sankey,          setSankey]          = useState<SankeyData>({ nodes: [], links: [] })
  const [drillSankey,     setDrillSankey]     = useState<SankeyData | null>(null)
  const [focusNode,       setFocusNode]       = useState<string | null>(null)
  const [senshuFlow,      setSenshuFlow]      = useState<SenshuFlowData | null>(null)
  const [loading,         setLoading]         = useState(false)
  const [drillSankeyLoad, setDrillSankeyLoad] = useState(false)
  const [metric,          setMetric]          = useState<MetricKey>('avg_expenditure')
  const [drillSegment,    setDrillSegment]    = useState<string | null>(null)
  const [selectedSegment, setSelectedSegment] = useState<string>('その他')
  const [coOccurrence,    setCoOccurrence]    = useState<CoOccurrenceData>({ nodes: [], edges: [] })
  const [personaRecords,  setPersonaRecords]  = useState<PersonaSampleRecord[]>([])
  const [microLoading,    setMicroLoading]    = useState(false)

  const fetch = useCallback(async () => {
    setLoading(true)
    setGlobalError(null)
    const params = Object.fromEntries(
      Object.entries(filters).filter(([, v]) => v.length > 0)
    ) as Record<string, string[]>
    try {
      const [t, e, s, sf] = await Promise.all([
        api.getTrends(params).catch(() => [] as TrendRow[]),
        api.getExpenditure(params).catch(() => [] as ExpenditureRow[]),
        api.getSankey(params).catch(() => ({ nodes: [], links: [] } as SankeyData)),
        api.getSenshuFlow(params).catch(() => null),
      ])
      setTrends(t)
      setExpenditure(e)
      setSankey(s)
      setSenshuFlow(sf)

      const segmentCandidates = [...new Set(t.map(r => r.visitor_group).filter(Boolean))]
      if (segmentCandidates.length > 0 && !segmentCandidates.includes(selectedSegment)) {
        setSelectedSegment(segmentCandidates[0])
      }

      // フィルタ変更時はドリルダウンをリセット
      setFocusNode(null)
      setDrillSankey(null)
    } catch (err) {
      setGlobalError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }, [filters, selectedSegment, setGlobalError])

  useEffect(() => { fetch() }, [fetch])

  useEffect(() => {
    const params = Object.fromEntries(
      Object.entries(filters).filter(([, v]) => v.length > 0)
    ) as Record<string, string[]>

    if (!selectedSegment) {
      setCoOccurrence({ nodes: [], edges: [] })
      setPersonaRecords([])
      return
    }

    const run = async () => {
      setMicroLoading(true)
      try {
        const [co, ps] = await Promise.all([
          api.getCoOccurrence(params, selectedSegment).catch(() => ({ nodes: [], edges: [] })),
          api.getPersonaSample(params, selectedSegment, 5).catch(() => ({ records: [] })),
        ])
        setCoOccurrence(co)
        setPersonaRecords(ps.records ?? [])
      } finally {
        setMicroLoading(false)
      }
    }
    run()
  }, [filters, selectedSegment])

  // ドリルダウン（既存の支出データをそのままTreemapに渡す）
  const handleCatClick = (cat: string, seg?: string) => {
    setDrillData(expenditure)
    setDrillCat(cat)
    setDrillSegment(seg ?? (expenditure.length ? expenditure[0].visitor_group as string : null))
  }

  // Sankey ノードクリック → そのノードを通過するリンクのみ取得
  const handleNodeClick = async (node: string) => {
    if (focusNode === node) {
      // 同じノードを再クリック → リセット
      setFocusNode(null)
      setDrillSankey(null)
      return
    }
    setFocusNode(node)
    setDrillSankeyLoad(true)
    const params = Object.fromEntries(
      Object.entries(filters).filter(([, v]) => v.length > 0)
    ) as Record<string, string[]>
    const result = await api.getSankey(params, node).catch(() => null)
    setDrillSankey(result)
    setDrillSankeyLoad(false)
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
            ? <ExpenditureChart data={expenditure} onCategoryClick={(cat, seg) => handleCatClick(cat, seg)} />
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
        <h2 className="text-sm font-semibold text-gray-700 mb-1">🗺 周遊ルート（Sankey）</h2>
        <p className="text-xs text-gray-400 mb-3">ノードをクリックするとその場所を通過するルートを詳細表示します。再クリックで解除。</p>
        <SankeyChart
          data={sankey}
          onNodeClick={handleNodeClick}
          focusNode={focusNode}
        />
        {/* ドリルダウン詳細 */}
        {focusNode && (
          <div className="mt-4 border-t pt-4">
            <div className="flex items-center gap-3 mb-2">
              <span className="text-sm font-semibold text-gray-700">📍 {focusNode} 経由ルート詳細</span>
              <button
                onClick={() => { setFocusNode(null); setDrillSankey(null) }}
                className="text-xs text-gray-400 hover:text-gray-600 border border-gray-300 px-2 py-0.5 rounded"
              >✕ 解除</button>
              {drillSankeyLoad && <span className="text-xs text-gray-400">読み込み中…</span>}
            </div>
            {drillSankey && drillSankey.nodes.length > 0
              ? <SankeyChart
                  data={drillSankey}
                  title={`${focusNode} 経由ルート`}
                  focusNode={focusNode}
                />
              : !drillSankeyLoad && <p className="text-gray-400 text-sm">このノードを通過するルートが見つかりません</p>
            }
          </div>
        )}
      </section>

      {/* 泉州地域 前後フロー */}
      <section className="card">
        <h2 className="text-sm font-semibold text-gray-700 mb-1">📍 泉州地域 立ち寄り前後フロー</h2>
        <p className="text-xs text-gray-400 mb-3">泉州地域を訪れた旅行者が、直前・直後にどこを訪問していたかを集計（B1調査・推計値）</p>
        {senshuFlow
          ? <SenshuFlowChart data={senshuFlow} />
          : <EmptyState label="B1調査データをアップロードしてください" />
        }
      </section>

      {/* ミクロ分析 */}
      <section className="card space-y-4">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-gray-700 mb-1">🧩 ミクロ消費パターン分析</h2>
            <p className="text-xs text-gray-400">共起ネットワークと個票サンプルで、具体的な消費行動を可視化</p>
          </div>
          <div className="flex items-center gap-2">
            <label className="text-xs text-gray-600">対象セグメント:</label>
            <select
              className="input w-56 text-xs"
              value={selectedSegment}
              onChange={(e) => setSelectedSegment(e.target.value)}
            >
              {[...new Set(trends.map(r => r.visitor_group))].map((seg) => (
                <option key={seg} value={seg}>{seg}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 2xl:grid-cols-2 gap-6">
          <section className="rounded-xl border border-slate-200 p-3">
            <h3 className="text-xs font-semibold text-slate-700 mb-2">品目間の共起ネットワーク</h3>
            <ExpenditureNetwork
              data={coOccurrence}
              title={`${selectedSegment} の同時購入ネットワーク`}
            />
          </section>

          <section className="rounded-xl border border-slate-200 p-3">
            <h3 className="text-xs font-semibold text-slate-700 mb-2">個票ペルソナ（ランダム5件）</h3>
            <PersonaCardView records={personaRecords} loading={microLoading} />
          </section>
        </div>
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
