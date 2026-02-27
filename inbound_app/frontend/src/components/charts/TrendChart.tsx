/**
 * components/charts/TrendChart.tsx
 * 時系列 Line Chart（Plotly.js）
 * X: 年・四半期, Y: 加重平均消費額 / 宿泊数, グループ: visitor_group
 */

import Plot from 'react-plotly.js'
import type { TrendRow } from '@/api/client'

const COLORS = ['#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899']

interface Props {
  data: TrendRow[]
  metric: 'avg_expenditure' | 'avg_nights'
  title: string
  yLabel: string
}

export default function TrendChart({ data, metric, title, yLabel }: Props) {
  const groups = [...new Set(data.map(r => r.visitor_group))]

  const traces = groups.map((grp, i) => {
    const rows  = data.filter(r => r.visitor_group === grp)
      .sort((a, b) => `${a.survey_year}Q${a.survey_quarter}`.localeCompare(`${b.survey_year}Q${b.survey_quarter}`))
    return {
      type: 'scatter' as const,
      mode: 'lines+markers' as const,
      name: grp,
      x: rows.map(r => `${r.survey_year}-Q${r.survey_quarter}`),
      y: rows.map(r => Math.round(r[metric] ?? 0)),
      line: { color: COLORS[i % COLORS.length], width: 2.5 },
      marker: { size: 6 },
    }
  })

  return (
    <Plot
      data={traces}
      layout={{
        title: { text: title, font: { size: 14 } },
        xaxis: { title: '調査期', tickangle: -30 },
        yaxis: { title: yLabel, tickformat: ',.0f' },
        legend: { orientation: 'h', y: -0.25 },
        margin: { t: 50, b: 80, l: 70, r: 20 },
        paper_bgcolor: 'transparent',
        plot_bgcolor: 'transparent',
        autosize: true,
      }}
      useResizeHandler
      style={{ width: '100%', height: '320px' }}
      config={{ displayModeBar: false, locale: 'ja' }}
    />
  )
}
