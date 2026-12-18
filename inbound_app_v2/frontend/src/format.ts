/** 数値表示の共通整形。単位と小数桁を指標に合わせて誤読を防ぐ。 */

export type CellLike = {
  value: number | null
  unit: string
  n_valid: number
  n_total: number
  n_matched?: number | null
  n_unspent?: number
  n_unknown?: number
  n_not_applicable?: number
  n_blank?: number
  missing_rate: number | null
  missing_rate_weighted?: number | null
  flags: string[]
  note?: string
  denominator?: string
  sensitivity?: { zero_imputed: number; mean_imputed: number } | null
}

const SURVEY_LABEL: Record<string, string> = {
  A1: '全国調査（A1）',
  B1: '地域調査（B1）',
  B2: 'クルーズ調査（B2）',
}
const QUARTER_LABEL: Record<string, string> = {
  Q1: '1-3月期', Q2: '4-6月期', Q3: '7-9月期', Q4: '10-12月期',
}

/** A1_2024Q2 → 2024年4-6月期・全国調査（A1） */
export function datasetLabel(id: string): string {
  const m = id.match(/^(A1|B1|B2)_(\d{4})(Q[1-4])$/)
  if (!m) return id
  return `${m[2]}年${QUARTER_LABEL[m[3]]}・${SURVEY_LABEL[m[1]]}`
}

const UNIT_SUFFIX: Record<string, string> = {
  '円/人': '円',
  '円/購入者': '円',
  '円/人泊': '円/泊',
  '円/人日': '円/日',
  '泊': '泊',
  '日': '日',
  '人': '人',
  '点': '点',
}

function suffixFor(unit: string): string {
  if (unit in UNIT_SUFFIX) return UNIT_SUFFIX[unit]
  return unit.replace('/人', '').replace('/購入者', '')
}

function decimalsFor(unit: string): number {
  if (unit === '泊' || unit === '日') return 1
  if (unit === '点' || unit.includes('スコア')) return 2
  return 0
}

export function formatValue(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined) return '-'
  if (unit === '割合') return `${(value * 100).toFixed(1)}%`
  const d = decimalsFor(unit)
  const num = value.toLocaleString('ja-JP', {
    minimumFractionDigits: d, maximumFractionDigits: d,
  })
  const suffix = suffixFor(unit)
  return suffix ? `${num}${suffix}` : num
}

/** 差の表示。割合はポイント（pt）、それ以外は単位付き符号表示。 */
export function formatDiff(
  diff: number | null | undefined, shareDiffPoints: number | null | undefined, unit: string,
): string {
  if (unit === '割合') {
    if (shareDiffPoints === null || shareDiffPoints === undefined) return '-'
    const sign = shareDiffPoints > 0 ? '+' : ''
    return `${sign}${shareDiffPoints.toFixed(1)}pt`
  }
  if (diff === null || diff === undefined) return '-'
  const d = decimalsFor(unit)
  const sign = diff > 0 ? '+' : ''
  const suffix = suffixFor(unit)
  return `${sign}${diff.toLocaleString('ja-JP', {
    minimumFractionDigits: d, maximumFractionDigits: d,
  })}${suffix}`
}

export function formatCell(cell: CellLike | null | undefined): string {
  if (!cell) return '-'
  if (cell.value === null || cell.value === undefined) {
    if (cell.flags?.includes('表示抑制（標本不足）')) {
      return '表示抑制（標本不足）'
    }
    return cell.note ? `算出不能（${cell.note}）` : ((cell.flags ?? []).join(' / ') || '算出不能')
  }
  const parts = [formatValue(cell.value, cell.unit)]
  const showMatched = cell.n_matched != null
    && !(cell.n_matched === cell.n_valid && cell.unit !== '割合' && cell.unit !== '人')
  const n = showMatched
    ? `該当${cell.n_matched!.toLocaleString('ja-JP')}人／分母${cell.n_valid.toLocaleString('ja-JP')}人`
    : `有効回答${cell.n_valid.toLocaleString('ja-JP')}人`
  parts.push(n)
  if (cell.missing_rate != null && cell.missing_rate > 0) {
    parts.push(`無回答等${(cell.missing_rate * 100).toFixed(1)}%`)
  }
  return `${parts[0]}（${parts.slice(1).join('、')}）`
}

/** 分母・無回答内訳・感度範囲の詳細文字列。各表の「詳細」欄で共通利用する。 */
export function formatCellDetail(cell: CellLike | null | undefined): string {
  if (!cell) return '-'
  const bits: string[] = []
  if (cell.denominator) bits.push(`分母: ${cell.denominator}`)
  bits.push(`全体${(cell.n_total ?? 0).toLocaleString('ja-JP')}人`)
  bits.push(`有効${(cell.n_valid ?? 0).toLocaleString('ja-JP')}人`)
  if (cell.n_matched != null) bits.push(`該当${cell.n_matched.toLocaleString('ja-JP')}人`)
  if (cell.n_unknown) bits.push(`不明${cell.n_unknown.toLocaleString('ja-JP')}人`)
  if (cell.n_unspent) bits.push(`未支出(-99)${cell.n_unspent.toLocaleString('ja-JP')}人`)
  else if (cell.n_not_applicable) bits.push(`非該当${cell.n_not_applicable.toLocaleString('ja-JP')}人`)
  if (cell.n_blank) bits.push(`空欄${cell.n_blank.toLocaleString('ja-JP')}人`)
  if (cell.missing_rate != null) {
    bits.push(`無回答等（非加重）${(cell.missing_rate * 100).toFixed(1)}%`)
  }
  if (cell.missing_rate_weighted != null) {
    bits.push(`無回答等（加重）${(cell.missing_rate_weighted * 100).toFixed(1)}%`)
  }
  if (cell.sensitivity) {
    const zeroLabel = cell.unit.includes('円') ? '0円' : '0'
    bits.push(
      `感度範囲: 無回答を${zeroLabel}とみなすと${formatValue(cell.sensitivity.zero_imputed, cell.unit)}`
      + `（平均補完時は${formatValue(cell.sensitivity.mean_imputed, cell.unit)}）`
    )
  }
  if (cell.note) bits.push(cell.note)
  return bits.join('／')
}

export function formatPctChange(pct: number | null | undefined): string {
  if (pct === null || pct === undefined) return '-'
  const v = pct * 100
  const sign = v > 0 ? '+' : ''
  return `${sign}${v.toFixed(1)}%`
}

export const SOURCE_CREDIT = '観光庁『インバウンド消費動向調査』個票データより算出'

export type SettingsLike = {
  weighted: boolean
  small_n_threshold: number
  small_n_mode: 'warn' | 'suppress'
  missing_rate_threshold: number
}

export const DEFAULT_APP_SETTINGS: SettingsLike = {
  weighted: true,
  small_n_threshold: 30,
  small_n_mode: 'warn',
  missing_rate_threshold: 0.10,
}

export function formatSettingsSummary(s: SettingsLike): string {
  const weightText = s.weighted ? 'ウェイトバック集計' : '非加重（参考）'
  const modeText = s.small_n_mode === 'suppress' ? '表示抑制（標本不足）' : '警告付き表示'
  const mrPct = `${Math.round(s.missing_rate_threshold * 1000) / 10}%`
  return `${weightText}／小標本閾値 ${s.small_n_threshold}件（${modeText}）／欠損率警告 ${mrPct}`
}

export function triggerBlobDownload(blob: Blob, fileName: string): void {
  const url = window.URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = fileName
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.URL.revokeObjectURL(url)
}
