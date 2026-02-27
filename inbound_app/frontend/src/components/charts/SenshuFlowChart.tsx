/**
 * components/charts/SenshuFlowChart.tsx
 * 泉州地域 前後フロー棒グラフ
 * - before: 泉州地域立ち寄り前の訪問地 Top N
 * - after:  泉州地域立ち寄り後の訪問地 Top N
 */

import Plot from 'react-plotly.js'
import type { SenshuFlowData } from '@/api/client'

interface Props {
  data: SenshuFlowData
}

export default function SenshuFlowChart({ data }: Props) {
  if (!data.before.length && !data.after.length) {
    return <p className="text-gray-400 text-sm p-4">泉州地域への立ち寄りデータがありません</p>
  }

  const makeTrace = (
    items: { place: string; count: number }[],
    color: string,
    name: string,
  ) => ({
    type: 'bar' as const,
    orientation: 'h' as const,
    name,
    x: items.map(d => d.count),
    y: items.map(d => d.place),
    marker: { color },
    hovertemplate: '%{y}<br>推計旅行者数: %{x:,.0f}<extra></extra>',
    texttemplate: '%{x:,.0f}',
    textposition: 'outside' as const,
  })

  const commonLayout = (title: string, maxVal: number) => ({
    title: { text: title, font: { size: 13 } },
    xaxis: {
      title: '推計旅行者数（人）',
      tickformat: ',.0f',
      range: [0, maxVal * 1.18],
    },
    yaxis: { autorange: 'reversed' as const },
    margin: { t: 45, b: 50, l: 180, r: 70 },
    paper_bgcolor: 'transparent',
    plot_bgcolor: 'transparent',
    showlegend: false,
    autosize: true,
    font: { family: 'Noto Sans JP, sans-serif', size: 11 },
  })

  const beforeMax = Math.max(...data.before.map(d => d.count), 1)
  const afterMax  = Math.max(...data.after.map(d => d.count), 1)
  const beforeH   = Math.max(260, data.before.length * 28 + 100)
  const afterH    = Math.max(260, data.after.length  * 28 + 100)

  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
      {/* 前フロー */}
      <div>
        <p className="text-xs text-gray-500 mb-1 pl-1">
          🔵 泉州地域に来る前に立ち寄った場所（直前訪問地）
        </p>
        {data.before.length > 0 ? (
          <Plot
            data={[makeTrace(data.before, '#3b82f6', '前訪問地')]}
            layout={commonLayout('泉州地域 ← 直前訪問地', beforeMax)}
            useResizeHandler
            style={{ width: '100%', height: `${beforeH}px` }}
            config={{ displayModeBar: false }}
          />
        ) : (
          <p className="text-gray-400 text-sm p-4">データなし</p>
        )}
      </div>

      {/* 後フロー */}
      <div>
        <p className="text-xs text-gray-500 mb-1 pl-1">
          🟢 泉州地域を訪れた後に行った場所（直後訪問地）
        </p>
        {data.after.length > 0 ? (
          <Plot
            data={[makeTrace(data.after, '#10b981', '後訪問地')]}
            layout={commonLayout('泉州地域 → 直後訪問地', afterMax)}
            useResizeHandler
            style={{ width: '100%', height: `${afterH}px` }}
            config={{ displayModeBar: false }}
          />
        ) : (
          <p className="text-gray-400 text-sm p-4">データなし</p>
        )}
      </div>
    </div>
  )
}
