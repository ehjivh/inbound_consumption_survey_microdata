/**
 * components/charts/ExpenditureChart.tsx
 * 費目別 Stacked Bar Chart（Plotly.js）+ Treemap ドリルダウン
 */

import Plot from 'react-plotly.js'
import type { ExpenditureRow } from '@/api/client'

const COLORS = [
  '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#06b6d4',
]

interface Props {
  data: ExpenditureRow[]
  onCategoryClick?: (category: string, segment?: string) => void
  title?: string
}

export default function ExpenditureChart({ data, onCategoryClick, title }: Props) {
  if (!data.length) return <p className="text-gray-400 text-sm p-4">データなし</p>

  const categories = Object.keys(data[0]).filter(k => k !== 'visitor_group')
  const groups     = data.map(r => r.visitor_group as string)

  const traces = categories.map((cat, i) => ({
    type: 'bar' as const,
    name: cat,
    x: groups,
    y: data.map(r => Math.round((r[cat] as number) ?? 0)),
    marker: { color: COLORS[i % COLORS.length] },
    hovertemplate: `%{x}<br>${cat}: ¥%{y:,.0f}<extra></extra>`,
  }))

  return (
    <Plot
      data={traces}
      layout={{
        barmode: 'stack',
        title: { text: title ?? '費目別 1人当たり消費額（加重平均）', font: { size: 14 } },
        xaxis: { title: 'セグメント' },
        yaxis: { title: '消費額（円）', tickformat: ',.0f' },
        legend: { orientation: 'h', y: -0.3 },
        margin: { t: 50, b: 100, l: 70, r: 20 },
        paper_bgcolor: 'transparent',
        plot_bgcolor: 'transparent',
        autosize: true,
        clickmode: 'event',
      }}
      onClick={(e) => {
        const pt = (e as { points?: { data?: { name?: string }; x?: string }[] })?.points?.[0]
        const cat = pt?.data?.name
        const seg = pt?.x
        if (cat && onCategoryClick) onCategoryClick(cat, seg)
      }}
      useResizeHandler
      style={{ width: '100%', height: '360px' }}
      config={{ displayModeBar: false }}
    />
  )
}

// ── Treemap ドリルダウン ──────────────────────────────────────

interface TreemapProps {
  data: ExpenditureRow[]
  category: string
  segment: string
}

export function TreemapChart({ data, category, segment }: TreemapProps) {
  const row = data.find(r => r.visitor_group === segment)
  if (!row) return null

  const items = Object.entries(row)
    .filter(([k]) => k !== 'visitor_group')
    .map(([k, v]) => ({ label: k, value: Math.max(Number(v) ?? 0, 0) }))
    .filter(i => i.value > 0)

  return (
    <Plot
      data={[{
        type: 'treemap',
        labels: items.map(i => i.label),
        parents: items.map(() => ''),
        values: items.map(i => i.value),
        textinfo: 'label+value',
        hovertemplate: '%{label}: ¥%{value:,.0f}<extra></extra>',
      }]}
      layout={{
        title: { text: `${segment} — ${category} 内訳`, font: { size: 13 } },
        margin: { t: 50, b: 10, l: 10, r: 10 },
        paper_bgcolor: 'transparent',
        autosize: true,
      }}
      useResizeHandler
      style={{ width: '100%', height: '320px' }}
      config={{ displayModeBar: false }}
    />
  )
}
