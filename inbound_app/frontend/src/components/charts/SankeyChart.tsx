/**
 * components/charts/SankeyChart.tsx
 * 周遊ルート Sankey ダイアグラム（Plotly.js）
 */

import Plot from 'react-plotly.js'
import type { SankeyData } from '@/api/client'

interface Props {
  data: SankeyData
  title?: string
}

export default function SankeyChart({ data, title }: Props) {
  if (!data.nodes.length) {
    return <p className="text-gray-400 text-sm p-4">周遊データなし（B1調査データをアップロードしてください）</p>
  }

  return (
    <Plot
      data={[{
        type: 'sankey',
        orientation: 'h',
        node: {
          pad: 20,
          thickness: 20,
          line: { color: 'rgba(0,0,0,0.2)', width: 0.5 },
          label: data.nodes,
          color: data.nodes.map((_, i) => `hsl(${(i * 47) % 360}, 55%, 58%)`),
          hovertemplate: '%{label}<extra></extra>',
        },
        link: {
          source: data.links.map(l => l.source),
          target: data.links.map(l => l.target),
          value:  data.links.map(l => l.value),
          color:  data.links.map(() => 'rgba(100,160,220,0.35)'),
          hovertemplate: '%{source.label} → %{target.label}<br>旅行者数: %{value:,.0f}<extra></extra>',
        },
      }]}
      layout={{
        title: { text: title ?? '訪日外国人 周遊ルート', font: { size: 14 } },
        margin: { t: 50, b: 20, l: 20, r: 20 },
        paper_bgcolor: 'transparent',
        autosize: true,
        font: { family: 'Noto Sans JP, sans-serif', size: 11 },
      }}
      useResizeHandler
      style={{ width: '100%', height: '460px' }}
      config={{ displayModeBar: false }}
    />
  )
}
