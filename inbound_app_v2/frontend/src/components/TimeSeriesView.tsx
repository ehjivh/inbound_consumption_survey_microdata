import { useEffect, useMemo, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import {
  analyzeTimeSeries, fetchPeopleAxes, fetchRegions, fetchTimeSeriesCatalog,
} from '../api'
import {
  SOURCE_CREDIT, datasetLabel, formatCell, formatCellDetail, formatDiff,
  formatPctChange, formatValue, type CellLike,
} from '../format'
import type {
  AggregateSettingsInput, SegmentAxis, TimeSeriesChange,
  TimeSeriesMetricCatalogItem,
} from '../types'
import type { IngestDataset } from './DataManagement'

const DEFAULT_SETTINGS: AggregateSettingsInput = {
  weighted: true,
  small_n_threshold: 30,
  small_n_mode: 'warn',
  missing_rate_threshold: 0.10,
}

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
export default function TimeSeriesView({ datasets }: { datasets: IngestDataset[] }) {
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
  const [settings, setSettings] = useState<AggregateSettingsInput>(DEFAULT_SETTINGS)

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
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 16, right: 20, top: 28, bottom: 48, containLabel: true },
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

  return (
    <section className="panel">
      <h2 className="panel-title">時系列分析（四半期推移・前年同期比・欠損率推移）</h2>
      <p>
        {SOURCE_CREDIT}。調査種別（A1またはB1）ごとに複数期を並べ、四半期推移・前年同期比（既定）・
        直前期比（参考・季節性注意）・欠損率の推移・暦年集計（4四半期そろいの年のみ）を表示します。
        異なる調査種別のデータセットは合算・混在させません。
      </p>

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

      <details style={{ marginTop: 10 }}>
        <summary>集計設定（小標本警告・表示抑制・欠損率警告の閾値）</summary>
        <div className="action-row">
          <label style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
            <input
              type="checkbox"
              checked={settings.weighted}
              onChange={(e) => setSettings({ ...settings, weighted: e.target.checked })}
            />
            <span>ウェイトバック集計（オフで非加重・参考）</span>
          </label>
          <label>
            小標本閾値（既定30）
            <input
              type="number"
              min={1}
              max={1000}
              value={settings.small_n_threshold}
              onChange={(e) => setSettings({ ...settings, small_n_threshold: Number(e.target.value) || 30 })}
              style={{ width: 90 }}
            />
          </label>
          <label>
            小標本セルの扱い
            <select
              value={settings.small_n_mode}
              onChange={(e) => setSettings({ ...settings, small_n_mode: e.target.value as 'warn' | 'suppress' })}
            >
              <option value="warn">警告付き表示（既定）</option>
              <option value="suppress">表示抑制（標本不足）</option>
            </select>
          </label>
          <label>
            欠損率警告閾値（%、既定10）
            <input
              type="number"
              min={1}
              max={100}
              value={Math.round(settings.missing_rate_threshold * 100)}
              onChange={(e) =>
                setSettings({ ...settings, missing_rate_threshold: (Number(e.target.value) || 10) / 100 })
              }
              style={{ width: 90 }}
            />
          </label>
        </div>
      </details>

      <div className="action-row" style={{ alignItems: 'center' }}>
        <button
          className="btn-primary"
          onClick={onRun}
          disabled={selectedIds.length === 0 || selectedMetrics.length === 0 || busy}
        >
          {busy ? '集計中…' : '推移を集計する'}
        </button>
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
          <h3 style={{ marginTop: 20 }}>欠損率の推移（主要指標）</h3>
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
          <h3 style={{ marginTop: 20 }}>暦年集計（4四半期そろいの年のみ算出）</h3>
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
              <h3>属性構成比の推移（{result.composition_series.label}）</h3>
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
