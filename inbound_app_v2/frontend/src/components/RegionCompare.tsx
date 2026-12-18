import { useEffect, useState } from 'react'
import {
  compareRegion, createRegion, deleteRegion, exportRegion, fetchRegions,
  importRegion, searchPlaces, updateRegion,
} from '../api'
import {
  SOURCE_CREDIT, datasetLabel, formatCell, formatDiff, formatValue,
  type CellLike,
} from '../format'
import type { IngestDataset } from './DataManagement'

type Place = { code: string; name: string; prefecture_no: number | null }
type Region = {
  id: string; name: string; description?: string; preset?: boolean
  prefecture_nos: number[]; places: Place[]; airport_codes: string[]
  exclude_place_codes: string[]; target_se_rate?: number
}
type ContrastRow = {
  key: string; label: string; section?: string
  target: CellLike | null; comparison: CellLike | null
  diff: number | null; ratio: number | null; share_diff_points: number | null
  missing_rate_diff: number | null; flags: string[]
}

const KPI_KEYS = ['visitors', 'avg_nights', 'spending_total_per_person', 'spending_per_night']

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
    bits.push(`感度範囲: 無回答を0円とみなすと${formatValue(cell.sensitivity.zero_imputed, cell.unit)}`)
  }
  if (cell.note) bits.push(cell.note)
  return bits.join('／')
}

/** 地域比較画面: ①データ ②地域 ③比較対象を選んで、特色と現状を読む。 */
export default function RegionCompare({ datasets }: { datasets: IngestDataset[] }) {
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
  const [editId, setEditId] = useState<string | null>(null)
  const [formName, setFormName] = useState('')
  const [formPrefs, setFormPrefs] = useState<number[]>([])
  const [formPlaces, setFormPlaces] = useState<Place[]>([])
  const [formAirports, setFormAirports] = useState('')
  const [formExcludes, setFormExcludes] = useState('')
  const [placeQuery, setPlaceQuery] = useState('')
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

  const onRun = async () => {
    setBusy(true); setError('')
    try {
      const data = await compareRegion({
        dataset_ids: [datasetId], target_id: targetId,
        comparison_mode: mode,
        other_region_id: mode === 'other_region' ? otherId : undefined,
      })
      setResult(data)
      setMessage(`${data.weighted_label}／${data.survey}`)
    } catch (e: any) {
      setError(e?.response?.data?.detail
        ?? '地域比較に失敗しました。データと地域の選択を確認してください。')
    } finally { setBusy(false) }
  }

  const onSearchPlaces = async () => {
    const data = await searchPlaces(placeQuery)
    setPlaceHits(data.places ?? [])
    if (data.note) setMessage(data.note)
  }

  const onSave = async () => {
    const definition = {
      name: formName, prefecture_nos: formPrefs, places: formPlaces,
      airport_codes: formAirports.split(/[,\s]+/).filter(Boolean),
      exclude_place_codes: formExcludes.split(/[,\s]+/).filter(Boolean),
    }
    try {
      if (editId) await updateRegion(editId, definition)
      else await createRegion(definition)
      setEditId(null); setFormName(''); setFormPrefs([]); setFormPlaces([])
      setFormAirports(''); setFormExcludes('')
      await reloadRegions()
      setMessage('地域定義を保存しました')
    } catch {
      setError('保存に失敗しました。名前と構成要素（都道府県・訪問地・空港）を確認してください。')
    }
  }

  const onEdit = (r: Region) => {
    setEditId(r.preset ? null : r.id)
    setFormName(r.preset ? `${r.name}（複製）` : r.name)
    setFormPrefs(r.prefecture_nos ?? [])
    setFormPlaces(r.places ?? [])
    setFormAirports((r.airport_codes ?? []).join(', '))
    setFormExcludes((r.exclude_place_codes ?? []).join(', '))
  }

  const onExport = async () => {
    if (!target) return
    const data = await exportRegion(target.id)
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url; a.download = `${target.name}.json`; a.click()
    URL.revokeObjectURL(url)
  }
  const onImport = async (file: File) => {
    try {
      await importRegion(JSON.parse(await file.text()))
      await reloadRegions()
      setMessage('地域定義を読み込みました')
    } catch { setError('地域定義ファイルの読み込みに失敗しました。') }
  }

  const contrast: ContrastRow[] = result?.contrast ?? []
  const kpis = KPI_KEYS
    .map((k) => contrast.find((r) => r.key === k))
    .filter(Boolean) as ContrastRow[]
  const sections = [...new Set(contrast.map((r) => r.section ?? '指標'))]
  const ranking: any[] = (result?.feature_ranking ?? []).slice(0, 15)
  const maxDiff = Math.max(1, ...ranking.map((e) => Math.abs(e.share_diff_points ?? 0)))

  return (
    <section className="panel">
      <h2 className="panel-title">地域比較（地域の特性と現状を見る）</h2>
      <p>{SOURCE_CREDIT}。選んだ地域を比較対象と並べ、差の大きさと
        回答者数・無回答の割合をあわせて示します。強み・弱みの判定は自動では行いません。</p>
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
                {r.name}{r.target_se_rate && r.target_se_rate >= 0.2 ? '（誤差大きめ）' : ''}
              </option>))}
          </select>
        </label>
        <label>③ 比較対象
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="outside">その地域以外（おすすめ）</option>
            <option value="nationwide">全国（その地域を含む）</option>
            <option value="other_region">別の地域と比べる</option>
            <option value="same_prefecture_other">同じ都道府県の他地域</option>
          </select>
        </label>
        {mode === 'other_region' && (
          <select value={otherId} onChange={(e) => setOtherId(e.target.value)} aria-label="比較する地域">
            {regions.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>)}
        <button className="btn-primary" onClick={onRun} disabled={!datasetId || busy}>
          {busy ? '集計中…' : '比較する'}</button>
        <span>{message}</span>
      </div>
      <p className="meta-note">全国調査（A1）は国籍や買物の詳しさ、地域調査（B1）は都道府県ごとの
        訪問者数や泊数に向いています。市区町村単位の地域は、訪問地の記録から判定します。</p>
      {target?.description && <p>{target.description}</p>}
      {target?.target_se_rate != null && target.target_se_rate >= 0.2 && (
        <p className="message error">この県は標本誤差が大きめの区分（目標標準誤差率20%）です。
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
        <p className="meta-note">都道府県はCtrlキー（MacはCommandキー）を押しながら複数選べます。</p>
        <div className="action-row">
          <input placeholder="訪問地を検索（名称またはコード）" value={placeQuery}
            onChange={(e) => setPlaceQuery(e.target.value)} />
          <button onClick={onSearchPlaces}>訪問地を検索</button>
          {placeHits.slice(0, 10).map((p: any) => (
            <button key={p.place_code} onClick={() => setFormPlaces(
              [...formPlaces.filter((x) => x.code !== p.place_code),
               { code: p.place_code, name: p.place_name, prefecture_no: p.prefecture_no }])}>
              + {p.place_name}
            </button>))}
        </div>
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
          {target && <button onClick={() => onEdit(target)}>
            {target.preset ? '選択中の地域を複製して編集' : '選択中の定義を編集'}</button>}
          {target && !target.preset && (
            <button onClick={async () => {
              await deleteRegion(target.id)
              setTargetId('')
              reloadRegions()
            }}>選択中の定義を削除</button>)}
          {target && <button onClick={onExport}>定義をファイルへ書き出す</button>}
          <label>定義ファイルを読み込む
            <input type="file" accept=".json" onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) onImport(f)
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
                {kpis.map((r) => (
                  <div className="kpi-card" key={r.key}>
                    <div className="kpi-label">{r.label}</div>
                    <div className="kpi-value">{formatValue(r.target?.value ?? null, r.target?.unit ?? '')}</div>
                    <div className="meta-note">
                      {result.comparison_label}: {formatValue(r.comparison?.value ?? null, r.comparison?.unit ?? '')}
                      （差 {formatDiff(r.diff, r.share_diff_points, r.target?.unit ?? '')}）
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}

          <h3>特色ランキング（割合の差が大きい順）</h3>
          <p className="meta-note">対象地域と比較対象で割合の差（pt＝ポイント）が大きい項目です。
            右に伸びるほど対象地域で割合が高く、左に伸びるほど低いことを示します。
            回答者が少ない項目は順位から外しています。</p>
          <div className="table-wrap">
            <table>
              <thead><tr><th>順位</th><th>項目</th><th>対象</th><th>比較</th>
                <th>差</th><th>分母（対象/比較）</th><th>無回答率の差</th><th>注意</th></tr></thead>
              <tbody>
                {ranking.map((e: any) => (
                  <tr key={e.key}>
                    <td>{e.rank ?? '対象外'}</td><td>{e.label}</td>
                    <td>{(e.target_value * 100).toFixed(1)}%</td>
                    <td>{(e.comparison_value * 100).toFixed(1)}%</td>
                    <td>
                      <span>{e.share_diff_points > 0 ? '+' : ''}{e.share_diff_points.toFixed(1)}pt</span>
                      <span aria-hidden style={{
                        display: 'inline-block', verticalAlign: 'middle', marginLeft: 6,
                        height: 10, width: `${Math.abs(e.share_diff_points) / maxDiff * 80}px`,
                        background: e.share_diff_points >= 0 ? '#2f7d4f' : '#b3543f',
                      }} />
                    </td>
                    <td>{e.target_denominator_n.toLocaleString('ja-JP')}/
                      {e.comparison_denominator_n.toLocaleString('ja-JP')}人</td>
                    <td>{e.missing_rate_diff === null ? '-'
                      : `${e.missing_rate_diff > 0 ? '+' : ''}${(e.missing_rate_diff * 100).toFixed(1)}pt`}</td>
                    <td>{(e.flags ?? []).join(' / ')}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>

          <h3>対比表（全指標）</h3>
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
                        <td>{r.flags.join(' / ')}</td>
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

          <h3>周遊（対象地域を訪れた人は、ほかにどこへ行ったか）</h3>
          {([
            ['あわせて訪れた訪問地', result.itinerary.co_visited_places],
            ['あわせて訪れた都道府県', result.itinerary.co_visited_prefectures],
            ['地域の中の訪問地', result.itinerary.internal_places],
            ['対象地域の前に訪れた場所', result.itinerary.before_places],
            ['対象地域の後に訪れた場所', result.itinerary.after_places],
          ] as Array<[string, any[] | undefined]>).map(([title, entries]) => (
            entries && entries.length > 0 && (
              <div key={title}>
                <h4>{title}</h4>
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>場所</th><th>回答者数</th>
                      <th>対象地域訪問者に占める割合</th><th>注意</th></tr></thead>
                    <tbody>
                      {entries.slice(0, 10).map((e: any) => (
                        <tr key={e.key ?? e.label}>
                          <td>{e.label}</td>
                          <td>{e.n.toLocaleString('ja-JP')}人</td>
                          <td>{e.share_of_target != null
                            ? `${(e.share_of_target * 100).toFixed(1)}%` : '-'}</td>
                          <td>{e.small_n ? '回答者が少ない' : ''}</td>
                        </tr>))}
                    </tbody>
                  </table>
                </div>
              </div>
            )
          ))}
          <p className="meta-note">{result.itinerary.note}</p>
        </>
      )}
    </section>
  )
}
