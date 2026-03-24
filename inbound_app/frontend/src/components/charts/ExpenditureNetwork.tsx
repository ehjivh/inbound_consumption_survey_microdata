import Plot from 'react-plotly.js'
import type { CoOccurrenceData } from '@/api/client'

interface Props {
  data: CoOccurrenceData
  title?: string
}

function lerp(min: number, max: number, t: number): number {
  return min + (max - min) * t
}

export default function ExpenditureNetwork({ data, title }: Props) {
  if (!data.nodes.length) {
    return <p className="text-gray-400 text-sm p-4">共起データなし（セグメントを選択してください）</p>
  }

  const nodeOrder = [...data.nodes].sort((a, b) => b.count - a.count || a.id.localeCompare(b.id))
  const nodeIndex = new Map(nodeOrder.map((n, i) => [n.id, i]))

  // 円形レイアウト（軽量で安定した可視化）
  const radius = 1
  const positions = nodeOrder.map((_, i) => {
    const theta = (2 * Math.PI * i) / Math.max(nodeOrder.length, 1)
    return {
      x: radius * Math.cos(theta),
      y: radius * Math.sin(theta),
    }
  })

  const edgeCounts = data.edges.map(e => e.count)
  const minEdge = edgeCounts.length ? Math.min(...edgeCounts) : 1
  const maxEdge = edgeCounts.length ? Math.max(...edgeCounts) : 1
  const edgeDen = Math.max(maxEdge - minEdge, 1)

  const edges = data.edges
    .map((e) => {
      const s = nodeIndex.get(e.source)
      const t = nodeIndex.get(e.target)
      if (s === undefined || t === undefined) return null
      const norm = (e.count - minEdge) / edgeDen
      return {
        source: s,
        target: t,
        count: e.count,
        width: lerp(1, 10, norm),
        alpha: lerp(0.22, 0.75, norm),
      }
    })
    .filter((e): e is NonNullable<typeof e> => e !== null)

  const edgeTraces = edges.map((e) => ({
    type: 'scatter' as const,
    mode: 'lines' as const,
    x: [positions[e.source].x, positions[e.target].x],
    y: [positions[e.source].y, positions[e.target].y],
    line: {
      width: e.width,
      color: `rgba(32, 99, 155, ${e.alpha})`,
    },
    hoverinfo: 'text' as const,
    text: `${nodeOrder[e.source].label} × ${nodeOrder[e.target].label}<br>同時購入: ${e.count}件`,
    showlegend: false,
  }))

  const nodeCounts = nodeOrder.map(n => n.count)
  const minNode = nodeCounts.length ? Math.min(...nodeCounts) : 1
  const maxNode = nodeCounts.length ? Math.max(...nodeCounts) : 1
  const nodeDen = Math.max(maxNode - minNode, 1)

  const nodeTrace = {
    type: 'scatter' as const,
    mode: 'text+markers' as const,
    x: positions.map(p => p.x),
    y: positions.map(p => p.y),
    text: nodeOrder.map(n => n.label),
    textposition: 'top center' as const,
    textfont: { size: 10, color: '#374151' },
    marker: {
      size: nodeOrder.map((n) => {
        const norm = (n.count - minNode) / nodeDen
        return lerp(16, 38, norm)
      }),
      color: nodeOrder.map((n) => {
        const norm = (n.count - minNode) / nodeDen
        const light = lerp(73, 42, norm)
        return `hsl(198, 68%, ${light}%)`
      }),
      line: { color: 'rgba(255,255,255,0.85)', width: 1.6 },
    },
    hovertemplate: '%{text}<br>購入件数: %{customdata}<extra></extra>',
    customdata: nodeOrder.map(n => n.count),
    showlegend: false,
  }

  return (
    <Plot
      data={[...edgeTraces, nodeTrace]}
      layout={{
        title: { text: title ?? '詳細品目 共起ネットワーク', font: { size: 14 } },
        margin: { t: 48, b: 18, l: 8, r: 8 },
        xaxis: { visible: false },
        yaxis: { visible: false, scaleanchor: 'x' },
        paper_bgcolor: 'transparent',
        plot_bgcolor: 'transparent',
        autosize: true,
      }}
      useResizeHandler
      style={{ width: '100%', height: '520px' }}
      config={{ displayModeBar: false }}
    />
  )
}
