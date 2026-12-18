import { useEffect, useMemo, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import {
  analyzeTimeSeries, exportCellsCsv, fetchPeopleAxes, fetchRegions, fetchTimeSeriesCatalog,
} from '../api'
import {
  SOURCE_CREDIT, datasetLabel, formatCell, formatCellDetail, formatDiff,
  formatPctChange, formatValue, triggerBlobDownload, type CellLike,
} from '../format'
import type {
  AggregateSettingsInput, SegmentAxis, TimeSeriesChange,
  TimeSeriesMetricCatalogItem,
} from '../types'
import type { IngestDataset } from './DataManagement'
import SettingsBar from './SettingsBar'

function surveyOf(datasetId: string): string {
  const m = datasetId.match(/^(A1|B1|B2)_/)
  return m ? m[1] : 'OTHER'
}

function formatChangeCell(change: TimeSeriesChange | null | undefined, unit: string): string {
  if (!change) return '-'
  if (!change.calculable) {
    return change.reason ? `算出不能（${change.reason}）` : '算出不能'
  }
  const diffStr = formatDiff(change.diff, change.share_diff_points, unit)
  if (unit === '割合') {
    return diffStr
  }
  const ratioStr = change.ratio != null ? `${change.ratio.toFixed(2)}倍` : '-'
  const pctStr = formatPctChange(change.pct_change)
  return `${diffStr}（${pctStr}／${ratioStr}）`
}

function formatMissingRates(cell: CellLike | null | undefined): string {
  if (!cell) return '-'
  const u = cell.missing_rate != null ? `${(cell.missing_rate * 100).toFixed(1)}%` : '-'
  const w = cell.missing_rate_weighted != null ? `${(cell.missing_rate_weighted * 100).toFixed(1)}%` : '-'
  return `非加重 ${u}／加重 ${w}`
}

/** 時系列分析画面: 四半期推移・前年同期比・直前期比（季節性注意）・欠損率推移・暦年集計。 */
export default function TimeSeriesView({
  datasets,
  settings,
  onOpenSettings,
}: {
  datasets: IngestDataset[]
  settings: AggregateSettingsInput
  onOpenSettings: () => void
}) {
  const surveysPresent = useMemo(() => {
    const s = Array.from(new Set(datasets.map((d) => surveyOf(d.dataset_id))))
      .filter((x) => x === 'A1' || x === 'B1')
    return s.length > 0 ? s : ['A1']
  }, [datasets])

  const [survey, setSurvey] = useState<string>('A1')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [catalog, setCatalog] = useState<TimeSeriesMetricCatalogItem[]>([])
  const [compAxes, setCompAxes] = useState<Array<{ key: string; label: string }>>([])
  const [selectedMetrics, setSelectedMetrics] = useState<string[]>([])
  const [compAxis, setCompAxis] = useState<string>('')
  const [axes, setAxes] = useState<SegmentAxis[]>([])
  const [filterAxis, setFilterAxis] = useState<string>('')
  const [filterValues, setFilterValues] = useState<string[]>([])
  const [prefectures, setPrefectures] = useState<Array<{ no: number; name: string }>>([])
  const [prefectureNo, setPrefectureNo] = useState<string>('')

  const [result, setResult] = useState<any>(null)
  const [chartMetricKey, setChartMetricKey] = useState<string>('')
  const [showChart, setShowChart] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    fetchRegions().then((d) => setPrefectures(d.prefectures ?? [])).catch(() => {})
  }, [])

  // 初期調査種別の自動選択（A1優先）
  useEffect(() => {
    if (datasets.length > 0 && !surveysPresent.includes(survey)) {
      setSurvey(surveysPresent[0])
    }
  }, [datasets, surveysPresent, survey])

  const surveyDatasets = useMemo(
    () => datasets
      .filter((d) => surveyOf(d.dataset_id) === survey)
      .sort((a, b) => a.dataset_id.localeCompare(b.dataset_id)),
    [datasets, survey],
  )

  const surveyDatasetKey = useMemo(
    () => surveyDatasets.map((d) => d.dataset_id).join(','),
    [surveyDatasets],
  )

  // 調査種別切替時に対象期間とカタログを更新
  useEffect(() => {
    setSelectedIds(surveyDatasets.map((d) => d.dataset_id))
    setResult(null)
    setFilterAxis('')
    setFilterValues([])
    fetchTimeSeriesCatalog(survey)
      .then((res) => {
        const list: TimeSeriesMetricCatalogItem[] = res.metrics ?? []
        setCatalog(list)
        setCompAxes(res.composition_axes ?? [])
        setSelectedMetrics(list.filter((m) => m.default_selected).map((m) => m.key))
      })
      .catch(() => setError('時系列指標カタログの取得に失敗しました。'))

    const firstId = surveyDatasets[0]?.dataset_id
    fetchPeopleAxes(firstId, survey)
      .then((res) => setAxes(res.axes ?? []))
      .catch(() => setAxes([]))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [survey, surveyDatasetKey])

  const toggleDataset = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    )
  }

  const toggleMetric = (key: string) => {
    setSelectedMetrics((prev) =>
      prev.includes(key) ? prev.filter((x) => x !== key) : [...prev, key],
    )
  }

  const activeFilterAxisObj = axes.find((a) => a.key === filterAxis && a.available)

  const toggleFilterVal = (code: string) => {
    setFilterValues((prev) =>
      prev.includes(code) ? prev.filter((x) => x !== code) : [...prev, code],
    )
  }

  const onRun = async () => {
    if (selectedIds.length === 0) {
      setError('対象期間を1期以上選択してください。')
      return
    }
    if (selectedMetrics.length === 0) {
      setError('指標を1つ以上選択してください。')
      return
    }
    setBusy(true)
    setError('')
    setMessage('')
    const segment = filterAxis && filterValues.length > 0 ? { [filterAxis]: filterValues } : {}
    try {
      const data = await analyzeTimeSeries({
        dataset_ids: selectedIds,
        metrics: selectedMetrics,
        segment,
        prefecture_no: prefectureNo ? Number(prefectureNo) : null,
        composition_axis: compAxis || null,
        settings,
      })
      setResult(data)
      if ((data.series ?? []).length > 0) {
        setChartMetricKey(data.series[0].key)
      }
      setMessage(`${data.weighted_label}／${data.survey}／${(data.periods ?? []).length}期`)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '時系列集計に失敗しました。選択条件を確認してください。')
    } finally {
      setBusy(false)
    }
  }

  const chartSeries = useMemo(() => {
    if (!result?.series) return null
    return result.series.find((s: any) => s.key === chartMetricKey) ?? result.series[0] ?? null
  }, [result, chartMetricKey])

  const chartOption = useMemo(() => {
    if (!chartSeries) return null
    const pts: any[] = chartSeries.points ?? []
    const isRate = chartSeries.unit === '割合'
    return {
      title: {
        text: chartSeries.label,
        subtext: SOURCE_CREDIT,
        left: 'left',
        textStyle: { fontSize: 13, fontWeight: 600 },
        subtextStyle: { fontSize: 11, color: '#4a5b54' },
      },
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 16, right: 20, top: 60, bottom: 48, containLabel: true },
      xAxis: { type: 'category', data: pts.map((p) => p.period_label) },
      yAxis: [
        { type: 'value', name: isRate ? '%' : chartSeries.unit },
        { type: 'value', name: '無回答率(%)', min: 0, max: 100 },
      ],
      series: [
        {
          name: chartSeries.label,
          type: 'line',
          data: pts.map((p) => {
            const v = p.cell?.value
            if (v == null) return null
            return isRate ? Number((v * 100).toFixed(2)) : Number(v.toFixed(2))
          }),
        },
        {
          name: '無回答率（非加重・%）',
          type: 'line',
          yAxisIndex: 1,
          lineStyle: { type: 'dashed' },
          data: pts.map((p) =>
            p.cell?.missing_rate != null ? Number((p.cell.missing_rate * 100).toFixed(2)) : null,
          ),
        },
      ],
    }
  }, [chartSeries])

  const onExportSeriesCsv = async () => {
    if (!result) return
    setError('')
    const fileName = `timeseries_quarterly_${result.survey}.csv`
    const rows: Array<Record<string, unknown>> = []
    for (const s of result.series ?? []) {
      for (const pt of s.points ?? []) {
        const flags = Array.from(new Set([
          ...(pt.cell?.flags ?? []),
          ...(pt.yoy?.flags ?? []),
          ...(pt.qoq?.flags ?? []),
        ]))
        rows.push({
          section: '四半期推移',
          label: s.label,
          extra: {
            '期': pt.period_label,
            '速報区分': pt.release ?? '',
            '前年同期比': formatChangeCell(pt.yoy, s.unit),
            '直前期比（季節性注意）': formatChangeCell(pt.qoq, s.unit),
          },
          cell: pt.cell,
          flags,
          note: [pt.cell?.note, pt.qoq?.note].filter(Boolean).join('；'),
        })
      }
    }
    try {
      const blob = await exportCellsCsv({
        title: `時系列 四半期推移（${result.survey}／${result.segment?.label ?? '全体'}）`,
        filename: fileName,
        mode: 'single',
        extra_columns: ['期', '速報区分', '前年同期比', '直前期比（季節性注意）'],
        metadata: {
          '調査種別': result.survey,
          '対象条件': result.segment?.label ?? '全体',
          '対象期間': (result.periods ?? []).map((p: any) => p.period_label).join('・'),
          '季節性注意': result.seasonality_note,
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '四半期推移CSVのダウンロードに失敗しました。')
    }
  }

  const onExportMissingTrendCsv = async () => {
    if (!result) return
    setError('')
    const fileName = `timeseries_missing_trends_${result.survey}.csv`
    const rows: Array<Record<string, unknown>> = []
    for (const row of result.missing_rate_trends ?? []) {
      for (const pt of row.points ?? []) {
        rows.push({
          section: '欠損率推移',
          label: row.label,
          extra: {
            '期': pt.period_label,
            '前期差（pt）': pt.delta_points != null ? pt.delta_points.toFixed(1) : '',
          },
          cell: {
            value: pt.missing_rate,
            unit: '割合',
            denominator: '全体（非該当除く）',
            n_total: pt.n_total,
            n_valid: pt.n_valid,
            n_unknown: pt.n_unknown,
            n_not_applicable: pt.n_not_applicable,
            n_blank: pt.n_blank,
            missing_rate: pt.missing_rate,
            missing_rate_weighted: pt.missing_rate_weighted,
            flags: pt.warning ? ['欠損率警告'] : [],
          },
        })
      }
    }
    try {
      const blob = await exportCellsCsv({
        title: `時系列 欠損率推移（${result.survey}／${result.segment?.label ?? '全体'}）`,
        filename: fileName,
        mode: 'single',
        extra_columns: ['期', '前期差（pt）'],
        metadata: {
          '調査種別': result.survey,
          '対象条件': result.segment?.label ?? '全体',
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '欠損率推移CSVのダウンロードに失敗しました。')
    }
  }

  const onExportCalendarCsv = async () => {
    if (!result) return
    setError('')
    const fileName = `timeseries_calendar_years_${result.survey}.csv`
    const rows: Array<Record<string, unknown>> = []
    for (const cy of result.calendar_years ?? []) {
      for (const s of result.series ?? []) {
        const cell = cy.is_complete_year && cy.metrics ? cy.metrics[s.key] : {
          value: null,
          unit: s.unit,
          denominator: '4四半期結合',
          n_total: cy.rows_total ?? 0,
          n_valid: null,
          n_unknown: null,
          n_blank: null,
          missing_rate: null,
          flags: ['部分年（算出せず）'],
          note: cy.note,
        }
        const yoy = cy.is_complete_year ? cy.yoy?.[s.key] : null
        rows.push({
          section: '暦年集計',
          label: s.label,
          extra: {
            '年': `${cy.year}年`,
            '区分': cy.status_label,
            '収録四半期': (cy.quarters_present ?? []).map((q: number) => `Q${q}`).join(', '),
            '前年比': yoy ? formatChangeCell(yoy, s.unit) : '',
          },
          cell,
          note: cy.note,
        })
      }
    }
    try {
      const blob = await exportCellsCsv({
        title: `時系列 暦年集計（${result.survey}／${result.segment?.label ?? '全体'}）`,
        filename: fileName,
        mode: 'single',
        extra_columns: ['年', '区分', '収録四半期', '前年比'],
        metadata: {
          '調査種別': result.survey,
          '対象条件': result.segment?.label ?? '全体',
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '暦年集計CSVのダウンロードに失敗しました。')
    }
  }

  const onExportCompositionCsv = async () => {
    if (!result?.composition_series?.calculable) return
    setError('')
    const fileName = `timeseries_composition_${result.survey}.csv`
    const rows: Array<Record<string, unknown>> = []
    for (const cat of result.composition_series.categories ?? []) {
      for (const pt of cat.points ?? []) {
        rows.push({
          section: result.composition_series.label,
          label: cat.label,
          extra: {
            '期': pt.period_label,
            '前年同期差（pt）':
              pt.yoy?.calculable && pt.yoy.share_diff_points != null
                ? pt.yoy.share_diff_points.toFixed(1)
                : '',
          },
          cell: pt.cell,
        })
      }
    }
    try {
      const blob = await exportCellsCsv({
        title: `時系列 属性構成比推移（${result.composition_series.label}／${result.survey}）`,
        filename: fileName,
        mode: 'single',
        extra_columns: ['期', '前年同期差（pt）'],
        metadata: {
          '調査種別': result.survey,
          '対象条件': result.segment?.label ?? '全体',
        },
        rows,
        settings: result.settings ?? settings,
      })
      triggerBlobDownload(blob, fileName)
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? '構成比推移CSVのダウンロードに失敗しました。')
    }
  }

  return (
    <section className="panel">
      <h2 className="panel-title">時系列分析（四半期推移・前年同期比・欠損率推移）</h2>
      <p>
        {SOURCE_CREDIT}。調査種別（A1またはB1）ごとに複数期を並べ、四半期推移・前年同期比（既定）・
        直前期比（参考・季節性注意）・欠損率の推移・暦年集計（4四半期そろいの年のみ）を表示します。
        異なる調査種別のデータセットは合算・混在させません。
      </p>
      <SettingsBar settings={settings} onOpenSettings={onOpenSettings} />

      {datasets.length === 0 && (
        <p className="message error">先に「1. データ管理」タブで調査データを取り込んでください。</p>
      )}

      {/* Step 1: 調査種別と期間 */}
      <div className="step-box">
        <div className="detail-title">① 調査種別と対象期間（複数期）を選ぶ</div>
        <div className="action-row" style={{ marginTop: 4 }}>
          <label style={{ minWidth: 200 }}>
            調査種別（同一調査のみ比較）
            <select value={survey} onChange={(e) => setSurvey(e.target.value)}>
              <option value="A1">全国調査（A1）</option>
              <option value="B1">地域調査（B1）</option>
            </select>
          </label>
        </div>
        {surveyDatasets.length === 0 ? (
          <p className="meta-note" style={{ marginTop: 8 }}>
            {survey} の取り込み済みデータがありません。別の調査種別を選ぶか、「1. データ管理」から取り込んでください。
          </p>
        ) : (
          <div className="choice-grid" style={{ marginTop: 8 }}>
            {surveyDatasets.map((d) => {
              const checked = selectedIds.includes(d.dataset_id)
              return (
                <label key={d.dataset_id} className={`choice-chip ${checked ? 'choice-chip-active' : ''}`}>
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleDataset(d.dataset_id)}
                  />
                  <span>
                    {datasetLabel(d.dataset_id)}（{d.rows.toLocaleString('ja-JP')}人）
                  </span>
                </label>
              )
            })}
          </div>
        )}
      </div>

      {/* Step 2: 指標と絞り込み */}
      <div className="step-box">
        <div className="detail-title">② 推移を見る指標と対象条件を選ぶ</div>
        <div className="choice-grid" style={{ marginTop: 6 }}>
          {catalog.map((m) => {
            const checked = selectedMetrics.includes(m.key)
            return (
              <label
                key={m.key}
                className={`choice-chip ${checked ? 'choice-chip-active' : ''}`}
                title={m.note || undefined}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggleMetric(m.key)}
                />
                <span>
                  {m.label}{!m.calculable ? '（この調査では算出不能）' : ''}
                </span>
              </label>
            )
          })}
        </div>

        <div className="action-row" style={{ marginTop: 10 }}>
          <label style={{ minWidth: 200 }}>
            属性で絞り込む（任意）
            <select
              value={filterAxis}
              onChange={(e) => {
                setFilterAxis(e.target.value)
                setFilterValues([])
              }}
            >
              <option value="">全体（絞り込みなし）</option>
              {axes.filter((a) => a.available).map((a) => (
                <option key={a.key} value={a.key}>{a.label}</option>
              ))}
            </select>
          </label>
          <label style={{ minWidth: 200 }}>
            都道府県指定（任意・B1支出や訪問率用）
            <select value={prefectureNo} onChange={(e) => setPrefectureNo(e.target.value)}>
              <option value="">指定なし</option>
              {prefectures.map((p) => (
                <option key={p.no} value={p.no}>{p.name}</option>
              ))}
            </select>
          </label>
          <label style={{ minWidth: 200 }}>
            属性構成比の推移も出す（任意）
            <select value={compAxis} onChange={(e) => setCompAxis(e.target.value)}>
              <option value="">出さない</option>
              {compAxes.map((a) => (
                <option key={a.key} value={a.key}>{a.label}</option>
              ))}
            </select>
          </label>
        </div>

        {activeFilterAxisObj && activeFilterAxisObj.choices.length > 0 && (
          <div style={{ marginTop: 8 }}>
            <div className="meta-note">「{activeFilterAxisObj.label}」の絞り込み値（複数可）:</div>
            <div className="choice-grid">
              {activeFilterAxisObj.choices.map((ch) => {
                const checked = filterValues.includes(ch.code)
                return (
                  <label key={ch.code} className={`choice-chip ${checked ? 'choice-chip-active' : ''}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleFilterVal(ch.code)}
                    />
                    <span>{ch.label}</span>
                  </label>
                )
              })}
            </div>
          </div>
        )}
      </div>

      <div className="action-row" style={{ alignItems: 'center' }}>
        <button
          className="btn-primary"
          onClick={onRun}
          disabled={selectedIds.length === 0 || selectedMetrics.length === 0 || busy}
        >
          {busy ? '集計中…' : '推移を集計する'}
        </button>
        {result && (
          <button type="button" className="btn-ghost" onClick={onExportSeriesCsv}>
            四半期推移 CSV ダウンロード（出典・精度情報付き）
          </button>
        )}
        {message && <span className="meta-note">{message}</span>}
      </div>
      {error && <div className="message error">{error}</div>}

      {/* --- 結果表示 --- */}
      {result && (
        <div style={{ marginTop: 16 }}>
          {!result.yoy_available && (
            <div className="notice-box notice-warn" role="note">
              <strong>前年同期比について:</strong> {result.yoy_note}
            </div>
          )}

          <div className="notice-box" style={{ marginTop: 8 }}>
            <div>
              <strong>集計対象:</strong> {result.survey}／対象条件: {result.segment?.label ?? '全体'}／
              選択期: {(result.periods ?? []).map((p: any) => p.period_label).join(' → ')}
            </div>
            <div className="meta-note">季節性の注意: {result.seasonality_note}</div>
            {(result.category_change_notes ?? []).map((n: string) => (
              <div key={n} className="flag-warn">区分変更の注記: {n}</div>
            ))}
            {(result.notes ?? [])
              .filter((n: string) => n !== result.yoy_note && n !== result.seasonality_note
                && !(result.category_change_notes ?? []).includes(n))
              .map((n: string) => (
                <div key={n} className="meta-note">{n}</div>
              ))}
          </div>

          {/* 任意グラフ表示（既存ECharts使用・表中心の補助） */}
          {(result.periods ?? []).length >= 2 && (result.series ?? []).length > 0 && (
            <div className="action-row" style={{ alignItems: 'center' }}>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setShowChart(!showChart)}
              >
                {showChart ? '推移グラフを隠す' : '推移グラフを表示する（補助）'}
              </button>
              {showChart && (
                <select
                  value={chartMetricKey}
                  onChange={(e) => setChartMetricKey(e.target.value)}
                  aria-label="グラフ表示する指標"
                  style={{ width: 'auto' }}
                >
                  {(result.series ?? []).map((s: any) => (
                    <option key={s.key} value={s.key}>{s.label}</option>
                  ))}
                </select>
              )}
            </div>
          )}
          {showChart && chartOption && (
            <div className="chart-card" style={{ marginTop: 8 }}>
              <ReactECharts option={chartOption} style={{ height: 280 }} notMerge lazyUpdate />
              <div className="meta-note">
                実線が指標値、破線が無回答率（非加重）の推移です。正確な有効回答数や警告フラグは下の表で確認してください。
              </div>
            </div>
          )}

          {/* 四半期推移表 */}
          <h3 style={{ marginTop: 18 }}>四半期推移表</h3>
          <p className="meta-note">
            既定の変化指標は「前年同期比」です。「直前期比（参考）」は季節性の影響を受けるため、解釈時は季節性の注記を確認してください。
          </p>
          {(result.series ?? []).map((s: any) => (
            <div key={s.key} style={{ marginTop: 12 }}>
              <h4 style={{ margin: '6px 0' }}>
                {s.label}
                {s.note && <span className="meta-note">（{s.note}）</span>}
              </h4>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>期（調査回）</th>
                      <th>値（有効n・無回答率）</th>
                      <th>前年同期比（既定）</th>
                      <th>直前期比（参考・季節性注意）</th>
                      <th>無回答率</th>
                      <th>注意</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {(s.points ?? []).map((pt: any) => {
                      const flags = Array.from(new Set([
                        ...(pt.cell?.flags ?? []).filter(
                          (f: string) => !(pt.cell?.value == null && f === '表示抑制（標本不足）'),
                        ),
                        ...(pt.yoy?.flags ?? []),
                        ...(pt.qoq?.flags ?? []),
                      ]))
                      return (
                        <tr key={pt.dataset_id}>
                          <td>
                            {pt.period_label}
                            {pt.release && <div className="meta-note">{pt.release}</div>}
                          </td>
                          <td>{formatCell(pt.cell)}</td>
                          <td>
                            <div>{formatChangeCell(pt.yoy, s.unit)}</div>
                            {pt.yoy?.baseline_period_label && (
                              <div className="meta-note">基準: {pt.yoy.baseline_period_label}</div>
                            )}
                          </td>
                          <td>
                            <div>{formatChangeCell(pt.qoq, s.unit)}</div>
                            {pt.qoq?.baseline_period_label && (
                              <div className="meta-note">基準: {pt.qoq.baseline_period_label}（季節性注意）</div>
                            )}
                          </td>
                          <td>{formatMissingRates(pt.cell)}</td>
                          <td className={flags.length > 0 ? 'flag-warn' : ''}>
                            {flags.join(' / ')}
                          </td>
                          <td>
                            <details>
                              <summary>詳細</summary>
                              <div>値の詳細: {formatCellDetail(pt.cell)}</div>
                              {pt.qoq?.note && <div>直前期比注記: {pt.qoq.note}</div>}
                            </details>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ))}

          {/* 欠損率の推移 */}
          <div className="chart-head" style={{ marginTop: 20 }}>
            <h3 style={{ margin: 0 }}>欠損率の推移（主要指標）</h3>
            <button type="button" className="btn-ghost" onClick={onExportMissingTrendCsv}>
              欠損率推移 CSV
            </button>
          </div>
          <p className="meta-note">
            欠損率の変化が指標値の見かけ上の変化として現れていないかを確認するための期別推移です（閾値既定10%）。
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>指標</th>
                  {(result.periods ?? []).map((p: any) => (
                    <th key={p.dataset_id}>{p.period_label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(result.missing_rate_trends ?? []).map((row: any) => (
                  <tr key={row.key}>
                    <td>{row.label}</td>
                    {(row.points ?? []).map((pt: any) => (
                      <td key={pt.dataset_id}>
                        <div>
                          非加重 {pt.missing_rate != null ? `${(pt.missing_rate * 100).toFixed(1)}%` : '-'}／
                          加重 {pt.missing_rate_weighted != null ? `${(pt.missing_rate_weighted * 100).toFixed(1)}%` : '-'}
                        </div>
                        <div className="meta-note">
                          不明{pt.n_unknown}・空欄{pt.n_blank}
                          {pt.delta_points != null
                            ? `／前期差 ${pt.delta_points > 0 ? '+' : ''}${pt.delta_points.toFixed(1)}pt`
                            : ''}
                        </div>
                        {pt.warning && <div className="flag-warn">欠損率警告</div>}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* 暦年集計 */}
          <div className="chart-head" style={{ marginTop: 20 }}>
            <h3 style={{ margin: 0 }}>暦年集計（4四半期そろいの年のみ算出）</h3>
            <button type="button" className="btn-ghost" onClick={onExportCalendarCsv}>
              暦年集計 CSV
            </button>
          </div>
          <p className="meta-note">
            Q1〜Q4の4四半期がそろった年のみ、四半期データを結合（行の合算）して暦年値を算出します。
            4四半期がそろっていない年は「部分年」として明示し、年次値と混ぜません。
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>年</th>
                  <th>区分</th>
                  <th>収録四半期</th>
                  {(result.series ?? []).map((s: any) => (
                    <th key={s.key}>{s.label}</th>
                  ))}
                  <th>注記</th>
                </tr>
              </thead>
              <tbody>
                {(result.calendar_years ?? []).map((cy: any) => (
                  <tr key={cy.year}>
                    <td>{cy.year}年</td>
                    <td className={!cy.is_complete_year ? 'flag-warn' : ''}>
                      {cy.status_label}
                    </td>
                    <td>{(cy.quarters_present ?? []).map((q: number) => `Q${q}`).join(', ')}</td>
                    {(result.series ?? []).map((s: any) => {
                      if (!cy.is_complete_year || !cy.metrics) {
                        return <td key={s.key} className="meta-note">部分年（算出せず）</td>
                      }
                      const cell = cy.metrics[s.key]
                      const yoy = cy.yoy?.[s.key]
                      return (
                        <td key={s.key}>
                          <div>{formatCell(cell)}</div>
                          {yoy?.calculable && (
                            <div className="meta-note">
                              前年比: {formatChangeCell(yoy, s.unit)}
                            </div>
                          )}
                        </td>
                      )
                    })}
                    <td className="meta-note">{cy.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* 属性構成比の推移 */}
          {result.composition_series && (
            <div style={{ marginTop: 20 }}>
              <div className="chart-head">
                <h3 style={{ margin: 0 }}>属性構成比の推移（{result.composition_series.label}）</h3>
                {result.composition_series.calculable && (
                  <button type="button" className="btn-ghost" onClick={onExportCompositionCsv}>
                    属性構成比推移 CSV
                  </button>
                )}
              </div>
              {!result.composition_series.calculable ? (
                <p className="meta-note">算出不能: {result.composition_series.reason}</p>
              ) : (
                <>
                  {(result.composition_series.excluded_categories ?? []).length > 0 && (
                    <div className="notice-box notice-warn" style={{ marginBottom: 8 }}>
                      <strong>共通区分にないため系列から除外された項目:</strong>{' '}
                      {result.composition_series.excluded_categories
                        .map((e: any) => `${e.label}（コード${e.code}：${e.present_in.join('・')}のみ）`)
                        .join('／')}
                    </div>
                  )}
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>区分</th>
                          {(result.periods ?? []).map((p: any) => (
                            <th key={p.dataset_id}>{p.period_label}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {(result.composition_series.categories ?? []).map((cat: any) => (
                          <tr key={cat.code}>
                            <td>{cat.label}</td>
                            {(cat.points ?? []).map((pt: any) => (
                              <td key={pt.dataset_id}>
                                <div>{formatValue(pt.cell?.value, '割合')}</div>
                                <div className="meta-note">
                                  該当{pt.cell?.n_matched != null ? pt.cell.n_matched.toLocaleString('ja-JP') : '-'}人／
                                  分母{(pt.cell?.n_valid ?? 0).toLocaleString('ja-JP')}人
                                  {pt.yoy?.calculable && pt.yoy.share_diff_points != null
                                    ? `／前年差 ${pt.yoy.share_diff_points > 0 ? '+' : ''}${pt.yoy.share_diff_points.toFixed(1)}pt`
                                    : ''}
                                </div>
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
