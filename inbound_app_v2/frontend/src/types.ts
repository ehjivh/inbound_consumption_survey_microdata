export type GlobalFilters = {
  survey_rounds: string[]
  nationalities: string[]
  entry_ports: string[]
  exit_ports: string[]
  prefectures: string[]
}

export type StatusResponse = {
  ready: boolean
  rows: number
  columns: number
  file_count: number
  files: string[]
  message: string
}

export type FilterOptionsResponse = {
  survey_rounds: string[]
  nationalities: string[]
  entry_ports: string[]
  exit_ports: string[]
  prefectures: string[]
}

export type FlowResponse = {
  nodes: Array<{ name: string }>
  links: Array<{ source: number; target: number; value: number; source_name: string; target_name: string }>
  records: number
}

export type SpendingRow = {
  group: string
  respondents: number
  宿泊費: number
  飲食費: number
  交通費: number
  娯楽等サービス費: number
  買物代: number
  総消費額: number
  平均消費額: number
}

export type SpendingResponse = {
  records: number
  items: SpendingRow[]
}

export type SatisfactionReason = {
  reason_key: string
  reason: string
  count: number
}

export type SatisfactionGroup = {
  group: string
  respondents: number
  reasons: SatisfactionReason[]
}

export type SatisfactionResponse = {
  groups: SatisfactionGroup[]
  top_reasons: SatisfactionReason[]
  records: number
}

export type TimeSeriesRow = {
  period: string
  year: number | null
  quarter: number | null
  survey_round_label: string | null
  訪問者数: number
  平均消費額: number
  総消費額: number
  平均満足度指標: number | null
}

export type TimeSeriesResponse = {
  records: number
  items: TimeSeriesRow[]
}

export type AttributeCount = {
  age?: string
  gender?: string
  sex_age?: string
  count: number
}

export type AttributesResponse = {
  records: number
  sex_age: AttributeCount[]
  gender: AttributeCount[]
  age: AttributeCount[]
}

export type DrilldownRow = Record<string, unknown>

export type DrilldownResponse = {
  records: number
  rows: DrilldownRow[]
  suppressed?: boolean
  small_n_threshold?: number
  limit?: number
  message?: string
  notice?: string
  source_credit?: string
}

// --- Phase 4/5 共通設定・人ベース・時系列 ---
export type AggregateSettingsInput = {
  weighted: boolean
  small_n_threshold: number
  small_n_mode: 'warn' | 'suppress'
  missing_rate_threshold: number
}

export type SettingsResponse = {
  settings: AggregateSettingsInput
  defaults: AggregateSettingsInput
  source_credit: string
}

export type ExportCellsRequest = {
  title: string
  filename: string
  mode?: 'single' | 'compare'
  extra_columns?: string[]
  metadata?: Record<string, unknown>
  target_label?: string
  comparison_label?: string
  rows: Array<Record<string, unknown>>
  settings?: AggregateSettingsInput
}

export type SegmentChoice = {
  code: string
  label: string
}

export type SegmentAxis = {
  key: string
  label: string
  primary: boolean
  variable: string | null
  available: boolean
  unavailable_reason: string
  choices: SegmentChoice[]
}

export type PeopleAxesResponse = {
  source_credit: string
  dataset_id: string | null
  survey: string
  axes: SegmentAxis[]
}

export type TimeSeriesMetricCatalogItem = {
  key: string
  label: string
  unit: string
  calculable: boolean
  note: string
  default_selected: boolean
}

export type TimeSeriesCatalogResponse = {
  source_credit: string
  survey: string
  metrics: TimeSeriesMetricCatalogItem[]
  composition_axes: Array<{ key: string; label: string }>
}

export type TimeSeriesChange = {
  calculable: boolean
  reason: string
  baseline_dataset_id: string | null
  baseline_period_label: string | null
  diff: number | null
  ratio: number | null
  pct_change: number | null
  share_diff_points: number | null
  missing_rate_diff: number | null
  missing_rate_weighted_diff: number | null
  flags: string[]
  note: string
}
