import axios from 'axios'
import type {
  AggregateSettingsInput,
  AttributesResponse,
  DrilldownResponse,
  ExportCellsRequest,
  FilterOptionsResponse,
  FlowResponse,
  GlobalFilters,
  SatisfactionResponse,
  SettingsResponse,
  SpendingResponse,
  StatusResponse,
  TimeSeriesResponse
} from './types'

const fallbackBaseURL = import.meta.env.DEV ? '' : 'http://127.0.0.1:8000'
const resolvedBaseURL = import.meta.env.VITE_API_BASE_URL ?? fallbackBaseURL

const client = axios.create({
  baseURL: resolvedBaseURL,
  timeout: 180000
})

export async function fetchStatus(): Promise<StatusResponse> {
  const { data } = await client.get('/api/system/status')
  return data
}

export async function loadDefaultData() {
  const { data } = await client.post('/api/data/load-default')
  return data
}

export async function uploadData(
  csvFiles: File[],
  metadataFiles?: {
    inboundSurveyMetadata?: File
    places?: File
    prefectures?: File
  }
) {
  const form = new FormData()
  for (const file of csvFiles) {
    form.append('csv_files', file)
  }

  if (metadataFiles?.inboundSurveyMetadata) {
    form.append('inbound_survey_metadata', metadataFiles.inboundSurveyMetadata)
  }
  if (metadataFiles?.places) {
    form.append('places', metadataFiles.places)
  }
  if (metadataFiles?.prefectures) {
    form.append('prefectures', metadataFiles.prefectures)
  }

  const { data } = await client.post('/api/data/upload', form, {
    headers: { 'Content-Type': 'multipart/form-data' }
  })
  return data
}

export async function fetchFilterOptions(): Promise<FilterOptionsResponse> {
  const { data } = await client.get('/api/data/filters')
  return data
}

export async function fetchFlow(filters: GlobalFilters, direction: 'entry' | 'exit'): Promise<FlowResponse> {
  const { data } = await client.post('/api/analysis/flow', {
    filters,
    direction,
    top_n_links: 120
  })
  return data
}

export async function fetchSpending(
  filters: GlobalFilters,
  groupBy: 'nationality' | 'prefecture' | 'survey_round'
): Promise<SpendingResponse> {
  const { data } = await client.post('/api/analysis/spending', {
    filters,
    group_by: groupBy,
    top_n: 15
  })
  return data
}

export async function fetchSatisfaction(
  filters: GlobalFilters,
  groupBy: 'nationality' | 'prefecture' | 'survey_round'
): Promise<SatisfactionResponse> {
  const { data } = await client.post('/api/analysis/satisfaction', {
    filters,
    group_by: groupBy,
    top_n_groups: 8
  })
  return data
}

export async function fetchTimeSeries(filters: GlobalFilters): Promise<TimeSeriesResponse> {
  const { data } = await client.post('/api/analysis/timeseries', { filters })
  return data
}

export async function fetchAttributes(filters: GlobalFilters): Promise<AttributesResponse> {
  try {
    const { data } = await client.post('/api/analysis/attributes', {
      filters,
      top_n: 12
    })
    return data
  } catch (error) {
    if (axios.isAxiosError(error)) {
      return { records: 0, sex_age: [], gender: [], age: [] }
    }
    throw error
  }
}

export async function fetchDrilldown(filters: GlobalFilters): Promise<DrilldownResponse> {
  const { data } = await client.post('/api/analysis/drilldown', {
    filters,
    conditions: {},
    limit: 100
  })
  return data
}

export async function downloadReport(
  report: 'flow' | 'spending' | 'satisfaction' | 'timeseries' | 'drilldown',
  filters: GlobalFilters,
  params: Record<string, unknown>
): Promise<Blob> {
  const response = await client.post(
    '/api/export/csv',
    { report, filters, params },
    { responseType: 'blob' }
  )
  return response.data as Blob
}

// --- Phase 1 取り込み基盤 ---
export async function fetchIngestDatasets() {
  const { data } = await client.get('/api/ingest/datasets')
  return data
}
export async function scanIngestFolder(folder: string) {
  const { data } = await client.post('/api/ingest/scan-folder', { folder })
  return data
}
export async function registerIngestFolder(
  folder: string,
  confirmedIds: string[],
  confirmedCsvPaths?: string[],
) {
  const { data } = await client.post('/api/ingest/register-folder', {
    folder,
    confirmed_ids: confirmedIds,
    ...(confirmedCsvPaths ? { confirmed_csv_paths: confirmedCsvPaths } : {}),
  })
  return data
}
export async function detectIngest(csvName: string, xlsxName = '') {
  const { data } = await client.post('/api/ingest/detect', {
    csv_name: csvName,
    xlsx_name: xlsxName,
  })
  return data
}

// --- Phase 2 集計エンジン ---
export async function fetchAggregateIndicators(
  datasetIds: string[],
  groupBy: string,
  settings?: AggregateSettingsInput,
) {
  const { data } = await client.post('/api/aggregate/indicators', {
    dataset_ids: datasetIds,
    group_by: groupBy,
    ...(settings ? { settings } : {}),
  })
  return data
}

// --- Phase 3 地域定義と比較 ---
export async function fetchRegions() {
  const { data } = await client.get('/api/regions')
  return data
}
export async function createRegion(definition: Record<string, unknown>) {
  const { data } = await client.post('/api/regions', definition)
  return data
}
export async function updateRegion(id: string, definition: Record<string, unknown>) {
  const { data } = await client.put(`/api/regions/${encodeURIComponent(id)}`, definition)
  return data
}
export async function deleteRegion(id: string) {
  const { data } = await client.delete(`/api/regions/${encodeURIComponent(id)}`)
  return data
}
export async function searchPlaces(q: string, prefectureNo?: number) {
  const { data } = await client.get('/api/regions/places', {
    params: { q, prefecture_no: prefectureNo }
  })
  return data
}
export async function compareRegion(body: Record<string, unknown>) {
  const { data } = await client.post('/api/regions/compare', body)
  return data
}
export async function uploadIngest(
  csv: File,
  xlsx: File,
  survey: string,
  year: number,
  quarter: number,
  release?: string,
) {
  const form = new FormData()
  form.append('csv_file', csv)
  form.append('xlsx_file', xlsx)
  form.append('survey', survey)
  form.append('year', String(year))
  form.append('quarter', String(quarter))
  if (release) form.append('release', release)
  const { data } = await client.post('/api/ingest/upload', form)
  return data
}
export async function fetchIngestReport(datasetId: string) {
  const { data } = await client.get(
    `/api/ingest/datasets/${encodeURIComponent(datasetId)}/report`)
  return data
}
export async function exportRegion(id: string) {
  const { data } = await client.get(`/api/regions/${encodeURIComponent(id)}/export`)
  return data
}
export async function importRegion(definition: Record<string, unknown>) {
  const { data } = await client.post('/api/regions/import', definition)
  return data
}

// --- Phase 4 人ベース分析 ---
export async function fetchPeopleAxes(datasetId?: string, survey?: string) {
  const { data } = await client.get('/api/people/axes', {
    params: {
      ...(datasetId ? { dataset_id: datasetId } : {}),
      ...(survey ? { survey } : {}),
    },
  })
  return data
}

export async function fetchPeopleProfile(body: Record<string, unknown>) {
  const { data } = await client.post('/api/people/profile', body)
  return data
}

export async function comparePeople(body: Record<string, unknown>) {
  const { data } = await client.post('/api/people/compare', body)
  return data
}

// --- Phase 4 時系列分析 ---
export async function fetchTimeSeriesCatalog(survey = 'A1') {
  const { data } = await client.get('/api/timeseries/catalog', {
    params: { survey },
  })
  return data
}

export async function analyzeTimeSeries(body: Record<string, unknown>) {
  const { data } = await client.post('/api/timeseries/analyze', body)
  return data
}

// --- Phase 5 設定・サーバー強制CSVエクスポート ---
export async function fetchSettings(): Promise<SettingsResponse> {
  const { data } = await client.get('/api/settings')
  return data
}

export async function updateSettings(
  settings: Partial<AggregateSettingsInput>,
): Promise<SettingsResponse> {
  const { data } = await client.put('/api/settings', settings)
  return data
}

export async function exportCellsCsv(body: ExportCellsRequest): Promise<Blob> {
  const response = await client.post('/api/export/cells', body, {
    responseType: 'blob',
  })
  return response.data as Blob
}
