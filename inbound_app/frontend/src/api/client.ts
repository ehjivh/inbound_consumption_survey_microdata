/**
 * api/client.ts
 * FastAPI バックエンドへのリクエストラッパー
 */

const BASE = '/api'

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...options?.headers },
    ...options,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error((err as { detail?: string }).detail || res.statusText)
  }
  return res.json() as Promise<T>
}

// ── Types ─────────────────────────────────────────────────────

export interface SegmentCondition {
  variable: string
  operator: string
  value: string | number | string[]
}

export interface Segment {
  name: string
  logic: 'AND' | 'OR'
  conditions: SegmentCondition[]
  color?: string
}

export interface SegmentRules {
  dmo_name: string
  segments: Segment[]
}

export interface TrendRow {
  survey_year: string
  survey_quarter: string
  visitor_group: string
  avg_expenditure: number
  avg_nights: number
  weighted_count: number
}

export interface ExpenditureRow {
  visitor_group: string
  [category: string]: number | string
}

export interface SankeyData {
  nodes: string[]
  links: { source: number; target: number; value: number; source_label?: string; target_label?: string }[]
}

export interface FilterOptions {
  survey_year: string[]
  survey_quarter: string[]
  nationality: string[]
  visit_count: string[]
  purpose: string[]
}

export interface SenshuFlowItem { place: string; count: number }
export interface SenshuFlowData {
  senshu_keywords: string[]
  before: SenshuFlowItem[]
  after:  SenshuFlowItem[]
}

export interface CoOccurrenceNode {
  id: string
  label: string
  count: number
}

export interface CoOccurrenceEdge {
  source: string
  target: string
  count: number
}

export interface CoOccurrenceData {
  nodes: CoOccurrenceNode[]
  edges: CoOccurrenceEdge[]
}

export interface PersonaSampleRecord {
  nationality: string | null
  age_group: string | null
  visit_count: string | null
  attributes: Record<string, string | number | null>
  expenditures: Record<string, number>
  route: string[]
  record_keys?: Record<string, string | number>
}

export interface PersonaSampleResponse {
  segment_name: string
  sample_size: number
  records: PersonaSampleRecord[]
}

export interface OverviewTrendPoint {
  survey_year: string
  survey_quarter: string
  total_visitors: number
  total_expenditure: number
}

export interface OverviewTrendsResponse {
  data: OverviewTrendPoint[]
}

export interface OverviewCompositionItem {
  code: string
  weighted_visitors: number
  share_pct: number
}

export interface OverviewCompositionResponse {
  nationality: OverviewCompositionItem[]
  purpose: OverviewCompositionItem[]
}

export interface OverviewPrefectureItem {
  prefecture_id: string
  prefecture_name: string
  weighted_visitors: number
  est_expenditure: number
  visit_rate_pct: number
}

export interface OverviewPrefecturesResponse {
  data: OverviewPrefectureItem[]
}

export interface DataDictionaryCategory {
  code: string
  label: string
}

export interface DataDictionaryItem {
  source: 'A1' | 'B1' | string
  variable: string
  label: string
  type: string
  categories: DataDictionaryCategory[]
}

export interface DataDictionaryResponse {
  items: DataDictionaryItem[]
  total: number
}

export interface DictionaryStatPoint {
  code: string
  label: string
  weighted_count: number
  share_pct: number
}

export interface DictionaryStatVariable {
  variable: string
  label: string
  type: string
  category_count: number
  points: DictionaryStatPoint[]
}

export interface DictionaryStatsResponse {
  source: 'A1' | 'B1' | string
  variables: DictionaryStatVariable[]
}

export type ParquetStatus = { exists: boolean; rows?: number; min_year?: string; max_year?: string; error?: string }
export interface UploadHistoryEntry {
  hash: string
  filename: string
  survey_type: string
  survey_year: string
  survey_quarter: string
  rows: number
  uploaded_at: string
}
export interface UploadStatusResponse {
  parquet: { [key: string]: ParquetStatus }
  history: UploadHistoryEntry[]
}

export interface PlaceEntry { id: string; name: string; prefecture: string; prefecture_id: string }
export interface PrefectureGroup { id: string; name: string; places: { id: string; name: string }[] }
export interface PlacesResponse { prefectures: PrefectureGroup[]; flat: PlaceEntry[] }

// ── API Functions ──────────────────────────────────────────────

export const api = {
  // Settings
  getSettings: () => request<SegmentRules>('/settings'),
  updateSettings: (rules: SegmentRules) =>
    request<{ status: string }>('/settings', {
      method: 'PUT',
      body: JSON.stringify(rules),
    }),
  previewSql: () => request<{ sql: string; dmo_name: string }>('/settings/preview-sql'),
  getColumns: () => request<Record<string, string[]>>('/settings/columns'),
  getPlaces: () => request<PlacesResponse>('/settings/places'),

  // Upload
  uploadCsv: async (file: File, surveyYear?: string, surveyQuarter?: string, surveyType?: string) => {
    const fd = new FormData()
    fd.append('file', file)
    if (surveyYear)    fd.append('survey_year', surveyYear)
    if (surveyQuarter) fd.append('survey_quarter', surveyQuarter)
    if (surveyType)    fd.append('survey_type', surveyType)
    const res = await fetch(`${BASE}/upload`, { method: 'POST', body: fd })
    if (res.status === 409) {
      // 重複ファイル — エラーではなく duplicate ステータスとして返す
      const body = await res.json().catch(() => ({ detail: '重複ファイルです。' }))
      return { status: 'duplicate', message: (body as { detail?: string }).detail ?? '重複ファイルです。' } as { status: 'duplicate'; message: string }
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error((err as { detail?: string }).detail || res.statusText)
    }
    return res.json()
  },
  uploadStatus: () => request<UploadStatusResponse>('/upload/status'),
  deleteHistoryEntry: (fileHash: string) => request<{ status: string; deleted: string }>(`/upload/history/${fileHash}`, { method: 'DELETE' }),

  // Analysis
  getFilters: () => request<FilterOptions>('/filters'),
  getTrends: (params: Record<string, string[]>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    return request<TrendRow[]>(`/trends?${qs}`)
  },
  getExpenditure: (params: Record<string, string[]>, category?: string) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    if (category) qs.set('category', category)
    return request<ExpenditureRow[]>(`/expenditure?${qs}`)
  },
  getSankey: (params: Record<string, string[]>, focusNode?: string | null) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    if (focusNode) qs.set('focus_node', focusNode)
    return request<SankeyData>(`/sankey?${qs}`)
  },
  getSenshuFlow: (params: Record<string, string[]>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    return request<SenshuFlowData>(`/senshu-flow?${qs}`)
  },
  getSegments: (params: Record<string, string[]>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    return request<{ visitor_group: string; weighted_count: number; sample_count: number }[]>(`/segments?${qs}`)
  },
  getCoOccurrence: (params: Record<string, string[]>, segmentName: string, minPairCount = 2, topNPairs = 120) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    qs.set('segment_name', segmentName)
    qs.set('min_pair_count', String(minPairCount))
    qs.set('top_n_pairs', String(topNPairs))
    return request<CoOccurrenceData>(`/analysis/co-occurrence?${qs}`)
  },
  getPersonaSample: (params: Record<string, string[]>, segmentName: string, sampleSize = 5) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, vals]) => vals.forEach(v => qs.append(k, v)))
    qs.set('segment_name', segmentName)
    qs.set('sample_size', String(sampleSize))
    return request<PersonaSampleResponse>(`/analysis/persona-sample?${qs}`)
  },
  getOverviewTrends: () => request<OverviewTrendsResponse>('/overview/trends'),
  getOverviewComposition: () => request<OverviewCompositionResponse>('/overview/composition'),
  getOverviewPrefectures: () => request<OverviewPrefecturesResponse>('/overview/prefectures'),
  getOverviewDictionary: () => request<DataDictionaryResponse>('/overview/dictionary'),
  getOverviewDictionaryStats: (source: 'A1' | 'B1' = 'A1', maxVariables = 8, topN = 10) =>
    request<DictionaryStatsResponse>(`/overview/dictionary-stats?source=${source}&max_variables=${maxVariables}&top_n=${topN}`),
  health: () => request<{ status: string }>('/health'),
}
