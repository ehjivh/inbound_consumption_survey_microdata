import { useEffect, useMemo, useState } from 'react'
import {
  comparePeople, exportCellsCsv, fetchPeopleAxes, fetchPeopleProfile, fetchRegions,
} from '../api'
import {
  SOURCE_CREDIT, datasetLabel, formatCell, formatCellDetail, formatDiff,
  formatValue, triggerBlobDownload, type CellLike,
} from '../format'
import type { AggregateSettingsInput, SegmentAxis } from '../types'
import type { IngestDataset } from './DataManagement'
import SettingsBar from './SettingsBar'

type SegmentMap = Record<string, string[]>

const KPI_DEFS: Array<[string, string]> = [
  ['visitors', '訪問者数（推計母数）'],
  ['avg_nights', '平均泊数'],
  ['spending_total_per_person', '1人当たり旅行支出'],
  ['spending_per_night', '1泊当たり支出'],
  ['repeater_rate', 'リピーター率'],
]

function kpiDisplay(cell: CellLike | null | undefined): string {
  if (!cell) return '-'
  if (cell.value === null || cell.value === undefined) {
    if (cell.flags?.includes('表示抑制（標本不足）')) return '表示抑制（標本不足）'
    return '算出不能'
  }
  return formatValue(cell.value, cell.unit)
}

function visibleFlags(cell: CellLike | null | undefined): string[] {
  return (cell?.flags ?? []).filter(
    (f) => !(cell?.value == null && f === '表示抑制（標本不足）'),
  )
}

function SegmentBuilder({
  title,
  axes,
  segment,
  onChange,
}: {
  title: string
  axes: SegmentAxis[]
  segment: SegmentMap
  onChange: (next: SegmentMap) => void
}) {
  const availableAxes = axes.filter((a) => a.available)
  const unavailableAxes = axes.filter((a) => !a.available)
  const [selectedAxis, setSelectedAxis] = useState('nationality')

  useEffect(() => {
    if (!availableAxes.some((a) => a.key === selectedAxis) && availableAxes.length > 0) {
      setSelectedAxis(availableAxes[0].key)
    }
  }, [axes, selectedAxis, availableAxes])

  const currentAxis = availableAxes.find((a) => a.key === selectedAxis)
  const currentValues = segment[selectedAxis] ?? []

  const toggleValue = (code: string) => {
    const set = new Set(currentValues)
    if (set.has(code)) set.delete(code)
    else set.add(code)
    const next = { ...segment }
    if (set.size === 0) delete next[selectedAxis]
    else next[selectedAxis] = Array.from(set)
    onChange(next)
  }

  const removeAxis = (axisKey: string) => {
    const next = { ...segment }
    delete next[axisKey]
    onChange(next)
  }

  const clearAll = () => onChange({})

  const activeEntries = Object.entries(segment).filter(([, vals]) => vals.length > 0)

  return (
    <div className="step-box">
      <div className="detail-title">{title}</div>
      <div className="action-row" style={{ marginTop: 4 }}>
        <label style={{ minWidth: 220 }}>
          絞り込む軸を選ぶ
          <select value={selectedAxis} onChange={(e) => setSelectedAxis(e.target.value)}>
            {availableAxes.map((a) => (
              <option key={a.key} value={a.key}>
                {a.label}{a.primary ? '（主軸）' : ''}
              </option>
            ))}
          </select>
        </label>
        {activeEntries.length > 0 && (
          <button type="button" className="btn-ghost" onClick={clearAll}>
            条件をすべて解除（全体に戻す）
          </button>
        )}
      </div>

      {currentAxis && (
        <div style={{ marginTop: 8 }}>
          <div className="meta-note">
            「{currentAxis.label}」の値を選択（複数選択はOR、別軸の追加はAND条件になります。未選択なら絞り込みなし）:
          </div>
          {currentAxis.choices.length === 0 ? (
            <p className="meta-note">この軸の選択肢定義が変数リストにありません。</p>
          ) : (
            <div className="choice-grid">
              {currentAxis.choices.map((ch) => {
                const checked = currentValues.includes(ch.code)
                return (
                  <label key={ch.code} className={`choice-chip ${checked ? 'choice-chip-active' : ''}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleValue(ch.code)}
                    />
                    <span>{ch.label}</span>
                  </label>
                )
              })}
            </div>
          )}
        </div>
      )}

      <div className="action-row" style={{ marginTop: 8, alignItems: 'center' }}>
        <span className="meta-note">現在の条件:</span>
        {activeEntries.length === 0 ? (
          <span className="meta-note">全体（絞り込みなし）</span>
        ) : (
          activeEntries.map(([axisKey, vals]) => {
            const ax = axes.find((a) => a.key === axisKey)
            const choiceMap = new Map((ax?.choices ?? []).map((c) => [c.code, c.label]))
            const text = vals.map((v) => choiceMap.get(v) ?? v).join('・')
            return (
              <span key={axisKey} className="active-chip">
                {ax?.label ?? axisKey}: {text}
                <button
                  type="button"
                  aria-label={`${ax?.label ?? axisKey}の条件を解除`}
                  onClick={() => removeAxis(axisKey)}
                >
                  ×
                </button>
              </span>
            )
          })
        )}
      </div>

      {unavailableAxes.length > 0 && (
        <p className="meta-note" style={{ marginTop: 6 }}>
          この調査では利用できない軸:{' '}
          {unavailableAxes.map((a) => `${a.label}（${a.unavailable_reason}）`).join('／')}
        </p>
      )}
    </div>
  )
}

function ItemBreakdownTable({
  title,
  data,
  sortBy,
  onSortChange,
}: {
  title: string
  data: any
  sortBy: 'order' | 'purchase_rate' | 'mean_all' | 'unit_price'
  onSortChange: (v: 'order' | 'purchase_rate' | 'mean_all' | 'unit_price') => void
}) {
  const items: any[] = data?.items ?? []
  const sorted = useMemo(() => {
    const copy = [...items]
    if (sortBy === 'order') return copy
    const key = sortBy === 'unit_price' ? 'purchaser_unit_price' : sortBy
    copy.sort((a, b) => {
      const av = a?.[key]?.value
      const bv = b?.[key]?.value
      if (av == null && bv == null) return 0
      if (av == null) return 1
      if (bv == null) return -1
      return bv - av
    })
    return copy
  }, [items, sortBy])
  if (!data) return null

  return (
    <div style={{ marginTop: 18 }}>
      <div className="chart-head">
        <h3 style={{ margin: 0 }}>{title}</h3>
        {data.calculable && (
          <label style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
            並び順
            <select
              value={sortBy}
              onChange={(e) => onSortChange(e.target.value as any)}
              style={{ width: 'auto' }}
            >
              <option value="order">品目順</option>
              <option value="purchase_rate">購入率が高い順</option>
              <option value="mean_all">全員平均が大きい順</option>
              <option value="unit_price">購入者単価が大きい順</option>
            </select>
          </label>
        )}
      </div>
      {!data.calculable ? (
        <p className="meta-note">算出不能: {data.reason}</p>
      ) : (
        <>
          {data.primary_basis && (
            <p className="meta-note">集計基準: {data.primary_basis}</p>
          )}
          {data.denominator_note && (
            <p className="meta-note">{data.denominator_note}</p>
          )}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>品目</th>
                  <th>購入率（分母: 全回答者）</th>
                  <th>購入者単価（分母: 購入者のみ）</th>
                  <th>全員平均（分母: 全回答者）</th>
                  <th>注意</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {sorted.map((item) => {
                  if (!item.calculable) {
                    return (
                      <tr key={item.key}>
                        <td>{item.label}</td>
                        <td colSpan={4} className="meta-note">算出不能（{item.reason}）</td>
                        <td />
                      </tr>
                    )
                  }
                  const flags = Array.from(new Set([
                    ...visibleFlags(item.purchase_rate),
                    ...visibleFlags(item.purchaser_unit_price),
                    ...visibleFlags(item.mean_all),
                  ]))
                  return (
                    <tr key={item.key}>
                      <td>{item.label}</td>
                      <td>{formatCell(item.purchase_rate)}</td>
                      <td>{formatCell(item.purchaser_unit_price)}</td>
                      <td>{formatCell(item.mean_all)}</td>
                      <td className={flags.length > 0 ? 'flag-warn' : ''}>
                        {flags.join(' / ')}
                      </td>
                      <td>
                        <details>
                          <summary>詳細</summary>
                          <div>購入率: {formatCellDetail(item.purchase_rate)}</div>
                          <div>購入者単価: {formatCellDetail(item.purchaser_unit_price)}</div>
                          <div>全員平均: {formatCellDetail(item.mean_all)}</div>
                        </details>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}

function ContrastTable({
  rows,
  labelA,
  labelB,
}: {
  rows: any[]
  labelA: string
  labelB: string
}) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>指標・品目</th>
            <th>{labelA}</th>
            <th>{labelB}</th>
            <th>差（A−B）</th>
            <th>比（A÷B）</th>
            <th>無回答率の差</th>
            <th>注意</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              <td>{r.label}</td>
              <td>{formatCell(r.target)}</td>
              <td>{formatCell(r.comparison)}</td>
              <td>{formatDiff(r.diff, r.share_diff_points, r.target?.unit ?? '')}</td>
              <td>{r.ratio === null || r.ratio === undefined ? '-' : r.ratio.toFixed(2)}</td>
              <td>
                {r.missing_rate_diff === null || r.missing_rate_diff === undefined
                  ? '-'
                  : `${r.missing_rate_diff > 0 ? '+' : ''}${(r.missing_rate_diff * 100).toFixed(1)}pt`}
              </td>
              <td className={(r.flags?.length ?? 0) > 0 ? 'flag-warn' : ''}>
                {(r.flags ?? []).join(' / ')}
              </td>
              <td>
                <details>
                  <summary>詳細</summary>
                  <div>{labelA}: {formatCellDetail(r.target)}</div>
                  <div>{labelB}: {formatCellDetail(r.comparison)}</div>
                </details>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** 人ベース分析画面: 属性セグメントの消費・品目内訳・訪問先・満足度とセグメント間比較。 */
export default function PeopleAnalysis({
  datasets,
  settings,
  onOpenSettings,
}: {
  datasets: IngestDataset[]
  settings: AggregateSettingsInput
  onOpenSettings: () => void
}) {
  const [datasetId, setDatasetId] = useState('')
  const [axes, setAxes] = useState<SegmentAxis[]>([])
  const [survey, setSurvey] = useState('A1')
  const [prefectures, setPrefectures] = useState<Array<{ no: number; name: string }>>([])
  const [prefectureNo, setPrefectureNo] = useState<string>('')
  const [segmentA, setSegmentA] = useState<SegmentMap>({})
  const [compareMode, setCompareMode] = useState(false)
  const [segmentB, setSegmentB] = useState<SegmentMap>({})

  const [profileResult, setProfileResult] = useState<any>(null)
  const [compareResult, setCompareResult] = useState<any>(null)
  const [shopSort, setShopSort] = useState<'order' | 'purchase_rate' | 'mean_all' | 'unit_price'>('order')
  const [entSort, setEntSort] = useState<'order' | 'purchase_rate' | 'mean_all' | 'unit_price'>('order')
  const [showAllDest, setShowAllDest] = useState(false)
  const [compareMetricFilter, setCompareMetricFilter] = useState<'all' | 'purchase_rate' | 'purchaser_unit_price' | 'mean_all'>('purchase_rate')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    fetchRegions().then((d) => setPrefectures(d.prefectures ?? [])).catch(() => {})
  }, [])

  useEffect(() => {
    if (!datasetId && datasets.length > 0) {
      const a1 = datasets.find((d) => d.dataset_id.startsWith('A1_'))
      setDatasetId((a1 ?? datasets[0]).dataset_id)
    }
  }, [datasets, datasetId])

  useEffect(() => {
    if (!datasetId) return
    setError('')
    fetchPeopleAxes(datasetId)
      .then((res) => {
        setAxes(res.axes ?? [])
        setSurvey(res.survey ?? 'A1')
        setSegmentA({})
        setSegmentB({})
        setProfileResult(null)
        setCompareResult(null)
      })
      .catch((e: any) => {
        setError(e?.response?.data?.detail ?? 'セグメント軸の取得に失敗しました。')
      })
  }, [datasetId])

  const onRun = async () => {
    if (!datasetId) return
    setBusy(true)
    setError('')
    setMessage('')
    const pref = prefectureNo ? Number(prefectureNo) : null
    try {
      if (compareMode) {
        const data = await comparePeople({
          dataset_ids: [datasetId],
          segment_a: segmentA,
          segment_b: segmentB,
          prefecture_no: pref,
          settings,
        })
        setCompareResult(data)
        setProfileResult(null)
        setMessage(`${data.weighted_label}／${data.survey}`)
      } else {
        const data = await fetchPeopleProfile({
          dataset_ids: [datasetId],
          segment: segmentA,
          prefecture_no: pref,
          settings,
        })
        setProfileResult(data)
        setCompareResult(null)
        setMessage(`${data.weighted_label}／${data.survey}`)
      }
      setShowAllDest(false)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '人ベース集計に失敗しました。条件を確認してください。')
    } finally {
      setBusy(false)
    }
  }

  const destItems: any[] = profileResult?.destination_ranking?.items ?? []
  const shownDest = showAllDest ? destItems : destItems.slice(0, 15)

  const filterItemContrast = (rows: any[]) => {
    if (compareMetricFilter === 'all') return rows
    return rows.filter((r) => r.key.endsWith(`.${compareMetricFilter}`))
  }

  const onExportProfileCsv = async () => {
    if (!profileResult) return
    setError('')
    const segLabel = profileResult.segment?.label ?? '全体'
    const fileName = `people_profile_${datasetId}.csv`
    const rows: Array<Record<string, unknown>> = []

    // 基本指標
    for (const [key, label] of KPI_DEFS) {
      const cell = profileResult.indicators?.[key]
      if (cell) rows.push({ section: '基本指標', label, cell })
    }
    // 費目別支出
    const spendByCat = profileResult.indicators?.spending_by_category
    if (spendByCat && spendByCat.calculable !== false) {
      for (const [catKey, entry] of Object.entries<any>(spendByCat)) {
        if (!entry || typeof entry !== 'object') continue
        const block = entry.package_allocated ?? entry
        const catLabel = entry.label ?? catKey
        if (entry.calculable === false) {
          rows.push({
            section: '費目別支出',
            label: catLabel,
            cell: { value: null, unit: '', flags: ['算出不能'], note: entry.reason ?? '' },
          })
          continue
        }
        for (const [mk, ml] of [
          ['purchase_rate', '購入率'],
          ['purchaser_unit_price', '購入者単価'],
          ['mean_all', '全員平均'],
        ] as const) {
          if (block[mk]) rows.push({ section: '費目別支出', label: `${catLabel}・${ml}`, cell: block[mk] })
        }
      }
    }
    // 買物代16品目・娯楽12品目
    for (const [secTitle, block] of [
      ['買物代16品目', profileResult.shopping_items],
      ['娯楽等サービス費12品目', profileResult.entertainment_items],
    ] as Array<[string, any]>) {
      if (block?.calculable) {
        for (const item of block.items ?? []) {
          if (!item.calculable) continue
          for (const [mk, ml] of [
            ['purchase_rate', '購入率'],
            ['purchaser_unit_price', '購入者単価'],
            ['mean_all', '全員平均'],
          ] as const) {
            if (item[mk]) rows.push({ section: secTitle, label: `${item.label}・${ml}`, cell: item[mk] })
          }
        }
      }
    }
    // 訪問先ランキング
    if (profileResult.destination_ranking?.calculable) {
      for (const d of profileResult.destination_ranking.items ?? []) {
        if (d.visit_rate) {
          rows.push({
            section: '訪問先ランキング（訪問率）',
            label: `${d.prefecture}（順位:${d.rank ?? '-'}）`,
            cell: d.visit_rate,
          })
        }
        if (d.visitors) {
          rows.push({
            section: '訪問先ランキング（訪問者数）',
            label: `${d.prefecture}（順位:${d.rank ?? '-'}）`,
            cell: d.visitors,
          })
        }
      }
    }
    // 満足度・再訪意向
    for (const [secTitle, block] of [
      ['訪日満足度（H1）', profileResult.satisfaction],
      ['再訪意向（H2）', profileResult.revisit_intention],
    ] as Array<[string, any]>) {
      if (block?.calculable) {
        if (block.top2_rate) rows.push({ section: secTitle, label: '上位2区分計', cell: block.top2_rate })
        if (block.mean_score) rows.push({ section: secTitle, label: '平均スコア', cell: block.mean_score })
        for (const it of block.distribution ?? []) {
          rows.push({ section: secTitle, label: it.label, cell: it.cell })
        }
      }
    }
    // 属性構成
    for (const [secTitle, comp] of [
      ['来訪目的構成', profileResult.indicators?.composition_purpose],
      ['同行者構成', profileResult.indicators?.composition_companion],
      ['手配方法構成', profileResult.indicators?.composition_arrangement],
      ['訪日回数構成', profileResult.indicators?.composition_visit_count],
    ] as Array<[string, any]>) {
      if (comp?.calculable) {
        for (const it of comp.items ?? []) {
          rows.push({ section: secTitle, label: it.label, cell: it.cell })
        }
      }
    }

    try {
      const blob = await exportCellsCsv({
        title: `人ベース分析プロフィール（${segLabel}／${datasetLabel(datasetId)}）`,
        filename: fileName,
        mode: 'single',
        metadata: {
          '対象データセット': datasetLabel(datasetId),
          '対象セグメント': segLabel,
          '該当回答者数': profileResult.counts?.n_segment,
          '全体回答者数': profileResult.counts?.n_total,
        },
        rows,
        settings: profileResult.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'CSVのダウンロードに失敗しました。')
    }
  }

  const onExportCompareCsv = async (
    kind: 'all' | 'contrast' | 'shopping' | 'entertainment' | 'destination',
  ) => {
    if (!compareResult) return
    setError('')
    const labelA = compareResult.segment_a?.label ?? 'セグメントA'
    const labelB = compareResult.segment_b?.label ?? 'セグメントB'
    const rawRows: any[] = []
    if (kind === 'all' || kind === 'contrast') {
      rawRows.push(...(compareResult.contrast ?? []))
    }
    if (kind === 'all' || kind === 'shopping') {
      rawRows.push(...(compareResult.shopping_contrast?.rows ?? []))
    }
    if (kind === 'all' || kind === 'entertainment') {
      rawRows.push(...(compareResult.entertainment_contrast?.rows ?? []))
    }
    if (kind === 'all' || kind === 'destination') {
      rawRows.push(...(compareResult.destination_contrast?.rows ?? []))
    }
    const fileName = `people_compare_${kind}_${datasetId}.csv`
    try {
      const rows = rawRows.map((r) => ({
        section: r.section ?? '対比',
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
        title: `人ベース比較（${labelA} vs ${labelB}／${datasetLabel(datasetId)}）`,
        filename: fileName,
        mode: 'compare',
        target_label: labelA,
        comparison_label: labelB,
        metadata: {
          '対象データセット': datasetLabel(datasetId),
          'セグメントA': labelA,
          'セグメントB': labelB,
          'セグメントA回答者数': compareResult.counts?.n_target,
          'セグメントB回答者数': compareResult.counts?.n_comparison,
        },
        rows,
        settings: compareResult.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '比較CSVのダウンロードに失敗しました。')
    }
  }

  return (
    <section className="panel">
      <h2 className="panel-title">人ベース分析（属性ごとの消費・買物・訪問先を見る）</h2>
      <p>
        {SOURCE_CREDIT}。国籍・地域（主軸）や性年代・訪日回数などの属性を組み合わせて、
        支出・買物代16品目・娯楽等サービス費12品目・訪問先・満足度を集計します。
        主経路は全国調査（A1）です。強み・弱みの自動文章化は行わず、有効回答数と無回答率を併記した表で示します。
      </p>
      <SettingsBar settings={settings} onOpenSettings={onOpenSettings} />

      {datasets.length === 0 && (
        <p className="message error">先に「1. データ管理」タブで調査データを取り込んでください。</p>
      )}

      <div className="action-row">
        <label>
          ① データを選ぶ（全国調査A1を推奨）
          <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
            {datasets.map((d) => (
              <option key={d.dataset_id} value={d.dataset_id}>{datasetLabel(d.dataset_id)}</option>
            ))}
          </select>
        </label>
        {survey === 'B1' && (
          <label>
            都道府県（B1の支出算出に必要・任意）
            <select value={prefectureNo} onChange={(e) => setPrefectureNo(e.target.value)}>
              <option value="">指定なし（第1相の属性・訪問先のみ）</option>
              {prefectures.map((p) => (
                <option key={p.no} value={p.no}>{p.name}</option>
              ))}
            </select>
          </label>
        )}
      </div>

      {survey === 'B1' && (
        <p className="meta-note">
          地域調査（B1）では属性構成・訪問先ランキング・平均泊数等を第1相ウェイトで算出します。
          都道府県別支出は都道府県を指定したときのみ算出可能で、買物16品目・娯楽12品目・満足度・再訪意向はA1専用のため算出不能となります。
        </p>
      )}

      {axes.length > 0 && (
        <SegmentBuilder
          title="② 調べたい人（セグメントA）の条件を選ぶ（複数軸の組み合わせ可）"
          axes={axes}
          segment={segmentA}
          onChange={setSegmentA}
        />
      )}

      <div className="action-row" style={{ alignItems: 'center' }}>
        <label style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
          <input
            type="checkbox"
            checked={compareMode}
            onChange={(e) => setCompareMode(e.target.checked)}
          />
          <span>③ 別のセグメント（セグメントB）と比較して対比表を表示する</span>
        </label>
      </div>

      {compareMode && axes.length > 0 && (
        <SegmentBuilder
          title="③ 比較対象（セグメントB）の条件を選ぶ（未指定なら全体と比較）"
          axes={axes}
          segment={segmentB}
          onChange={setSegmentB}
        />
      )}

      <div className="action-row" style={{ alignItems: 'center' }}>
        <button className="btn-primary" onClick={onRun} disabled={!datasetId || busy}>
          {busy ? '集計中…' : compareMode ? 'セグメント間を比較する' : '集計する'}
        </button>
        {profileResult && (
          <button type="button" className="btn-ghost" onClick={onExportProfileCsv}>
            プロフィール結果 CSV ダウンロード（出典・精度情報付き）
          </button>
        )}
        {compareResult && (
          <button type="button" className="btn-ghost" onClick={() => void onExportCompareCsv('all')}>
            比較結果一式 CSV ダウンロード（出典・精度情報付き）
          </button>
        )}
        {message && <span className="meta-note">{message}</span>}
      </div>
      {error && <div className="message error">{error}</div>}

      {/* --- 単一セグメント結果 --- */}
      {profileResult && (
        <div style={{ marginTop: 16 }}>
          <div className="notice-box">
            <strong>対象セグメント: {profileResult.segment.label}</strong>
            <div>
              該当回答者 {profileResult.counts.n_segment.toLocaleString('ja-JP')}人／
              全体 {profileResult.counts.n_total.toLocaleString('ja-JP')}人
              （全体に占める推計割合: {formatCell(profileResult.counts.share_of_total)}）
            </div>
            {(profileResult.notes ?? []).map((n: string) => (
              <div key={n} className="meta-note">{n}</div>
            ))}
          </div>

          <h3>基本指標（まず押さえる概要）</h3>
          <div className="kpi-grid">
            {KPI_DEFS.map(([key, label]) => {
              const cell: CellLike | undefined = profileResult.indicators?.[key]
              const flags = visibleFlags(cell)
              return (
                <div className="kpi-card" key={key}>
                  <div className="kpi-label">{label}</div>
                  <div className="kpi-value">{kpiDisplay(cell)}</div>
                  {cell && (
                    <div className="meta-note">
                      有効回答 {cell.n_valid.toLocaleString('ja-JP')}人
                      {cell.missing_rate != null && cell.missing_rate > 0
                        ? `／無回答等 ${(cell.missing_rate * 100).toFixed(1)}%`
                        : ''}
                    </div>
                  )}
                  {cell?.value == null && cell?.note && (
                    <div className="meta-note">{cell.note}</div>
                  )}
                  {flags.length > 0 && (
                    <div className="flag-warn">{flags.join(' / ')}</div>
                  )}
                  {cell && (
                    <details style={{ marginTop: 4 }}>
                      <summary className="meta-note">分母・内訳</summary>
                      <div className="meta-note">{formatCellDetail(cell)}</div>
                    </details>
                  )}
                </div>
              )
            })}
          </div>

          {/* 費目別内訳 */}
          <h3 style={{ marginTop: 18 }}>費目別支出内訳</h3>
          {profileResult.indicators?.spending_by_category?.calculable === false ? (
            <p className="meta-note">
              算出不能: {profileResult.indicators.spending_by_category.reason}
            </p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>費目</th>
                    <th>購入率（分母: 全回答者）</th>
                    <th>購入者単価（分母: 購入者のみ）</th>
                    <th>全員平均（分母: 全回答者）</th>
                    <th>注意</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(profileResult.indicators?.spending_by_category ?? {}).map(
                    ([catKey, entry]: [string, any]) => {
                      if (!entry || typeof entry !== 'object') return null
                      const block = entry.package_allocated ?? entry
                      if (entry.calculable === false) {
                        return (
                          <tr key={catKey}>
                            <td>{entry.label ?? catKey}</td>
                            <td colSpan={4} className="meta-note">算出不能（{entry.reason}）</td>
                            <td />
                          </tr>
                        )
                      }
                      const flags = Array.from(new Set([
                        ...visibleFlags(block.purchase_rate),
                        ...visibleFlags(block.purchaser_unit_price),
                        ...visibleFlags(block.mean_all),
                      ]))
                      return (
                        <tr key={catKey}>
                          <td>{entry.label ?? catKey}</td>
                          <td>{formatCell(block.purchase_rate)}</td>
                          <td>{formatCell(block.purchaser_unit_price)}</td>
                          <td>{formatCell(block.mean_all)}</td>
                          <td className={flags.length > 0 ? 'flag-warn' : ''}>
                            {flags.join(' / ')}
                          </td>
                          <td>
                            <details>
                              <summary>詳細</summary>
                              <div>購入率: {formatCellDetail(block.purchase_rate)}</div>
                              <div>購入者単価: {formatCellDetail(block.purchaser_unit_price)}</div>
                              <div>全員平均: {formatCellDetail(block.mean_all)}</div>
                              {entry.travel_spending && (
                                <div>
                                  参考（配分前・全員平均）: {formatCell(entry.travel_spending.mean_all)}
                                </div>
                              )}
                            </details>
                          </td>
                        </tr>
                      )
                    },
                  )}
                </tbody>
              </table>
            </div>
          )}

          {/* 買物代16区分 */}
          <ItemBreakdownTable
            title="買物代の品目別内訳（16区分：F_e1〜F_e16）"
            data={profileResult.shopping_items}
            sortBy={shopSort}
            onSortChange={setShopSort}
          />

          {/* 娯楽等サービス費12区分 */}
          <ItemBreakdownTable
            title="娯楽等サービス費の品目別内訳（12区分：F_d1〜F_d12）"
            data={profileResult.entertainment_items}
            sortBy={entSort}
            onSortChange={setEntSort}
          />

          {/* 訪問先ランキング */}
          <div style={{ marginTop: 18 }}>
            <div className="chart-head">
              <h3 style={{ margin: 0 }}>訪問先ランキング（都道府県別）</h3>
              {destItems.length > 15 && (
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => setShowAllDest(!showAllDest)}
                >
                  {showAllDest ? '上位15都道府県に戻す' : `全${destItems.length}都道府県を表示`}
                </button>
              )}
            </div>
            {!profileResult.destination_ranking?.calculable ? (
              <p className="meta-note">算出不能: {profileResult.destination_ranking?.reason}</p>
            ) : (
              <>
                <p className="meta-note">{profileResult.destination_ranking.note}</p>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>順位</th>
                        <th>都道府県</th>
                        <th>訪問率（セグメント内）</th>
                        <th>訪問者数（推計）</th>
                        <th>注意</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {shownDest.map((d: any) => {
                        const flags = Array.from(new Set([
                          ...visibleFlags(d.visit_rate),
                          ...visibleFlags(d.visitors),
                        ]))
                        return (
                          <tr key={d.prefecture_no}>
                            <td>{d.rank ?? '-'}</td>
                            <td>{d.prefecture}</td>
                            <td>{formatCell(d.visit_rate)}</td>
                            <td>{formatCell(d.visitors)}</td>
                            <td className={flags.length > 0 ? 'flag-warn' : ''}>
                              {flags.join(' / ')}
                            </td>
                            <td>
                              <details>
                                <summary>詳細</summary>
                                <div>訪問率: {formatCellDetail(d.visit_rate)}</div>
                                <div>訪問者数: {formatCellDetail(d.visitors)}</div>
                              </details>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>

          {/* 満足度・再訪意向 */}
          <h3 style={{ marginTop: 18 }}>満足度・再訪意向</h3>
          <div className="chart-grid">
            {([
              ['訪日満足度（H1）', profileResult.satisfaction],
              ['再訪意向（H2）', profileResult.revisit_intention],
            ] as Array<[string, any]>).map(([title, block]) => (
              <div className="chart-card" key={title}>
                <h4 style={{ margin: '0 0 8px' }}>{title}</h4>
                {!block?.calculable ? (
                  <p className="meta-note">算出不能: {block?.reason ?? '設問がない'}</p>
                ) : (
                  <>
                    <div className="meta-note">
                      上位2区分計: <strong>{formatCell(block.top2_rate)}</strong>／
                      平均スコア: <strong>{formatCell(block.mean_score)}</strong>
                    </div>
                    <div className="table-wrap" style={{ marginTop: 8 }}>
                      <table className="table-compact">
                        <thead>
                          <tr><th>区分</th><th>構成比</th><th>注意</th><th /></tr>
                        </thead>
                        <tbody>
                          {(block.distribution ?? []).map((item: any) => {
                            const flags = visibleFlags(item.cell)
                            return (
                              <tr key={item.code}>
                                <td>{item.label}</td>
                                <td>{formatCell(item.cell)}</td>
                                <td className={flags.length > 0 ? 'flag-warn' : ''}>
                                  {flags.join(' / ')}
                                </td>
                                <td>
                                  <details>
                                    <summary>詳細</summary>
                                    <div>{formatCellDetail(item.cell)}</div>
                                  </details>
                                </td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>

          {/* 属性構成 */}
          <details style={{ marginTop: 16 }}>
            <summary>セグメント内の属性構成（来訪目的・同行者・手配方法・訪日回数）</summary>
            {([
              ['来訪目的', profileResult.indicators?.composition_purpose],
              ['同行者', profileResult.indicators?.composition_companion],
              ['手配方法', profileResult.indicators?.composition_arrangement],
              ['訪日回数', profileResult.indicators?.composition_visit_count],
            ] as Array<[string, any]>).map(([title, comp]) => (
              <div key={title} style={{ marginTop: 10 }}>
                <h4 style={{ margin: '6px 0' }}>{title}</h4>
                {!comp?.calculable ? (
                  <p className="meta-note">算出不能: {comp?.reason}</p>
                ) : (
                  <div className="table-wrap">
                    <table className="table-compact">
                      <thead><tr><th>区分</th><th>構成比</th><th>注意</th><th /></tr></thead>
                      <tbody>
                        {(comp.items ?? []).map((it: any) => {
                          const flags = visibleFlags(it.cell)
                          return (
                            <tr key={it.code}>
                              <td>{it.label}</td>
                              <td>{formatCell(it.cell)}</td>
                              <td className={flags.length > 0 ? 'flag-warn' : ''}>
                                {flags.join(' / ')}
                              </td>
                              <td>
                                <details>
                                  <summary>詳細</summary>
                                  <div>{formatCellDetail(it.cell)}</div>
                                </details>
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            ))}
          </details>
        </div>
      )}

      {/* --- セグメント間比較結果 --- */}
      {compareResult && (
        <div style={{ marginTop: 16 }}>
          <div className="notice-box">
            <strong>
              比較: {compareResult.segment_a.label}（A） vs {compareResult.segment_b.label}（B）
            </strong>
            <div>
              セグメントA {compareResult.counts.n_target.toLocaleString('ja-JP')}人／
              セグメントB {compareResult.counts.n_comparison.toLocaleString('ja-JP')}人
              {compareResult.counts.n_overlap > 0 &&
                `（うち両方に該当する回答者 ${compareResult.counts.n_overlap.toLocaleString('ja-JP')}人）`}
            </div>
            {(compareResult.notes ?? []).map((n: string) => (
              <div key={n} className="meta-note">{n}</div>
            ))}
          </div>

          <div className="chart-head" style={{ marginTop: 14 }}>
            <h3 style={{ margin: 0 }}>主要指標の対比表</h3>
            <button type="button" className="btn-ghost" onClick={() => void onExportCompareCsv('contrast')}>
              主要指標対比 CSV
            </button>
          </div>
          <p className="meta-note">
            「差」は割合ではポイント（pt）、それ以外は単位付きで表示します。「比」はA÷Bです。
            各行の「詳細」で分母・無回答・未支出の内訳を確認できます。
          </p>
          {Array.from(new Set((compareResult.contrast ?? []).map((r: any) => r.section ?? '指標'))).map(
            (section: any) => (
              <div key={section}>
                <h4>{section}</h4>
                <ContrastTable
                  rows={(compareResult.contrast ?? []).filter((r: any) => (r.section ?? '指標') === section)}
                  labelA={compareResult.segment_a.label}
                  labelB={compareResult.segment_b.label}
                />
              </div>
            ),
          )}

          {/* 品目内訳対比 */}
          <div className="chart-head" style={{ marginTop: 18 }}>
            <h3 style={{ margin: 0 }}>買物代16品目・娯楽12品目の対比表</h3>
            <label style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
              表示指標
              <select
                value={compareMetricFilter}
                onChange={(e) => setCompareMetricFilter(e.target.value as any)}
                style={{ width: 'auto' }}
              >
                <option value="purchase_rate">購入率のみ</option>
                <option value="mean_all">全員平均のみ</option>
                <option value="purchaser_unit_price">購入者単価のみ</option>
                <option value="all">3指標すべて</option>
              </select>
            </label>
          </div>

          <h4>買物代 16区分（F_e1〜F_e16）</h4>
          {!compareResult.shopping_contrast?.calculable ? (
            <p className="meta-note">算出不能: {compareResult.shopping_contrast?.reason}</p>
          ) : (
            <ContrastTable
              rows={filterItemContrast(compareResult.shopping_contrast.rows ?? [])}
              labelA={compareResult.segment_a.label}
              labelB={compareResult.segment_b.label}
            />
          )}

          <h4>娯楽等サービス費 12区分（F_d1〜F_d12）</h4>
          {!compareResult.entertainment_contrast?.calculable ? (
            <p className="meta-note">算出不能: {compareResult.entertainment_contrast?.reason}</p>
          ) : (
            <ContrastTable
              rows={filterItemContrast(compareResult.entertainment_contrast.rows ?? [])}
              labelA={compareResult.segment_a.label}
              labelB={compareResult.segment_b.label}
            />
          )}

          <h4 style={{ marginTop: 18 }}>訪問先（都道府県別訪問率の差が大きい順）</h4>
          {!compareResult.destination_contrast?.calculable ? (
            <p className="meta-note">算出不能: {compareResult.destination_contrast?.reason}</p>
          ) : (
            <>
              {(compareResult.destination_contrast.rows ?? []).length > 15 && (
                <div className="action-row" style={{ marginBottom: 8 }}>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={() => setShowAllDest(!showAllDest)}
                  >
                    {showAllDest
                      ? '上位15都道府県に戻す'
                      : `全${compareResult.destination_contrast.rows.length}都道府県を表示`}
                  </button>
                </div>
              )}
              <ContrastTable
                rows={showAllDest
                  ? compareResult.destination_contrast.rows
                  : (compareResult.destination_contrast.rows ?? []).slice(0, 15)}
                labelA={compareResult.segment_a.label}
                labelB={compareResult.segment_b.label}
              />
            </>
          )}
        </div>
      )}
    </section>
  )
}
