/**
 * components/charts/SankeyChart.tsx
 * 周遊ルート Sankey ダイアグラム（Plotly.js）
 */

import Plot from 'react-plotly.js'
import type { SankeyData } from '@/api/client'

interface Props {
  data: SankeyData
  title?: string
  onNodeClick?: (node: string) => void
  focusNode?: string | null
}

export default function SankeyChart({ data, title, onNodeClick, focusNode }: Props) {
  if (!data.nodes.length) {
    return <p className="text-gray-400 text-sm p-4">周遊データなし（B1調査データをアップロードしてください）</p>
  }

  // フォーカスノードを強調表示
  const nodeColors = data.nodes.map((n, i) => {
    if (focusNode && n === focusNode) return '#f59e0b'
    return `hsl(${(i * 47) % 360}, 55%, 58%)`
  })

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
          color: nodeColors,
          hovertemplate: '%{label}<extra>クリックで詳細</extra>',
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
      onClick={(e) => {
        // Sankey ノードクリック: points[0].label (ノード) / points[0].source (リンク)
        const pt = (e as { points?: { label?: string; source?: { label?: string } }[] })?.points?.[0]
        const nodeLabel = pt?.label  // ノードクリック時のみ存在
        if (nodeLabel && onNodeClick) onNodeClick(nodeLabel)
      }}
      useResizeHandler
      style={{ width: '100%', height: '460px' }}
      config={{ displayModeBar: false }}
    />
  )
}
