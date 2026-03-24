import { Fragment, useEffect, useMemo, useState } from 'react'
import Plot from 'react-plotly.js'
import {
  api,
  DataDictionaryItem,
  DictionaryStatsResponse,
  OverviewCompositionResponse,
  OverviewPrefecturesResponse,
  OverviewTrendsResponse,
} from '@/api/client'

export default function DataOverview() {
  const [tab, setTab] = useState<'macro' | 'dictionary'>('macro')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [trends, setTrends] = useState<OverviewTrendsResponse>({ data: [] })
  const [composition, setComposition] = useState<OverviewCompositionResponse>({ nationality: [], purpose: [] })
  const [prefectures, setPrefectures] = useState<OverviewPrefecturesResponse>({ data: [] })
  const [dictionary, setDictionary] = useState<DataDictionaryItem[]>([])
  const [dictStatsA1, setDictStatsA1] = useState<DictionaryStatsResponse>({ source: 'A1', variables: [] })
  const [dictStatsB1, setDictStatsB1] = useState<DictionaryStatsResponse>({ source: 'B1', variables: [] })

  const [query, setQuery] = useState('')
  const [expandedVar, setExpandedVar] = useState<string | null>(null)

  useEffect(() => {
    const run = async () => {
      setLoading(true)
      setError(null)
      try {
        const [t, c, p, d, dsA1, dsB1] = await Promise.all([
          api.getOverviewTrends(),
          api.getOverviewComposition(),
          api.getOverviewPrefectures(),
          api.getOverviewDictionary(),
          api.getOverviewDictionaryStats('A1', 6, 8),
          api.getOverviewDictionaryStats('B1', 6, 8),
        ])
        setTrends(t)
        setComposition(c)
        setPrefectures(p)
        setDictionary(d.items)
        setDictStatsA1(dsA1)
        setDictStatsB1(dsB1)
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setLoading(false)
      }
    }
    run()
  }, [])

  const nationalityMap = useMemo(() => {
    const row = dictionary.find((r) => r.variable === '国籍･地域_c' && r.source === 'A1')
    return Object.fromEntries((row?.categories ?? []).map((c) => [c.code, c.label])) as Record<string, string>
  }, [dictionary])

  const purposeMap = useMemo(() => {
    const row = dictionary.find((r) => r.variable === 'B1' && r.source === 'A1')
    return Object.fromEntries((row?.categories ?? []).map((c) => [c.code, c.label])) as Record<string, string>
  }, [dictionary])

  const filteredDict = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return dictionary
    return dictionary.filter((r) =>
      r.variable.toLowerCase().includes(q) ||
      r.label.toLowerCase().includes(q) ||
      r.type.toLowerCase().includes(q) ||
      r.source.toLowerCase().includes(q)
    )
  }, [dictionary, query])

  const dictSummary = useMemo(() => {
    const bySource: Record<string, number> = {}
    const byType: Record<string, number> = {}
    const catRich = dictionary
      .map((d) => ({
        variable: `${d.source}:${d.variable}`,
        label: d.label || d.variable,
        count: d.categories.length,
      }))
      .filter((d) => d.count > 0)
      .sort((a, b) => b.count - a.count)
      .slice(0, 15)

    dictionary.forEach((d) => {
      bySource[d.source] = (bySource[d.source] ?? 0) + 1
      byType[d.type || '不明'] = (byType[d.type || '不明'] ?? 0) + 1
    })

    return {
      total: dictionary.length,
      withCategories: dictionary.filter((d) => d.categories.length > 0).length,
      bySource,
      byType,
      catRich,
    }
  }, [dictionary])

  return (
    <div className="p-6 space-y-5">
      <div>
        <h1 className="text-xl font-bold text-gray-800">🌏 Macro & Data Dictionary</h1>
        <p className="text-xs text-gray-500 mt-1">全国マクロ概況とデータセット構造を同一画面で確認</p>
      </div>

      <div className="card p-2">
        <div className="flex gap-2">
          <button
            onClick={() => setTab('macro')}
            className={`px-3 py-2 text-sm rounded-lg ${tab === 'macro' ? 'bg-brand-600 text-white' : 'text-gray-600 hover:bg-gray-100'}`}
          >
            Macro Dashboard
          </button>
          <button
            onClick={() => setTab('dictionary')}
            className={`px-3 py-2 text-sm rounded-lg ${tab === 'dictionary' ? 'bg-brand-600 text-white' : 'text-gray-600 hover:bg-gray-100'}`}
          >
            Dictionary Analytics
          </button>
        </div>
      </div>

      {loading && <div className="card text-sm text-gray-500">読み込み中...</div>}
      {error && <div className="card text-sm text-red-600">{error}</div>}

      {!loading && !error && tab === 'macro' && (
        <div className="space-y-6">
          <section className="card">
            <h2 className="text-sm font-semibold text-gray-700 mb-3">四半期トレンド（訪問者数 + 消費額）</h2>
            <Plot
              data={[
                {
                  x: trends.data.map((d) => `${d.survey_year}-${d.survey_quarter}`),
                  y: trends.data.map((d) => d.total_visitors),
                  type: 'bar',
                  name: '総訪問者数（推計）',
                  marker: { color: '#60a5fa' },
                  yaxis: 'y',
                },
                {
                  x: trends.data.map((d) => `${d.survey_year}-${d.survey_quarter}`),
                  y: trends.data.map((d) => d.total_expenditure),
                  type: 'scatter',
                  mode: 'lines+markers',
                  name: '推計総消費額',
                  line: { color: '#f97316', width: 2 },
                  yaxis: 'y2',
                },
              ]}
              layout={{
                autosize: true,
                margin: { t: 20, b: 40, l: 55, r: 55 },
                yaxis: { title: '訪問者数' },
                yaxis2: { title: '消費額', overlaying: 'y', side: 'right' },
                legend: { orientation: 'h' },
                paper_bgcolor: 'transparent',
                plot_bgcolor: 'transparent',
              }}
              useResizeHandler
              style={{ width: '100%', height: '380px' }}
              config={{ displayModeBar: false }}
            />
          </section>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
            <section className="card">
              <h2 className="text-sm font-semibold text-gray-700 mb-3">国籍・地域別構成比</h2>
              <Plot
                data={[
                  {
                    labels: composition.nationality.map((d) => nationalityMap[d.code] ?? d.code),
                    values: composition.nationality.map((d) => d.share_pct),
                    type: 'pie',
                    hole: 0.45,
                    textinfo: 'label+percent',
                  },
                ]}
                layout={{
                  autosize: true,
                  margin: { t: 20, b: 20, l: 20, r: 20 },
                  paper_bgcolor: 'transparent',
                }}
                useResizeHandler
                style={{ width: '100%', height: '360px' }}
                config={{ displayModeBar: false }}
              />
            </section>

            <section className="card">
              <h2 className="text-sm font-semibold text-gray-700 mb-3">都道府県別ランキング（訪問率）</h2>
              <Plot
                data={[
                  {
                    x: [...prefectures.data].reverse().map((d) => d.visit_rate_pct),
                    y: [...prefectures.data].reverse().map((d) => d.prefecture_name),
                    type: 'bar',
                    orientation: 'h',
                    marker: { color: '#34d399' },
                    text: [...prefectures.data].reverse().map((d) => `${d.visit_rate_pct.toFixed(2)}%`),
                    textposition: 'outside',
                  },
                ]}
                layout={{
                  autosize: true,
                  margin: { t: 20, b: 30, l: 100, r: 35 },
                  paper_bgcolor: 'transparent',
                  plot_bgcolor: 'transparent',
                  xaxis: { title: '訪問率 (%)' },
                }}
                useResizeHandler
                style={{ width: '100%', height: '360px' }}
                config={{ displayModeBar: false }}
              />
            </section>
          </div>

          <section className="card">
            <h2 className="text-sm font-semibold text-gray-700 mb-3">来訪目的別構成比</h2>
            <Plot
              data={[
                {
                  x: composition.purpose.map((d) => purposeMap[d.code] ?? d.code),
                  y: composition.purpose.map((d) => d.share_pct),
                  type: 'bar',
                  marker: { color: '#a78bfa' },
                },
              ]}
              layout={{
                autosize: true,
                margin: { t: 20, b: 120, l: 50, r: 20 },
                xaxis: { tickangle: -35 },
                yaxis: { title: '構成比 (%)' },
                paper_bgcolor: 'transparent',
                plot_bgcolor: 'transparent',
              }}
              useResizeHandler
              style={{ width: '100%', height: '360px' }}
              config={{ displayModeBar: false }}
            />
          </section>
        </div>
      )}

      {!loading && !error && tab === 'dictionary' && (
        <div className="space-y-6">
          <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="card">
              <div className="text-xs text-gray-500">辞書変数総数</div>
              <div className="text-2xl font-bold text-gray-800 mt-1">{dictSummary.total.toLocaleString()}</div>
            </div>
            <div className="card">
              <div className="text-xs text-gray-500">カテゴリ定義あり</div>
              <div className="text-2xl font-bold text-gray-800 mt-1">{dictSummary.withCategories.toLocaleString()}</div>
            </div>
            <div className="card">
              <div className="text-xs text-gray-500">カテゴリ定義率</div>
              <div className="text-2xl font-bold text-gray-800 mt-1">
                {dictSummary.total > 0 ? ((100 * dictSummary.withCategories) / dictSummary.total).toFixed(1) : '0.0'}%
              </div>
            </div>
          </section>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
            <section className="card">
              <h2 className="text-sm font-semibold text-gray-700 mb-3">辞書ソース別 変数数</h2>
              <Plot
                data={[
                  {
                    x: Object.keys(dictSummary.bySource),
                    y: Object.values(dictSummary.bySource),
                    type: 'bar',
                    marker: { color: '#0ea5e9' },
                    text: Object.values(dictSummary.bySource).map((v) => String(v)),
                    textposition: 'outside',
                  },
                ]}
                layout={{
                  autosize: true,
                  margin: { t: 20, b: 40, l: 45, r: 20 },
                  paper_bgcolor: 'transparent',
                  plot_bgcolor: 'transparent',
                }}
                useResizeHandler
                style={{ width: '100%', height: '280px' }}
                config={{ displayModeBar: false }}
              />
            </section>

            <section className="card">
              <h2 className="text-sm font-semibold text-gray-700 mb-3">辞書型別 変数構成</h2>
              <Plot
                data={[
                  {
                    labels: Object.keys(dictSummary.byType),
                    values: Object.values(dictSummary.byType),
                    type: 'pie',
                    hole: 0.45,
                    textinfo: 'label+percent',
                  },
                ]}
                layout={{
                  autosize: true,
                  margin: { t: 20, b: 20, l: 20, r: 20 },
                  paper_bgcolor: 'transparent',
                }}
                useResizeHandler
                style={{ width: '100%', height: '280px' }}
                config={{ displayModeBar: false }}
              />
            </section>
          </div>

          <section className="card">
            <h2 className="text-sm font-semibold text-gray-700 mb-3">カテゴリ定義数が多い変数 TOP15</h2>
            <Plot
              data={[
                {
                  x: [...dictSummary.catRich].reverse().map((d) => d.count),
                  y: [...dictSummary.catRich].reverse().map((d) => d.label),
                  type: 'bar',
                  orientation: 'h',
                  marker: { color: '#14b8a6' },
                },
              ]}
              layout={{
                autosize: true,
                margin: { t: 20, b: 35, l: 220, r: 20 },
                xaxis: { title: 'カテゴリ定義数' },
                paper_bgcolor: 'transparent',
                plot_bgcolor: 'transparent',
              }}
              useResizeHandler
              style={{ width: '100%', height: '420px' }}
              config={{ displayModeBar: false }}
            />
          </section>

          <section className="card space-y-5">
            <h2 className="text-sm font-semibold text-gray-700">辞書連動カテゴリ分布（A1）</h2>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
              {dictStatsA1.variables.map((v) => (
                <div key={`a1-${v.variable}`} className="border rounded-lg p-3 bg-white">
                  <div className="text-xs text-gray-500">{v.variable}</div>
                  <div className="text-sm font-semibold text-gray-800 mb-2">{v.label || v.variable}</div>
                  <Plot
                    data={[
                      {
                        x: v.points.map((p) => p.label),
                        y: v.points.map((p) => p.share_pct),
                        type: 'bar',
                        marker: { color: '#f97316' },
                      },
                    ]}
                    layout={{
                      autosize: true,
                      margin: { t: 15, b: 90, l: 45, r: 20 },
                      xaxis: { tickangle: -35 },
                      yaxis: { title: '構成比 (%)' },
                      paper_bgcolor: 'transparent',
                      plot_bgcolor: 'transparent',
                    }}
                    useResizeHandler
                    style={{ width: '100%', height: '260px' }}
                    config={{ displayModeBar: false }}
                  />
                </div>
              ))}
            </div>
          </section>

          <section className="card space-y-5">
            <h2 className="text-sm font-semibold text-gray-700">辞書連動カテゴリ分布（B1）</h2>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
              {dictStatsB1.variables.map((v) => (
                <div key={`b1-${v.variable}`} className="border rounded-lg p-3 bg-white">
                  <div className="text-xs text-gray-500">{v.variable}</div>
                  <div className="text-sm font-semibold text-gray-800 mb-2">{v.label || v.variable}</div>
                  <Plot
                    data={[
                      {
                        x: v.points.map((p) => p.label),
                        y: v.points.map((p) => p.share_pct),
                        type: 'bar',
                        marker: { color: '#8b5cf6' },
                      },
                    ]}
                    layout={{
                      autosize: true,
                      margin: { t: 15, b: 90, l: 45, r: 20 },
                      xaxis: { tickangle: -35 },
                      yaxis: { title: '構成比 (%)' },
                      paper_bgcolor: 'transparent',
                      plot_bgcolor: 'transparent',
                    }}
                    useResizeHandler
                    style={{ width: '100%', height: '260px' }}
                    config={{ displayModeBar: false }}
                  />
                </div>
              ))}
            </div>
          </section>

          <section className="card space-y-3">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-sm font-semibold text-gray-700">変数カタログ</h2>
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="変数名・ラベル・型で検索"
                className="input w-72 text-sm"
              />
            </div>

            <div className="overflow-x-auto">
              <table className="min-w-full text-sm border border-gray-200 rounded-lg overflow-hidden">
                <thead className="bg-gray-50 text-gray-600">
                  <tr>
                    <th className="px-3 py-2 text-left">source</th>
                    <th className="px-3 py-2 text-left">変数名</th>
                    <th className="px-3 py-2 text-left">ラベル</th>
                    <th className="px-3 py-2 text-left">型</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredDict.map((r) => {
                    const key = `${r.source}:${r.variable}`
                    const isOpen = expandedVar === key
                    return (
                      <Fragment key={key}>
                        <tr
                          className="border-t cursor-pointer hover:bg-brand-50"
                          onClick={() => setExpandedVar(isOpen ? null : key)}
                        >
                          <td className="px-3 py-2">{r.source}</td>
                          <td className="px-3 py-2 font-mono">{r.variable}</td>
                          <td className="px-3 py-2">{r.label || '-'}</td>
                          <td className="px-3 py-2">{r.type || '-'}</td>
                        </tr>
                        {isOpen && (
                          <tr className="bg-gray-50 border-t">
                            <td className="px-3 py-2" colSpan={4}>
                              <div className="text-xs text-gray-600 mb-2">カテゴリ一覧</div>
                              {r.categories.length > 0 ? (
                                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2">
                                  {r.categories.map((c) => (
                                    <div key={`${key}:${c.code}`} className="px-2 py-1 rounded border bg-white text-xs">
                                      <span className="font-mono text-gray-500 mr-2">{c.code}</span>
                                      <span>{c.label}</span>
                                    </div>
                                  ))}
                                </div>
                              ) : (
                                <div className="text-xs text-gray-500">カテゴリ定義なし</div>
                              )}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
