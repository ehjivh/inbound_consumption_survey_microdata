import { useEffect, useMemo, useState, type ChangeEvent } from 'react'
import AggregateCheck from './components/AggregateCheck'
import DataManagement, { type IngestDataset } from './components/DataManagement'
import ErrorBoundary from './components/ErrorBoundary'
import HelpGuide from './components/HelpGuide'
import { DEFAULT_APP_SETTINGS, SOURCE_CREDIT, datasetLabel } from './format'
import PeopleAnalysis from './components/PeopleAnalysis'
import RegionCompare from './components/RegionCompare'
import SettingsView from './components/SettingsView'
import TimeSeriesView from './components/TimeSeriesView'
import ReactECharts from 'echarts-for-react'
import {
  downloadReport,
  fetchIngestDatasets,
  fetchAttributes,
  fetchDrilldown,
  fetchFilterOptions,
  fetchFlow,
  fetchSatisfaction,
  fetchSettings,
  fetchSpending,
  fetchStatus,
  fetchTimeSeries,
  loadDefaultData,
  uploadData
} from './api'
import type {
  AggregateSettingsInput,
  AttributesResponse,
  DrilldownResponse,
  FilterOptionsResponse,
  FlowResponse,
  GlobalFilters,
  SatisfactionResponse,
  SpendingResponse,
  StatusResponse,
  TimeSeriesResponse
} from './types'

const EMPTY_FILTERS: GlobalFilters = {
  survey_rounds: [],
  nationalities: [],
  entry_ports: [],
  exit_ports: [],
  prefectures: []
}

function formatNumber(value: unknown) {
  const num = Number(value)
  if (Number.isNaN(num)) return '-'
  return num.toLocaleString('ja-JP')
}

type SankeyLink = {
  source: string
  target: string
  value: number
}

function buildAcyclicFlow(flow: FlowResponse): {
  nodes: Array<{ name: string }>
  links: SankeyLink[]
  removed: number
} {
  const normalized = flow.links
    .map((link) => ({
      source: String(link.source_name ?? '').trim(),
      target: String(link.target_name ?? '').trim(),
      value: Number(link.value ?? 0)
    }))
    .filter((link) => link.source.length > 0 && link.target.length > 0 && link.source !== link.target && link.value > 0)
    .sort((a, b) => b.value - a.value)

  const adjacency = new Map<string, Set<string>>()
  const ensureNode = (name: string) => {
    if (!adjacency.has(name)) {
      adjacency.set(name, new Set())
    }
  }

  const hasPath = (start: string, goal: string): boolean => {
    if (start === goal) return true
    const visited = new Set<string>()
    const stack = [start]
    while (stack.length > 0) {
      const node = stack.pop()
      if (!node || visited.has(node)) continue
      visited.add(node)
      const nextSet = adjacency.get(node)
      if (!nextSet) continue
      for (const next of nextSet) {
        if (next === goal) return true
        if (!visited.has(next)) {
          stack.push(next)
        }
      }
    }
    return false
  }

  const links: SankeyLink[] = []
  let removed = 0
  for (const link of normalized) {
    ensureNode(link.source)
    ensureNode(link.target)

    // ECharts Sankey is DAG-only. Drop edges that would introduce a cycle.
    if (hasPath(link.target, link.source)) {
      removed += 1
      continue
    }

    adjacency.get(link.source)?.add(link.target)
    links.push(link)
  }

  const usedNodes = new Set<string>()
  for (const link of links) {
    usedNodes.add(link.source)
    usedNodes.add(link.target)
  }

  const nodes = Array.from(usedNodes)
    .sort((a, b) => a.localeCompare(b, 'ja'))
    .map((name) => ({ name }))

  return { nodes, links, removed }
}

const SPENDING_FIELDS = ['宿泊費', '飲食費', '交通費', '娯楽等サービス費', '買物代'] as const
type SpendingField = (typeof SPENDING_FIELDS)[number]

function parseFlowNodeName(raw: string): { step: number | null; label: string } {
  const text = String(raw ?? '')
  const matched = text.match(/^(\d+)\|(.*)$/)
  if (!matched) {
    return { step: null, label: text }
  }
  return { step: Number(matched[1]), label: matched[2] || text }
}

function isSpendingField(value: unknown): value is SpendingField {
  return typeof value === 'string' && (SPENDING_FIELDS as readonly string[]).includes(value)
}

function App() {
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [options, setOptions] = useState<FilterOptionsResponse>({
    survey_rounds: [],
    nationalities: [],
    entry_ports: [],
    exit_ports: [],
    prefectures: []
  })
  const [filters, setFilters] = useState<GlobalFilters>(EMPTY_FILTERS)

  const [flowDirection, setFlowDirection] = useState<'entry' | 'exit'>('entry')
  const [spendingGroupBy, setSpendingGroupBy] = useState<'nationality' | 'prefecture' | 'survey_round'>('nationality')
  const [satisfactionGroupBy, setSatisfactionGroupBy] = useState<'nationality' | 'prefecture' | 'survey_round'>(
    'nationality'
  )

  const [flow, setFlow] = useState<FlowResponse>({ nodes: [], links: [], records: 0 })
  const [spending, setSpending] = useState<SpendingResponse>({ items: [], records: 0 })
  const [satisfaction, setSatisfaction] = useState<SatisfactionResponse>({ groups: [], top_reasons: [], records: 0 })
  const [timeseries, setTimeseries] = useState<TimeSeriesResponse>({ items: [], records: 0 })
  const [attributes, setAttributes] = useState<AttributesResponse>({ records: 0, sex_age: [], gender: [], age: [] })
  const [drilldown, setDrilldown] = useState<DrilldownResponse>({ rows: [], records: 0 })
  const [selectedSpendingField, setSelectedSpendingField] = useState<SpendingField | null>(null)
  const [selectedSpendingGroup, setSelectedSpendingGroup] = useState<string | null>(null)

  const [csvFiles, setCsvFiles] = useState<File[]>([])
  const [metadataInbound, setMetadataInbound] = useState<File | null>(null)
  const [metadataPlaces, setMetadataPlaces] = useState<File | null>(null)
  const [metadataPrefectures, setMetadataPrefectures] = useState<File | null>(null)

  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<
    'data' | 'region' | 'people' | 'timeseries' | 'indicators' | 'settings' | 'help' | 'legacy'
  >('data')
  const [appSettings, setAppSettings] = useState<AggregateSettingsInput>(DEFAULT_APP_SETTINGS)
  const [legacyInitialized, setLegacyInitialized] = useState(false)
  const [ingestDatasets, setIngestDatasets] = useState<IngestDataset[]>([])
  const [ingestError, setIngestError] = useState('')
  const refreshIngest = async () => {
    try {
      const data = await fetchIngestDatasets()
      setIngestDatasets(data.datasets ?? [])
      setIngestError('')
    } catch {
      setIngestError('バックエンドに接続できません。バックエンドサーバーが起動しているか確認してください。')
    }
  }
  const refreshSettings = async () => {
    try {
      const res = await fetchSettings()
      if (res?.settings) setAppSettings(res.settings)
    } catch {
      // バックエンド未接続時は既定値のまま保持する
    }
  }
  useEffect(() => {
    void refreshIngest()
    void refreshSettings()
  }, [])
  const [message, setMessage] = useState<{ type: 'ok' | 'error'; text: string } | null>(null)

  const refreshStatus = async () => {
    const next = await fetchStatus()
    setStatus(next)
    return next
  }

  const refreshFilterOptions = async () => {
    const next = await fetchFilterOptions()
    setOptions(next)
  }

  const refreshAllCharts = async (currentFilters: GlobalFilters) => {
    const [flowRes, spendingRes, satRes, tsRes, attrRes, drillRes] = await Promise.all([
      fetchFlow(currentFilters, flowDirection),
      fetchSpending(currentFilters, spendingGroupBy),
      fetchSatisfaction(currentFilters, satisfactionGroupBy),
      fetchTimeSeries(currentFilters),
      fetchAttributes(currentFilters),
      fetchDrilldown(currentFilters)
    ])

    setFlow(flowRes)
    setSpending(spendingRes)
    setSatisfaction(satRes)
    setTimeseries(tsRes)
    setAttributes(attrRes)
    setDrilldown(drillRes)
  }

  useEffect(() => {
    if (tab !== 'legacy' || legacyInitialized) return
    setLegacyInitialized(true)
    const boot = async () => {
      try {
        setBusy(true)
        const currentStatus = await refreshStatus()
        await refreshFilterOptions()
        if (currentStatus.ready) {
          await refreshAllCharts(filters)
        }
      } catch (error) {
        setMessage({ type: 'error', text: `旧画面の初期化に失敗しました: ${String(error)}` })
      } finally {
        setBusy(false)
      }
    }

    void boot()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, legacyInitialized])

  useEffect(() => {
    if (tab !== 'legacy' || !status?.ready) return

    const run = async () => {
      try {
        setBusy(true)
        await refreshAllCharts(filters)
      } catch (error) {
        setMessage({ type: 'error', text: `集計更新に失敗しました: ${String(error)}` })
      } finally {
        setBusy(false)
      }
    }

    void run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, flowDirection, spendingGroupBy, satisfactionGroupBy])

  const onMultiSelect = (field: keyof GlobalFilters, event: ChangeEvent<HTMLSelectElement>) => {
    const values = Array.from(event.target.selectedOptions).map((o) => o.value)
    setFilters((prev) => ({ ...prev, [field]: values }))
  }

  const handleLoadDefault = async () => {
    try {
      setBusy(true)
      const res = await loadDefaultData()
      setMessage({ type: 'ok', text: `${res.message} 行数: ${formatNumber(res.rows)}` })
      await refreshStatus()
      await refreshFilterOptions()
      await refreshAllCharts(filters)
    } catch (error) {
      setMessage({ type: 'error', text: `raw 読み込みに失敗しました: ${String(error)}` })
    } finally {
      setBusy(false)
    }
  }

  const handleUpload = async () => {
    if (csvFiles.length === 0) {
      setMessage({ type: 'error', text: 'CSV を1つ以上選択してください。' })
      return
    }

    try {
      setBusy(true)
      const res = await uploadData(csvFiles, {
        inboundSurveyMetadata: metadataInbound ?? undefined,
        places: metadataPlaces ?? undefined,
        prefectures: metadataPrefectures ?? undefined
      })
      setMessage({ type: 'ok', text: `${res.message} 行数: ${formatNumber(res.rows)}` })
      await refreshStatus()
      await refreshFilterOptions()
      await refreshAllCharts(filters)
    } catch (error) {
      setMessage({ type: 'error', text: `アップロードに失敗しました: ${String(error)}` })
    } finally {
      setBusy(false)
    }
  }

  const handleApplyFilters = async () => {
    if (!status?.ready) {
      setMessage({ type: 'error', text: '先にデータをロードしてください。' })
      return
    }

    try {
      setBusy(true)
      await refreshAllCharts(filters)
      setMessage({ type: 'ok', text: 'フィルタを適用しました。' })
    } catch (error) {
      setMessage({ type: 'error', text: `フィルタ適用に失敗しました: ${String(error)}` })
    } finally {
      setBusy(false)
    }
  }

  const handleClearFilters = () => {
    setFilters(EMPTY_FILTERS)
  }

  const saveBlob = (blob: Blob, fileName: string) => {
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = fileName
    a.click()
    window.URL.revokeObjectURL(url)
  }

  const handleDownload = async (
    report: 'flow' | 'spending' | 'satisfaction' | 'timeseries' | 'drilldown',
    params: Record<string, unknown>,
    fileName: string
  ) => {
    try {
      const blob = await downloadReport(report, filters, params)
      saveBlob(blob, fileName)
    } catch (error) {
      setMessage({ type: 'error', text: `ダウンロードに失敗しました: ${String(error)}` })
    }
  }

  const flowChartData = useMemo(() => buildAcyclicFlow(flow), [flow])

  const flowOption = useMemo(() => {
    return {
      title: {
        subtext: `${SOURCE_CREDIT}（非加重・参考）`,
        left: 'left',
        subtextStyle: { fontSize: 10, color: '#4a5b54' }
      },
      tooltip: {
        trigger: 'item',
        formatter: (params: { dataType?: string; data?: { source?: string; target?: string; value?: number; name?: string } }) => {
          if (params.dataType === 'edge') {
            const src = parseFlowNodeName(String(params.data?.source ?? ''))
            const dst = parseFlowNodeName(String(params.data?.target ?? ''))
            return `${src.label} → ${dst.label}<br/>${formatNumber(params.data?.value ?? 0)} 件`
          }
          const node = parseFlowNodeName(String(params.data?.name ?? ''))
          return `${node.step !== null ? `Step ${node.step}: ` : ''}${node.label}`
        }
      },
      series: [
        {
          type: 'sankey',
          top: 36,
          layout: 'none',
          emphasis: { focus: 'adjacency' },
          lineStyle: { color: 'gradient', curveness: 0.5 },
          nodeAlign: 'left',
          label: {
            formatter: (arg: { name?: string }) => {
              const node = parseFlowNodeName(String(arg?.name ?? ''))
              return node.step !== null ? `${node.step}:${node.label}` : node.label
            }
          },
          data: flowChartData.nodes,
          links: flowChartData.links
        }
      ]
    }
  }, [flowChartData])

  const spendingOption = useMemo(() => {
    const labels = spending.items.map((x) => x.group)
    return {
      title: {
        subtext: `${SOURCE_CREDIT}（非加重・参考）`,
        left: 'left',
        subtextStyle: { fontSize: 10, color: '#4a5b54' }
      },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0 },
      grid: { left: 10, right: 10, top: 40, bottom: 70, containLabel: true },
      xAxis: { type: 'category', data: labels, axisLabel: { rotate: 30 } },
      yAxis: { type: 'value' },
      series: [
        { name: '宿泊費', type: 'bar', stack: 'sum', data: spending.items.map((x) => x.宿泊費 ?? 0) },
        { name: '飲食費', type: 'bar', stack: 'sum', data: spending.items.map((x) => x.飲食費 ?? 0) },
        { name: '交通費', type: 'bar', stack: 'sum', data: spending.items.map((x) => x.交通費 ?? 0) },
        { name: '娯楽等サービス費', type: 'bar', stack: 'sum', data: spending.items.map((x) => x.娯楽等サービス費 ?? 0) },
        { name: '買物代', type: 'bar', stack: 'sum', data: spending.items.map((x) => x.買物代 ?? 0) }
      ]
    }
  }, [spending])

  const spendingChartEvents = useMemo(
    () => ({
      click: (params: { seriesName?: unknown; name?: unknown }) => {
        if (!isSpendingField(params?.seriesName)) return
        setSelectedSpendingField(params.seriesName)
        setSelectedSpendingGroup(String(params?.name ?? ''))
      }
    }),
    []
  )

  const spendingDetailRows = useMemo(() => {
    if (!selectedSpendingField) return []
    return [...spending.items]
      .map((row) => {
        const value = Number(row[selectedSpendingField] ?? 0)
        const respondents = Number(row.respondents ?? 0)
        return {
          group: row.group,
          respondents,
          value,
          perRespondent: respondents > 0 ? value / respondents : 0
        }
      })
      .sort((a, b) => b.value - a.value)
  }, [selectedSpendingField, spending.items])

  const attributesGenderOption = useMemo(() => {
    return {
      title: {
        subtext: `${SOURCE_CREDIT}（非加重・参考）`,
        left: 'left',
        subtextStyle: { fontSize: 10, color: '#4a5b54' }
      },
      tooltip: { trigger: 'item' },
      legend: { bottom: 0 },
      series: [
        {
          type: 'pie',
          center: ['50%', '54%'],
          radius: ['32%', '60%'],
          data: attributes.gender.map((x) => ({ name: x.gender ?? '不明', value: x.count }))
        }
      ]
    }
  }, [attributes.gender])

  const attributesSexAgeOption = useMemo(() => {
    return {
      title: {
        subtext: `${SOURCE_CREDIT}（非加重・参考）`,
        left: 'left',
        subtextStyle: { fontSize: 10, color: '#4a5b54' }
      },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: 10, right: 10, top: 38, bottom: 70, containLabel: true },
      xAxis: {
        type: 'category',
        data: attributes.sex_age.map((x) => x.sex_age ?? '不明'),
        axisLabel: { rotate: 30 }
      },
      yAxis: { type: 'value' },
      series: [
        {
          name: '人数',
          type: 'bar',
          data: attributes.sex_age.map((x) => x.count)
        }
      ]
    }
  }, [attributes.sex_age])

  const satisfactionOption = useMemo(() => {
    const reasons = satisfaction.top_reasons.slice(0, 6)
    const commonMax = Math.max(1, ...reasons.map((r) => Number(r.count ?? 0)))
    const indicators = reasons.map((r) => ({ name: r.reason, max: commonMax }))

    return {
      title: {
        subtext: `${SOURCE_CREDIT}（非加重・参考）`,
        left: 'left',
        subtextStyle: { fontSize: 10, color: '#4a5b54' }
      },
      legend: { bottom: 0 },
      radar: { indicator: indicators, center: ['50%', '55%'], radius: '56%' },
      series: [
        {
          type: 'radar',
          data: satisfaction.groups.slice(0, 5).map((group) => {
            const reasonMap = new Map(group.reasons.map((r) => [r.reason_key, r.count]))
            return {
              name: group.group,
              value: reasons.map((r) => reasonMap.get(r.reason_key) ?? 0)
            }
          })
        }
      ]
    }
  }, [satisfaction])

  const timeseriesOption = useMemo(() => {
    const labels = timeseries.items.map((x) => x.period)
    return {
      title: {
        subtext: `${SOURCE_CREDIT}（非加重・参考）`,
        left: 'left',
        subtextStyle: { fontSize: 10, color: '#4a5b54' }
      },
      tooltip: { trigger: 'axis' },
      legend: { top: 24 },
      grid: { left: 8, right: 8, top: 64, bottom: 24, containLabel: true },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: '訪問者数', alignTicks: false },
        { type: 'value', name: '平均消費額', alignTicks: false }
      ],
      series: [
        {
          name: '訪問者数',
          type: 'line',
          smooth: true,
          data: timeseries.items.map((x) => x.訪問者数 ?? 0)
        },
        {
          name: '平均消費額',
          type: 'line',
          smooth: true,
          yAxisIndex: 1,
          data: timeseries.items.map((x) => x.平均消費額 ?? 0)
        }
      ]
    }
  }, [timeseries])

  const ageSummaryText = useMemo(() => {
    if (attributes.age.length === 0) return '属性データなし'
    return attributes.age
      .slice(0, 4)
      .map((x) => `${x.age ?? '不明'}: ${formatNumber(x.count)}人`)
      .join(' / ')
  }, [attributes.age])

  const tableColumns = useMemo(() => {
    if (drilldown.rows.length === 0) return []
    return Object.keys(drilldown.rows[0])
  }, [drilldown.rows])

  return (
    <div className="app-shell">
      <section className="hero">
        <h1 className="hero-title">インバウンド消費動向 可視化ダッシュボード</h1>
        <p className="hero-sub">
          観光庁『インバウンド消費動向調査』の個票CSVと変数リスト（xlsx）をローカルで取り込み、
          ウェイトバック集計による地域比較・人ベース分析・時系列推移・基本指標の確認を行います。
          個票データはこのPC内でのみ処理され、外部へ送信されません。
        </p>
        <div className="status-row">
          <div className="pill">
            取り込み済み: {ingestDatasets.length
              ? ingestDatasets.map((d) => datasetLabel(d.dataset_id)).join('、')
              : 'まだありません（「データ管理」から取り込んでください）'}
          </div>
        </div>
        <nav className="action-row" aria-label="画面切替">
          {([
            ['data', '1. データ管理'],
            ['region', '2. 地域比較'],
            ['people', '3. 人ベース'],
            ['timeseries', '4. 時系列'],
            ['indicators', '5. 基本指標'],
            ['settings', '6. 設定'],
            ['help', '7. 使い方'],
            ['legacy', '旧画面（参考）'],
          ] as const)
            .map(([key, label]) => (
              <button key={key} className={tab === key ? 'btn-primary' : 'btn-ghost'}
                onClick={() => setTab(key)}>{label}</button>
            ))}
        </nav>
      </section>

      {ingestError && (
        <section className="panel" role="alert">
          <div className="message error">{ingestError}</div>
          <div className="action-row">
            <button className="btn-secondary" onClick={() => {
              void refreshIngest()
              void refreshSettings()
            }}>再接続を試す</button>
          </div>
        </section>
      )}

      <ErrorBoundary key={tab}>
      {tab === 'data' && (
        <DataManagement
          datasets={ingestDatasets}
          settings={appSettings}
          onOpenSettings={() => setTab('settings')}
          onChanged={refreshIngest}
          onGoCompare={() => setTab('region')}
        />
      )}
      {tab === 'region' && (
        <RegionCompare
          datasets={ingestDatasets}
          settings={appSettings}
          onOpenSettings={() => setTab('settings')}
        />
      )}
      {tab === 'people' && (
        <PeopleAnalysis
          datasets={ingestDatasets}
          settings={appSettings}
          onOpenSettings={() => setTab('settings')}
        />
      )}
      {tab === 'timeseries' && (
        <TimeSeriesView
          datasets={ingestDatasets}
          settings={appSettings}
          onOpenSettings={() => setTab('settings')}
        />
      )}
      {tab === 'indicators' && (
        <AggregateCheck
          datasets={ingestDatasets}
          settings={appSettings}
          onOpenSettings={() => setTab('settings')}
        />
      )}
      {tab === 'settings' && (
        <SettingsView
          settings={appSettings}
          onSaved={(next) => setAppSettings(next)}
        />
      )}
      {tab === 'help' && (
        <HelpGuide
          onGoData={() => setTab('data')}
          onGoCompare={() => setTab('region')}
          onGoSettings={() => setTab('settings')}
        />
      )}
      {tab === 'legacy' && (<>

      <section className="panel" role="note">
        <div className="message error">
          旧試作画面（非加重・参考用）：この画面は旧仕様の単純集計であり、ウェイトバック・欠損コード（-98/-99）の区別・小標本警告に対応していません。
          公式な分析・報告には「1. データ管理」「2. 地域比較」「3. 人ベース」「4. 時系列」「5. 基本指標」タブを使用してください。
        </div>
      </section>

      <section className="panel">
        <h2 className="panel-title">1. データ投入</h2>
        <div className="grid-upload">
          <label>
            個票CSV (複数可)
            <input
              type="file"
              accept=".csv"
              multiple
              onChange={(event) => setCsvFiles(Array.from(event.target.files ?? []))}
            />
          </label>
          <label>
            メタデータJSON: inbound_survey_metadata
            <input
              type="file"
              accept=".json"
              onChange={(event) => setMetadataInbound(event.target.files?.[0] ?? null)}
            />
          </label>
          <label>
            メタデータJSON: places
            <input type="file" accept=".json" onChange={(event) => setMetadataPlaces(event.target.files?.[0] ?? null)} />
          </label>
          <label>
            メタデータJSON: prefectures
            <input
              type="file"
              accept=".json"
              onChange={(event) => setMetadataPrefectures(event.target.files?.[0] ?? null)}
            />
          </label>
        </div>
        <div className="action-row">
          <button className="btn-primary" onClick={handleLoadDefault} disabled={busy}>
            raw フォルダを読み込む
          </button>
          <button className="btn-secondary" onClick={handleUpload} disabled={busy}>
            選択ファイルをアップロード
          </button>
        </div>
        {message && <div className={`message ${message.type}`}>{message.text}</div>}
      </section>

      <section className="panel">
        <h2 className="panel-title">2. グローバルフィルタ</h2>
        <div className="grid-upload">
          <label>
            調査年・四半期
            <select multiple value={filters.survey_rounds} onChange={(e) => onMultiSelect('survey_rounds', e)}>
              {options.survey_rounds.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </label>

          <label>
            国籍・地域
            <select multiple value={filters.nationalities} onChange={(e) => onMultiSelect('nationalities', e)}>
              {options.nationalities.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </label>

          <label>
            入国港
            <select multiple value={filters.entry_ports} onChange={(e) => onMultiSelect('entry_ports', e)}>
              {options.entry_ports.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </label>

          <label>
            出国港
            <select multiple value={filters.exit_ports} onChange={(e) => onMultiSelect('exit_ports', e)}>
              {options.exit_ports.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </label>

          <label>
            訪問先都道府県
            <select multiple value={filters.prefectures} onChange={(e) => onMultiSelect('prefectures', e)}>
              {options.prefectures.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </label>

          <label>
            周遊フロー表示方向
            <select value={flowDirection} onChange={(e) => setFlowDirection(e.target.value as 'entry' | 'exit')}>
              <option value="entry">入国港起点</option>
              <option value="exit">出国港起点</option>
            </select>
          </label>

          <label>
            消費分析の軸
            <select
              value={spendingGroupBy}
              onChange={(e) => setSpendingGroupBy(e.target.value as 'nationality' | 'prefecture' | 'survey_round')}
            >
              <option value="nationality">国籍</option>
              <option value="prefecture">訪問都道府県</option>
              <option value="survey_round">四半期</option>
            </select>
          </label>

          <label>
            満足度分析の軸
            <select
              value={satisfactionGroupBy}
              onChange={(e) => setSatisfactionGroupBy(e.target.value as 'nationality' | 'prefecture' | 'survey_round')}
            >
              <option value="nationality">国籍</option>
              <option value="prefecture">訪問都道府県</option>
              <option value="survey_round">四半期</option>
            </select>
          </label>
        </div>

        <div className="action-row">
          <button className="btn-primary" onClick={handleApplyFilters} disabled={busy || !status?.ready}>
            フィルタを適用
          </button>
          <button className="btn-ghost" onClick={handleClearFilters} disabled={busy}>
            フィルタをクリア
          </button>
        </div>
      </section>

      <section className="panel">
        <h2 className="panel-title">3. 集計サマリー</h2>
        <div className="kpi-grid">
          <div className="kpi-card">
            <div className="kpi-label">フロー対象レコード</div>
            <div className="kpi-value">{formatNumber(flow.records)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">消費分析対象レコード</div>
            <div className="kpi-value">{formatNumber(spending.records)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">満足度分析対象レコード</div>
            <div className="kpi-value">{formatNumber(satisfaction.records)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">個人属性分析対象レコード</div>
            <div className="kpi-value">{formatNumber(attributes.records)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">ドリルダウン対象レコード</div>
            <div className="kpi-value">{formatNumber(drilldown.records)}</div>
          </div>
        </div>
      </section>

      <section className="panel">
        <h2 className="panel-title">4. 可視化</h2>
        <div className="chart-grid">
          <article className="chart-card">
            <div className="chart-head">
              <h3 className="chart-title">周遊ルート (Sankey)</h3>
              <button
                className="btn-ghost"
                onClick={() =>
                  handleDownload('flow', { direction: flowDirection, top_n_links: 120 }, `flow_${flowDirection}.csv`)
                }
              >
                CSV ダウンロード
              </button>
            </div>
            <ReactECharts option={flowOption} style={{ height: 420 }} notMerge lazyUpdate />
            <div className="meta-note">入国港 → 最初の訪問地 → 次の訪問地 … → 出国港 の順で表示します（上位120リンク）。</div>
            {flowChartData.removed > 0 && (
              <div className="meta-note">
                循環を作るリンクを {formatNumber(flowChartData.removed)} 件除外して表示しています。
              </div>
            )}
          </article>

          <article className="chart-card">
            <div className="chart-head">
              <h3 className="chart-title">費目別消費構造</h3>
              <button
                className="btn-ghost"
                onClick={() =>
                  handleDownload(
                    'spending',
                    { group_by: spendingGroupBy, top_n: 15 },
                    `spending_${spendingGroupBy}.csv`
                  )
                }
              >
                CSV ダウンロード
              </button>
            </div>
            <ReactECharts option={spendingOption} style={{ height: 420 }} notMerge lazyUpdate onEvents={spendingChartEvents} />
            <div className="meta-note">棒をクリックすると費目の詳細が表示されます。</div>
            {selectedSpendingField && (
              <div className="detail-panel">
                <div className="detail-title">
                  選択費目: {selectedSpendingField}
                  {selectedSpendingGroup ? ` (選択グループ: ${selectedSpendingGroup})` : ''}
                </div>
                <div className="table-wrap detail-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>グループ</th>
                        <th>回答者数</th>
                        <th>{selectedSpendingField} 合計</th>
                        <th>1人あたり平均</th>
                      </tr>
                    </thead>
                    <tbody>
                      {spendingDetailRows.map((row) => (
                        <tr key={row.group} className={row.group === selectedSpendingGroup ? 'detail-selected' : ''}>
                          <td>{row.group}</td>
                          <td>{formatNumber(row.respondents)}</td>
                          <td>{formatNumber(row.value)}</td>
                          <td>{formatNumber(row.perRespondent)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </article>

          <article className="chart-card">
            <div className="chart-head">
              <h3 className="chart-title">満足要因比較 (レーダー)</h3>
              <button
                className="btn-ghost"
                onClick={() =>
                  handleDownload(
                    'satisfaction',
                    { group_by: satisfactionGroupBy, top_n_groups: 8 },
                    `satisfaction_${satisfactionGroupBy}.csv`
                  )
                }
              >
                CSV ダウンロード
              </button>
            </div>
            <ReactECharts option={satisfactionOption} style={{ height: 420 }} notMerge lazyUpdate />
          </article>

          <article className="chart-card">
            <div className="chart-head">
              <h3 className="chart-title">個人属性サマリー（性別・年代）</h3>
            </div>
            <ReactECharts option={attributesGenderOption} style={{ height: 240 }} notMerge lazyUpdate />
            <ReactECharts option={attributesSexAgeOption} style={{ height: 240 }} notMerge lazyUpdate />
            <div className="meta-note">年代上位: {ageSummaryText}</div>
          </article>

          <article className="chart-card">
            <div className="chart-head">
              <h3 className="chart-title">時系列推移</h3>
              <button className="btn-ghost" onClick={() => handleDownload('timeseries', {}, 'timeseries.csv')}>
                CSV ダウンロード
              </button>
            </div>
            <ReactECharts option={timeseriesOption} style={{ height: 420 }} notMerge lazyUpdate />
          </article>
        </div>
      </section>

      <section className="panel">
        <div className="chart-head">
          <h2 className="panel-title">5. 個票ドリルダウン（集計の裏付け確認用・上限100件）</h2>
          <button
            className="btn-ghost"
            onClick={() => handleDownload('drilldown', { limit: 100 }, 'drilldown.csv')}
            disabled={Boolean(drilldown.suppressed)}
          >
            CSV ダウンロード（上限100件）
          </button>
        </div>
        <div className="notice-box" style={{ marginBottom: 10 }}>
          <div>
            <strong>利用上の制限:</strong> 個票ドリルダウンは<strong>集計の裏付け確認用であり、個人の特定には使わないこと</strong>。
            表示・CSV出力ともに<strong>上限100件</strong>とし、識別子（record_id・source_file等）は表示しません。
          </div>
          <div className="meta-note">
            自由記述（F1・F2・F3の生テキスト列）は列挙しません。自由記述項目は集計での提示（F1_c・F2_cの構成比等）を主とします。
            該当件数が設定の小標本閾値（現在 {appSettings.small_n_threshold}件）未満の場合は、標本不足のため個票を表示しません。
          </div>
        </div>
        {drilldown.suppressed ? (
          <div className="notice-box notice-warn" role="note">
            <strong>標本不足のため表示しない:</strong>{' '}
            {drilldown.message || `該当件数（${formatNumber(drilldown.records)}件）が小標本閾値未満のため個票を表示しません。`}
            （該当件数: {formatNumber(drilldown.records)}件）
          </div>
        ) : (
          <>
            {drilldown.message && <p className="meta-note">{drilldown.message}</p>}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    {tableColumns.map((col) => (
                      <th key={col}>{col}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {drilldown.rows.slice(0, 100).map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      {tableColumns.map((col) => (
                        <td key={col}>{String(row[col] ?? '')}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>
      </>)}
      </ErrorBoundary>
      <footer className="meta-note" style={{ padding: '16px 4px' }}>
        {SOURCE_CREDIT}。個票データはこのPC内でのみ処理されます。
      </footer>
    </div>
  )
}

export default App
