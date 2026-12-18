import { useEffect, useState } from 'react'
import {
  compareRegion, createRegion, deleteRegion, exportCellsCsv, exportRegion, fetchRegions,
  importRegion, searchPlaces, updateRegion,
} from '../api'
import {
  SOURCE_CREDIT, datasetLabel, formatCell, formatDiff, formatValue,
  triggerBlobDownload, type CellLike,
} from '../format'
import type { AggregateSettingsInput } from '../types'
import type { IngestDataset } from './DataManagement'
import SettingsBar from './SettingsBar'

type Place = { code: string; name: string; prefecture_no: number | null }
type Region = {
  id: string
  name: string
  description?: string
  preset?: boolean
  prefecture_nos: number[]
  places: Place[]
  airport_codes: string[]
  exclude_place_codes: string[]
  must_match_airport_codes?: string[]
  exclude_if_place_codes?: string[]
  target_se_rate?: number
  prefecture_se_rates?: Array<{ prefecture_no: number; target_se_rate: number }>
}
type ContrastRow = {
  key: string
  label: string
  section?: string
  target: CellLike | null
  comparison: CellLike | null
  diff: number | null
  ratio: number | null
  share_diff_points: number | null
  missing_rate_diff: number | null
  missing_rate_weighted_diff?: number | null
  flags: string[]
}

const KPI_KEYS = ['visitors', 'avg_nights', 'spending_total_per_person', 'spending_per_night']

function hasHighSeRate(r?: Region | null): boolean {
  if (!r) return false
  if (r.target_se_rate != null && r.target_se_rate >= 0.2) return true
  return (r.prefecture_se_rates ?? []).some((p) => p.target_se_rate >= 0.2)
}

function isPrefectureWideDefinition(r?: Region | null): boolean {
  if (!r) return false
  const explicit = new Set(r.prefecture_nos ?? [])
  if (explicit.size === 0) return false
  const placePrefs = (r.places ?? [])
    .map((p) => p.prefecture_no)
    .filter((no): no is number => no != null)
  const allCovered = placePrefs.every((no) => explicit.has(no))
  return allCovered
    && (r.must_match_airport_codes ?? []).length === 0
    && (r.exclude_if_place_codes ?? []).length === 0
}

function cellDetail(cell: CellLike | null): string {
  if (!cell) return ''
  const bits: string[] = []
  if (cell.denominator) bits.push(`分母: ${cell.denominator}`)
  bits.push(`全体${cell.n_total.toLocaleString('ja-JP')}人`)
  if (cell.n_unknown) bits.push(`不明${cell.n_unknown}人`)
  if (cell.n_unspent) bits.push(`未支出${cell.n_unspent}人`)
  else if (cell.n_not_applicable) bits.push(`非該当${cell.n_not_applicable}人`)
  if (cell.n_blank) bits.push(`空欄${cell.n_blank}人`)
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

function kpiDisplayValue(cell: CellLike | null): string {
  if (!cell) return '-'
  if (cell.value === null || cell.value === undefined) {
    if (cell.flags?.includes('表示抑制（標本不足）')) return '表示抑制（標本不足）'
    return '算出不能'
  }
  return formatValue(cell.value, cell.unit)
}

/** 地域比較画面: ①データ ②地域 ③比較対象を選んで、特色と現状を読む。 */
export default function RegionCompare({
  datasets,
  settings,
  onOpenSettings,
}: {
  datasets: IngestDataset[]
  settings: AggregateSettingsInput
  onOpenSettings: () => void
}) {
  const [datasetId, setDatasetId] = useState('')
  const [regions, setRegions] = useState<Region[]>([])
  const [prefectures, setPrefectures] = useState<
    Array<{ no: number; name: string; target_se_rate: number }>>([])
  const [targetId, setTargetId] = useState('')
  const [mode, setMode] = useState('outside')
  const [otherId, setOtherId] = useState('')
  const [result, setResult] = useState<any>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [showAllRanking, setShowAllRanking] = useState(false)
  // 地域定義編集フォーム
  const [editId, setEditId] = useState<string | null>(null)
  const [formName, setFormName] = useState('')
  const [formPrefs, setFormPrefs] = useState<number[]>([])
  const [formPlaces, setFormPlaces] = useState<Place[]>([])
  const [formAirports, setFormAirports] = useState('')
  const [formExcludes, setFormExcludes] = useState('')
  const [formMustAirports, setFormMustAirports] = useState('')
  const [formExcludeIfPlaces, setFormExcludeIfPlaces] = useState('')
  const [placeQuery, setPlaceQuery] = useState('')
  const [placePrefFilter, setPlacePrefFilter] = useState<string>('')
  const [placeHits, setPlaceHits] = useState<any[]>([])

  const reloadRegions = () => fetchRegions().then((data) => {
    setRegions(data.regions ?? [])
    setPrefectures(data.prefectures ?? [])
  }).catch(() => setError('地域定義を取得できませんでした'))

  useEffect(() => { reloadRegions() }, [])
  useEffect(() => {
    if (!datasetId && datasets.length) setDatasetId(datasets[0].dataset_id)
  }, [datasets, datasetId])
  useEffect(() => {
    if (!targetId && regions.length) {
      const pref = regions.find((r) => r.id.startsWith('preset:prefecture:'))
      setTargetId((pref ?? regions[0]).id)
    }
    if (!otherId && regions.length) setOtherId(regions[0].id)
  }, [regions, targetId, otherId])

  const target = regions.find((r) => r.id === targetId)
  const prefWide = isPrefectureWideDefinition(target)

  useEffect(() => {
    if (prefWide && mode === 'same_prefecture_other') {
      setMode('outside')
    }
  }, [prefWide, mode])

  const onRun = async () => {
    setBusy(true); setError(''); setMessage('')
    try {
      const data = await compareRegion({
        dataset_ids: [datasetId], target_id: targetId,
        comparison_mode: mode,
        other_region_id: mode === 'other_region' ? otherId : undefined,
        settings,
      })
      setResult(data)
      setShowAllRanking(false)
      setMessage(`${data.weighted_label}／${data.survey}`)
    } catch (e: any) {
      setError(e?.response?.data?.detail
        ?? '地域比較に失敗しました。データと地域の選択を確認してください。')
    } finally { setBusy(false) }
  }

  const onExportContrastCsv = async () => {
    if (!result) return
    setError('')
    const targetName = result.target?.name ?? '対象地域'
    const compName = result.comparison_label ?? '比較対象'
    const fileName = `region_compare_${datasetId}.csv`
    try {
      const rows = (result.contrast ?? []).map((r: ContrastRow) => ({
        section: r.section ?? '指標',
        label: r.label,
        target: r.target,
        comparison: r.comparison,
        diff: r.diff,
        ratio: r.ratio,
        share_diff_points: r.share_diff_points,
        missing_rate_diff: r.missing_rate_diff,
        flags: r.flags ?? [],
      }))
      const blob = await exportCellsCsv({
        title: `地域比較対比表（${targetName} vs ${compName}／${datasetLabel(datasetId)}）`,
        filename: fileName,
        mode: 'compare',
        target_label: targetName,
        comparison_label: compName,
        metadata: {
          '対象データセット': datasetLabel(datasetId),
          '対象地域': targetName,
          '比較対象': compName,
          '対象回答者数': result.counts?.n_target,
          '比較回答者数': result.counts?.n_comparison,
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '対比表CSVのダウンロードに失敗しました。')
    }
  }

  const onExportRankingCsv = async () => {
    if (!result) return
    setError('')
    const targetName = result.target?.name ?? '対象地域'
    const compName = result.comparison_label ?? '比較対象'
    const contrastMap = new Map<string, ContrastRow>(
      (result.contrast ?? []).map((r: ContrastRow) => [r.key, r]),
    )
    const fileName = `region_feature_ranking_${datasetId}.csv`
    try {
      const rows = (result.feature_ranking ?? []).map((e: any) => {
        const matched = contrastMap.get(e.key)
        return {
          section: e.section ?? '特色ランキング',
          label: e.label,
          extra: { '順位': e.rank ?? '対象外' },
          target: matched?.target ?? {
            value: e.target_value,
            unit: '割合',
            denominator: '有効回答',
            n_valid: e.target_denominator_n,
            n_matched: e.target_n_matched,
            n_unspent: e.target_n_unspent,
            n_unknown: null,
            n_blank: null,
            missing_rate: null,
            flags: [],
          },
          comparison: matched?.comparison ?? {
            value: e.comparison_value,
            unit: '割合',
            denominator: '有効回答',
            n_valid: e.comparison_denominator_n,
            n_matched: e.comparison_n_matched,
            n_unspent: e.comparison_n_unspent,
            n_unknown: null,
            n_blank: null,
            missing_rate: null,
            flags: [],
          },
          diff: matched?.diff ?? (e.target_value - e.comparison_value),
          ratio: matched?.ratio ?? (e.comparison_value ? e.target_value / e.comparison_value : null),
          share_diff_points: e.share_diff_points,
          missing_rate_diff: e.missing_rate_diff,
          flags: e.flags ?? [],
        }
      })
      const blob = await exportCellsCsv({
        title: `特色ランキング（${targetName} vs ${compName}／${datasetLabel(datasetId)}）`,
        filename: fileName,
        mode: 'compare',
        extra_columns: ['順位'],
        target_label: targetName,
        comparison_label: compName,
        metadata: {
          '対象データセット': datasetLabel(datasetId),
          '対象地域': targetName,
          '比較対象': compName,
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '特色ランキングCSVのダウンロードに失敗しました。')
    }
  }

  const onExportItineraryCsv = async () => {
    if (!result?.itinerary) return
    setError('')
    const targetName = result.target?.name ?? '対象地域'
    const nTarget = result.counts?.n_target ?? 0
    const fileName = `region_itinerary_${datasetId}.csv`
    const blocks: Array<[string, any[] | undefined]> = [
      ['あわせて訪れた訪問地', result.itinerary?.co_visited_places],
      ['あわせて訪れた都道府県', result.itinerary?.co_visited_prefectures],
      ['地域の中の訪問地', result.itinerary?.internal_places],
      ['対象地域の前に訪れた場所', result.itinerary?.previous_places],
      ['対象地域の後に訪れた場所', result.itinerary?.next_places],
      ['入国港', result.itinerary?.ports?.entry_port],
      ['出国港', result.itinerary?.ports?.exit_port],
    ]
    try {
      const rows: Array<Record<string, unknown>> = []
      for (const [sec, entries] of blocks) {
        for (const e of entries ?? []) {
          const flags = Array.isArray(e.flags) ? [...e.flags] : []
          if (e.suppressed && !flags.includes('表示抑制（標本不足）')) {
            flags.push('表示抑制（標本不足）')
          } else if (e.small_n && !e.suppressed && !flags.includes('小標本警告')) {
            flags.push('小標本警告')
          }
          rows.push({
            section: sec,
            label: e.label,
            cell: {
              value: e.suppressed ? null : e.share_of_target,
              suppressed: Boolean(e.suppressed),
              unit: '割合',
              denominator: '対象地域訪問者',
              n_total: nTarget,
              n_valid: nTarget,
              n_matched: e.n ?? null,
              n_unknown: null,
              n_not_applicable: null,
              n_blank: null,
              missing_rate: null,
              flags,
              note: result.itinerary?.note ?? '',
            },
          })
        }
      }
      const blob = await exportCellsCsv({
        title: `周遊構造（${targetName}／${datasetLabel(datasetId)}）`,
        filename: fileName,
        mode: 'single',
        metadata: {
          '対象データセット': datasetLabel(datasetId),
          '対象地域': targetName,
          '対象回答者数': nTarget,
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '周遊CSVのダウンロードに失敗しました。')
    }
  }

  const onSearchPlaces = async () => {
    setError('')
    try {
      const prefNo = placePrefFilter ? Number(placePrefFilter) : undefined
      const data = await searchPlaces(placeQuery, prefNo)
      setPlaceHits(data.places ?? [])
      if (data.note) setMessage(data.note)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '訪問地の検索に失敗しました。')
    }
  }

  const onSave = async () => {
    setError(''); setMessage('')
    const splitCodes = (s: string) => s.split(/[,\s]+/).filter(Boolean)
    const definition = {
      name: formName,
      prefecture_nos: formPrefs,
      places: formPlaces,
      airport_codes: splitCodes(formAirports),
      exclude_place_codes: splitCodes(formExcludes),
      must_match_airport_codes: splitCodes(formMustAirports),
      exclude_if_place_codes: splitCodes(formExcludeIfPlaces),
    }
    try {
      if (editId) await updateRegion(editId, definition)
      else await createRegion(definition)
      setEditId(null); setFormName(''); setFormPrefs([]); setFormPlaces([])
      setFormAirports(''); setFormExcludes('')
      setFormMustAirports(''); setFormExcludeIfPlaces('')
      await reloadRegions()
      setMessage('地域定義を保存しました')
    } catch (e: any) {
      setError(e?.response?.data?.detail
        ?? '保存に失敗しました。名前と構成要素（都道府県・訪問地・空港）を確認してください。')
    }
  }

  const onEdit = (r: Region) => {
    setEditId(r.preset ? null : r.id)
    setFormName(r.preset ? `${r.name}（複製）` : r.name)
    setFormPrefs(r.prefecture_nos ?? [])
    setFormPlaces(r.places ?? [])
    setFormAirports((r.airport_codes ?? []).join(', '))
    setFormExcludes((r.exclude_place_codes ?? []).join(', '))
    setFormMustAirports((r.must_match_airport_codes ?? []).join(', '))
    setFormExcludeIfPlaces((r.exclude_if_place_codes ?? []).join(', '))
  }

  const onDelete = async () => {
    if (!target || target.preset) return
    if (!window.confirm(`地域定義「${target.name}」を削除しますか？`)) return
    setError(''); setMessage('')
    try {
      await deleteRegion(target.id)
      setTargetId('')
      await reloadRegions()
      setMessage(`地域定義「${target.name}」を削除しました`)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '地域定義の削除に失敗しました。')
    }
  }

  const onExport = async () => {
    if (!target) return
    setError('')
    try {
      const data = await exportRegion(target.id)
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = `${target.name}.json`; a.click()
      URL.revokeObjectURL(url)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '地域定義の書き出しに失敗しました。')
    }
  }

  const onImport = async (file: File) => {
    setError(''); setMessage('')
    try {
      await importRegion(JSON.parse(await file.text()))
      await reloadRegions()
      setMessage('地域定義を読み込みました')
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '地域定義ファイルの読み込みに失敗しました。')
    }
  }

  const contrast: ContrastRow[] = result?.contrast ?? []
  const kpis = KPI_KEYS
    .map((k) => contrast.find((r) => r.key === k))
    .filter(Boolean) as ContrastRow[]
  const sections = [...new Set(contrast.map((r) => r.section ?? '指標'))]
  const allRanking: any[] = result?.feature_ranking ?? []
  const ranking: any[] = showAllRanking ? allRanking : allRanking.slice(0, 15)
  const maxDiff = Math.max(1, ...ranking.map((e) => Math.abs(e.share_diff_points ?? 0)))

  return (
    <section className="panel">
      <h2 className="panel-title">地域比較（地域の特性と現状を見る）</h2>
      <p>{SOURCE_CREDIT}。選んだ地域を比較対象と並べ、差の大きさと
        回答者数・無回答の割合をあわせて示します。強み・弱みの判定は自動では行いません。</p>
      <SettingsBar settings={settings} onOpenSettings={onOpenSettings} />
      {datasets.length === 0 && (
        <p className="message error">先に「データ管理」タブで調査データを取り込んでください。</p>
      )}
      <div className="action-row">
        <label>① データ
          <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
            {datasets.map((d) => (
              <option key={d.dataset_id} value={d.dataset_id}>{datasetLabel(d.dataset_id)}</option>
            ))}
          </select>
        </label>
        <label>② 調べたい地域
          <select value={targetId} onChange={(e) => setTargetId(e.target.value)}>
            {regions.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}{hasHighSeRate(r) ? '（誤差大きめ）' : ''}
              </option>))}
          </select>
        </label>
        <label>③ 比較対象
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="outside">その地域以外（おすすめ）</option>
            <option value="nationwide">全国（その地域を含む）</option>
            <option value="other_region">別の地域と比べる</option>
            <option value="same_prefecture_other" disabled={prefWide}>
              同じ都道府県の他地域{prefWide ? '（市区町村・スポット定義用）' : ''}
            </option>
          </select>
        </label>
        {mode === 'other_region' && (
          <select value={otherId} onChange={(e) => setOtherId(e.target.value)} aria-label="比較する地域">
            {regions.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>)}
        <button className="btn-primary" onClick={onRun} disabled={!datasetId || busy}>
          {busy ? '集計中…' : '比較する'}</button>
        {message && <span className="meta-note">{message}</span>}
      </div>
      <p className="meta-note">全国調査（A1）は国籍や買物の詳しさ、地域調査（B1）は都道府県ごとの
        訪問者数や泊数に向いています。市区町村単位の地域は、訪問地の記録から判定します。</p>
      {target?.description && <p>{target.description}</p>}
      {hasHighSeRate(target) && (
        <p className="message error">この地域（または所属する都道府県）は標本誤差が大きめの区分（目標標準誤差率20%）を含みます。
          細かい属性に分けた数値の解釈には注意してください。</p>
      )}
      {error && <div className="message error">{error}</div>}

      <details>
        <summary>地域定義の作成・編集（市区町村や観光スポットで自分の地域を作る）</summary>
        <div className="action-row">
          <input placeholder="地域名" value={formName}
            onChange={(e) => setFormName(e.target.value)} />
          <select multiple size={4} value={formPrefs.map(String)} aria-label="都道府県（複数選択）"
            onChange={(e) => setFormPrefs(
              Array.from(e.target.selectedOptions).map((o) => Number(o.value)))}>
            {prefectures.map((p) => (
              <option key={p.no} value={p.no}>
                {p.name}{p.target_se_rate >= 0.2 ? '（誤差大きめ）' : ''}
              </option>))}
          </select>
          <input placeholder="空港コード（例: KIX）" value={formAirports}
            onChange={(e) => setFormAirports(e.target.value)} />
          <input placeholder="除外コード（例: 2790005）" value={formExcludes}
            onChange={(e) => setFormExcludes(e.target.value)} />
        </div>
        <div className="action-row">
          <input placeholder="必須空港コード（例: KIX, 関西）" value={formMustAirports}
            onChange={(e) => setFormMustAirports(e.target.value)} style={{ flex: 1 }} />
          <input placeholder="訪問時に除外するコード（通過のみ判定用）" value={formExcludeIfPlaces}
            onChange={(e) => setFormExcludeIfPlaces(e.target.value)} style={{ flex: 1 }} />
        </div>
        <p className="meta-note">都道府県はCtrlキー（MacはCommandキー）を押しながら複数選べます。</p>
        <div className="action-row">
          <select value={placePrefFilter} onChange={(e) => setPlacePrefFilter(e.target.value)}
            aria-label="訪問地検索の都道府県絞り込み" style={{ width: 'auto' }}>
            <option value="">すべての都道府県</option>
            {prefectures.map((p) => (
              <option key={p.no} value={p.no}>{p.name}</option>
            ))}
          </select>
          <input placeholder="訪問地を検索（名称またはコード）" value={placeQuery}
            onChange={(e) => setPlaceQuery(e.target.value)} />
          <button className="btn-secondary" onClick={onSearchPlaces}>訪問地を検索</button>
        </div>
        {placeHits.length > 0 && (
          <div className="action-row">
            <span className="meta-note">
              検索結果: {placeHits.length}件{placeHits.length > 10 ? '（上位10件を表示。都道府県やキーワードで絞り込めます）' : ''}
            </span>
            {placeHits.slice(0, 10).map((p: any) => (
              <button key={p.place_code} className="btn-ghost" onClick={() => setFormPlaces(
                [...formPlaces.filter((x) => x.code !== p.place_code),
                 { code: p.place_code, name: p.place_name, prefecture_no: p.prefecture_no }])}>
                + {p.place_name}（{p.place_code}）
              </button>))}
          </div>
        )}
        <div className="action-row">
          <span>選択中の訪問地:</span>
          {formPlaces.length === 0 && <span>なし</span>}
          {formPlaces.map((p) => (
            <span key={p.code}>{p.name}
              <button aria-label={`${p.name}を外す`} onClick={() =>
                setFormPlaces(formPlaces.filter((x) => x.code !== p.code))}>×</button>
            </span>))}
          <button className="btn-primary" onClick={onSave}>
            {editId ? '定義を更新' : '定義を保存'}</button>
          {target && <button className="btn-ghost" onClick={() => onEdit(target)}>
            {target.preset ? '選択中の地域を複製して編集' : '選択中の定義を編集'}</button>}
          {target && !target.preset && (
            <button className="btn-ghost" onClick={onDelete}>選択中の定義を削除</button>)}
          {target && <button className="btn-ghost" onClick={onExport}>定義をファイルへ書き出す</button>}
          <label>定義ファイルを読み込む
            <input type="file" accept=".json" onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) void onImport(f)
            }} />
          </label>
        </div>
      </details>

      {result && (
        <>
          <p>対象地域の回答者 {result.counts.n_target.toLocaleString('ja-JP')}人／
            比較対象 {result.counts.n_comparison.toLocaleString('ja-JP')}人
            {result.counts.n_overlap > 0
              && `（うち両方に含まれる ${result.counts.n_overlap.toLocaleString('ja-JP')}人）`}</p>
          {(result.notes ?? []).map((n: string) => <p key={n} className="meta-note">{n}</p>)}

          {kpis.length > 0 && (
            <>
              <h3>まず押さえる4指標</h3>
              <div className="kpi-grid">
                {kpis.map((r) => {
                  const targetFlags = (r.target?.flags ?? []).filter((f) =>
                    !(r.target?.value == null && f === '表示抑制（標本不足）'))
                  return (
                    <div className="kpi-card" key={r.key}>
                      <div className="kpi-label">{r.label}</div>
                      <div className="kpi-value">{kpiDisplayValue(r.target)}</div>
                      <div className="meta-note">
                        {result.comparison_label}: {kpiDisplayValue(r.comparison)}
                        （差 {formatDiff(r.diff, r.share_diff_points, r.target?.unit ?? '')}）
                      </div>
                      {r.target && (
                        <div className="meta-note">
                          有効回答 {r.target.n_valid.toLocaleString('ja-JP')}人
                          {r.target.missing_rate != null && r.target.missing_rate > 0
                            ? `／無回答等 ${(r.target.missing_rate * 100).toFixed(1)}%` : ''}
                        </div>
                      )}
                      {r.target?.value == null && r.target?.note && (
                        <div className="meta-note">{r.target.note}</div>
                      )}
                      {targetFlags.length > 0 && (
                        <div className="flag-warn">{targetFlags.join(' / ')}</div>
                      )}
                    </div>
                  )
                })}
              </div>
            </>
          )}

          <div className="chart-head" style={{ marginTop: 18 }}>
            <h3 style={{ margin: 0 }}>特色ランキング（割合の差が大きい順）</h3>
            <button type="button" className="btn-ghost" onClick={onExportRankingCsv}>
              特色ランキング CSV ダウンロード
            </button>
          </div>
          <p className="meta-note">対象地域と比較対象で割合の差（pt＝ポイント）が大きい項目です。
            中央から右（緑）に伸びるほど対象地域で割合が高く、左（赤）に伸びるほど低いことを示します。
            回答者が少ない項目は順位から外しています。
            {allRanking.length > 0 && `（全${allRanking.length}件中 上位${ranking.length}件を表示）`}
          </p>
          {allRanking.length > 15 && (
            <div className="action-row" style={{ marginBottom: 8 }}>
              <button className="btn-ghost" onClick={() => setShowAllRanking(!showAllRanking)}>
                {showAllRanking ? '上位15件に戻す' : `全${allRanking.length}件を表示`}
              </button>
            </div>
          )}
          <div className="table-wrap">
            <table>
              <thead><tr><th>順位</th><th>項目</th><th>対象</th><th>比較</th>
                <th>差</th><th>該当n（対象/比較）</th><th>分母（対象/比較）</th>
                <th>無回答率の差</th><th>注意</th></tr></thead>
              <tbody>
                {ranking.map((e: any) => (
                  <tr key={e.key}>
                    <td>{e.rank ?? '対象外'}</td><td>{e.label}</td>
                    <td>{(e.target_value * 100).toFixed(1)}%</td>
                    <td>{(e.comparison_value * 100).toFixed(1)}%</td>
                    <td>
                      <span style={{ display: 'inline-block', minWidth: 58 }}>
                        {e.share_diff_points > 0 ? '+' : ''}{e.share_diff_points.toFixed(1)}pt
                      </span>
                      <span className="diverge-bar" aria-hidden>
                        <span className="diverge-half diverge-left">
                          {e.share_diff_points < 0 && (
                            <span className="diverge-fill-neg" style={{
                              width: `${Math.min(100, Math.abs(e.share_diff_points) / maxDiff * 100)}%`,
                            }} />
                          )}
                        </span>
                        <span className="diverge-half diverge-right">
                          {e.share_diff_points > 0 && (
                            <span className="diverge-fill-pos" style={{
                              width: `${Math.min(100, Math.abs(e.share_diff_points) / maxDiff * 100)}%`,
                            }} />
                          )}
                        </span>
                      </span>
                    </td>
                    <td>
                      {e.target_n_matched != null || e.comparison_n_matched != null
                        ? `${e.target_n_matched != null ? e.target_n_matched.toLocaleString('ja-JP') : '-'}/${e.comparison_n_matched != null ? e.comparison_n_matched.toLocaleString('ja-JP') : '-'}人`
                        : '-'}
                    </td>
                    <td>{e.target_denominator_n.toLocaleString('ja-JP')}/
                      {e.comparison_denominator_n.toLocaleString('ja-JP')}人</td>
                    <td>{e.missing_rate_diff === null ? '-'
                      : `${e.missing_rate_diff > 0 ? '+' : ''}${(e.missing_rate_diff * 100).toFixed(1)}pt`}</td>
                    <td className={(e.flags?.length ?? 0) > 0 ? 'flag-warn' : ''}>
                      {(e.flags ?? []).join(' / ')}
                    </td>
                  </tr>))}
              </tbody>
            </table>
          </div>

          <div className="chart-head" style={{ marginTop: 18 }}>
            <h3 style={{ margin: 0 }}>対比表（全指標）</h3>
            <button type="button" className="btn-ghost" onClick={onExportContrastCsv}>
              対比表 CSV ダウンロード（出典・精度情報付き）
            </button>
          </div>
          <p className="meta-note">「比」は対象÷比較で、1.00より大きければ対象地域の値が高いことを示します。
            各行の「詳細」で分母や無回答の内訳を確認できます。</p>
          {sections.map((section) => (
            <div key={section}>
              <h4>{section}</h4>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>指標</th><th>対象地域</th><th>{result.comparison_label}</th>
                    <th>差</th><th>比（対象÷比較）</th><th>無回答率の差</th><th>注意</th><th /></tr></thead>
                  <tbody>
                    {contrast.filter((r) => (r.section ?? '指標') === section).map((r) => (
                      <tr key={r.key}>
                        <td>{r.label}</td>
                        <td>{formatCell(r.target)}</td>
                        <td>{formatCell(r.comparison)}</td>
                        <td>{formatDiff(r.diff, r.share_diff_points, r.target?.unit ?? '')}</td>
                        <td>{r.ratio === null ? '-' : r.ratio.toFixed(2)}</td>
                        <td>{r.missing_rate_diff === null ? '-'
                          : `${r.missing_rate_diff > 0 ? '+' : ''}${(r.missing_rate_diff * 100).toFixed(1)}pt`}</td>
                        <td className={r.flags.length > 0 ? 'flag-warn' : ''}>
                          {r.flags.join(' / ')}
                        </td>
                        <td>
                          <details><summary>詳細</summary>
                            <div>対象: {cellDetail(r.target)}</div>
                            <div>比較: {cellDetail(r.comparison)}</div>
                          </details>
                        </td>
                      </tr>))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}

          <div className="chart-head" style={{ marginTop: 18 }}>
            <h3 style={{ margin: 0 }}>周遊（対象地域を訪れた人は、ほかにどこへ行ったか）</h3>
            <button type="button" className="btn-ghost" onClick={onExportItineraryCsv}>
              周遊 CSV ダウンロード
            </button>
          </div>
          {([
            ['あわせて訪れた訪問地', result.itinerary?.co_visited_places],
            ['あわせて訪れた都道府県', result.itinerary?.co_visited_prefectures],
            ['地域の中の訪問地', result.itinerary?.internal_places],
            ['対象地域の前に訪れた場所', result.itinerary?.previous_places],
            ['対象地域の後に訪れた場所', result.itinerary?.next_places],
            ['入国港', result.itinerary?.ports?.entry_port],
            ['出国港', result.itinerary?.ports?.exit_port],
          ] as Array<[string, any[] | undefined]>).map(([title, entries]) => (
            entries && entries.length > 0 && (
              <div key={title}>
                <h4>{title}</h4>
                <div className="table-wrap">
                  <table className="table-compact">
                    <thead><tr><th>場所・港</th><th>回答者数</th>
                      <th>対象地域訪問者に占める割合</th><th>注意</th></tr></thead>
                    <tbody>
                      {entries.slice(0, 10).map((e: any) => (
                        <tr key={e.key ?? e.label}>
                          <td>{e.label}</td>
                          <td>{e.n != null ? `${e.n.toLocaleString('ja-JP')}人` : '-'}</td>
                          <td>{e.suppressed
                            ? '表示抑制'
                            : (e.share_of_target != null
                              ? `${(e.share_of_target * 100).toFixed(1)}%` : '-')}</td>
                          <td className={e.suppressed || e.small_n ? 'flag-warn' : ''}>
                            {e.suppressed
                              ? '表示抑制（標本不足）'
                              : (e.small_n ? '回答者が少ない' : '')}
                          </td>
                        </tr>))}
                    </tbody>
                  </table>
                </div>
              </div>
            )
          ))}
          <p className="meta-note">{result.itinerary?.note}</p>
        </>
      )}
    </section>
  )
}
