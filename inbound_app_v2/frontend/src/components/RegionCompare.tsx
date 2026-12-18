import { useEffect, useState } from 'react'
import {
  compareRegion, createRegion, deleteRegion, fetchIngestDatasets,
  fetchRegions, searchPlaces, updateRegion
} from '../api'

type Place = { code: string; name: string; prefecture_no: number | null }
type Region = {
  id: string; name: string; description?: string; preset?: boolean
  prefecture_nos: number[]; places: Place[]; airport_codes: string[]
  exclude_place_codes: string[]; target_se_rate?: number
}
type Cell = {
  value: number | null; unit: string; n_valid: number; n_total: number
  missing_rate: number | null; flags: string[]
}
type ContrastRow = {
  key: string; label: string; target: Cell | null; comparison: Cell | null
  diff: number | null; ratio: number | null; share_diff_points: number | null
  missing_rate_diff: number | null; flags: string[]
}

function fmt(cell: Cell | null): string {
  if (!cell) return '-'
  if (cell.value === null) return cell.flags.join(' / ') || '算出不能'
  const v = cell.unit === '割合'
    ? `${(cell.value * 100).toFixed(1)}%`
    : Math.round(cell.value).toLocaleString('ja-JP')
  const missing = cell.missing_rate === null
    ? '' : ` 欠損${(cell.missing_rate * 100).toFixed(1)}%`
  return `${v}（n=${cell.n_valid}/${cell.n_total}${missing}）`
}

/** Phase 3 地域比較画面: 定義編集・比較対象選択・対比表・特色ランキング・周遊。 */
export default function RegionCompare() {
  const [datasets, setDatasets] = useState<string[]>([])
  const [datasetId, setDatasetId] = useState('')
  const [regions, setRegions] = useState<Region[]>([])
  const [prefectures, setPrefectures] = useState<
    Array<{ no: number; name: string; target_se_rate: number }>>([])
  const [targetId, setTargetId] = useState('preset:senshu')
  const [mode, setMode] = useState('outside')
  const [otherId, setOtherId] = useState('preset:prefecture:26')
  const [result, setResult] = useState<any>(null)
  const [message, setMessage] = useState('')
  // 定義編集フォーム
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
  }).catch(() => setMessage('地域定義を取得できませんでした'))

  useEffect(() => {
    reloadRegions()
    fetchIngestDatasets().then((data) => {
      const ids = (data.datasets ?? []).map((d: { dataset_id: string }) => d.dataset_id)
      setDatasets(ids)
      if (ids.length) setDatasetId(ids[0])
    }).catch(() => setMessage('取り込み済み一覧を取得できませんでした'))
  }, [])

  const target = regions.find((r) => r.id === targetId)

  const onRun = async () => {
    try {
      const data = await compareRegion({
        dataset_ids: [datasetId], target_id: targetId,
        comparison_mode: mode,
        other_region_id: mode === 'other_region' ? otherId : undefined
      })
      setResult(data)
      setMessage(`${data.weighted_label}／${data.survey}`)
    } catch {
      setMessage('地域比較に失敗しました。データセットと地域定義を確認してください')
    }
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
      exclude_place_codes: formExcludes.split(/[,\s]+/).filter(Boolean)
    }
    try {
      if (editId) await updateRegion(editId, definition)
      else await createRegion(definition)
      setEditId(null); setFormName(''); setFormPrefs([]); setFormPlaces([])
      setFormAirports(''); setFormExcludes('')
      await reloadRegions()
      setMessage('地域定義を保存しました')
    } catch {
      setMessage('保存に失敗しました。名前と構成要素（都道府県・訪問地・空港）を確認してください')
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

  return (
    <section className="panel">
      <h2 className="panel-title">0.6 地域比較（対象地域 vs 比較対象）</h2>
      <p>観光庁「インバウンド消費動向調査」個票データより算出。
        各値に有効nと欠損率を併記し、差の大きさと標本の確からしさを並べます（強み・弱みの自動文章化はしません）。</p>
      <div className="action-row">
        <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
          {datasets.map((id) => <option key={id} value={id}>{id}</option>)}
        </select>
        <select value={targetId} onChange={(e) => setTargetId(e.target.value)}>
          {regions.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}{r.target_se_rate ? `（目標標準誤差率${Math.round(r.target_se_rate * 100)}%区分）` : ''}
            </option>))}
        </select>
        <select value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="outside">対象地域以外（既定）</option>
          <option value="nationwide">全国（対象地域を含む）</option>
          <option value="other_region">任意の他地域</option>
          <option value="same_prefecture_other">同じ都道府県内の他地域</option>
        </select>
        {mode === 'other_region' && (
          <select value={otherId} onChange={(e) => setOtherId(e.target.value)}>
            {regions.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>)}
        <button className="btn-primary" onClick={onRun} disabled={!datasetId}>比較する</button>
        <span>{message}</span>
      </div>
      {target?.description && <p>{target.description}</p>}

      <h3>地域定義の作成・編集</h3>
      <div className="action-row">
        <input placeholder="地域名" value={formName}
          onChange={(e) => setFormName(e.target.value)} />
        <select multiple size={4} value={formPrefs.map(String)}
          onChange={(e) => setFormPrefs(
            Array.from(e.target.selectedOptions).map((o) => Number(o.value)))}>
          {prefectures.map((p) => (
            <option key={p.no} value={p.no}>
              {p.name}（目標標準誤差率{Math.round(p.target_se_rate * 100)}%）
            </option>))}
        </select>
        <input placeholder="空港コード（例: KIX）" value={formAirports}
          onChange={(e) => setFormAirports(e.target.value)} />
        <input placeholder="除外コード（例: 2790005）" value={formExcludes}
          onChange={(e) => setFormExcludes(e.target.value)} />
      </div>
      <div className="action-row">
        <input placeholder="訪問地を検索（名称またはコード）" value={placeQuery}
          onChange={(e) => setPlaceQuery(e.target.value)} />
        <button onClick={onSearchPlaces}>訪問地を検索</button>
        {placeHits.slice(0, 10).map((p: any) => (
          <button key={p.place_code} onClick={() => setFormPlaces(
            [...formPlaces.filter((x) => x.code !== p.place_code),
             { code: p.place_code, name: p.place_name, prefecture_no: p.prefecture_no }])}>
            + {p.place_name}（{p.place_code}）
          </button>))}
      </div>
      <div className="action-row">
        <span>選択中の訪問地: {formPlaces.map((p) => `${p.name}(${p.code})`).join('、') || 'なし'}</span>
        <button className="btn-primary" onClick={onSave}>
          {editId ? '定義を更新' : '定義を保存'}</button>
        {target && <button onClick={() => onEdit(target)}>
          {target.preset ? 'プリセットを複製して編集' : '選択中の定義を編集'}</button>}
        {target && !target.preset && (
          <button onClick={async () => { await deleteRegion(target.id); reloadRegions() }}>
            選択中の定義を削除</button>)}
      </div>

      {result && (
        <>
          <p>対象 n={result.counts.n_target}／比較 n={result.counts.n_comparison}
            ／重なり n={result.counts.n_overlap}
            {result.counts.exclusive ? '（排他的比較）' : ''}</p>
          {(result.notes ?? []).map((n: string) => <p key={n}>{n}</p>)}
          <h3>特色ランキング（構成比差の大きい順）</h3>
          <table>
            <thead><tr><th>順位</th><th>項目</th><th>対象</th><th>比較</th>
              <th>差(pt)</th><th>分母n（対象/比較）</th><th>欠損率差</th><th>フラグ</th></tr></thead>
            <tbody>
              {(result.feature_ranking ?? []).slice(0, 20).map((e: any) => (
                <tr key={e.key}>
                  <td>{e.rank ?? '対象外'}</td><td>{e.label}</td>
                  <td>{(e.target_value * 100).toFixed(1)}%</td>
                  <td>{(e.comparison_value * 100).toFixed(1)}%</td>
                  <td>{e.share_diff_points.toFixed(1)}</td>
                  <td>{e.target_denominator_n}/{e.comparison_denominator_n}</td>
                  <td>{e.missing_rate_diff === null ? '-'
                    : `${(e.missing_rate_diff * 100).toFixed(1)}pt`}</td>
                  <td>{(e.flags ?? []).join(' / ')}</td>
                </tr>))}
            </tbody>
          </table>
          <h3>対比表</h3>
          <table>
            <thead><tr><th>指標</th><th>対象地域</th><th>{result.comparison_label}</th>
              <th>差</th><th>比</th><th>欠損率差</th><th>フラグ</th></tr></thead>
            <tbody>
              {(result.contrast ?? []).map((r: ContrastRow) => (
                <tr key={r.key}>
                  <td>{r.label}</td><td>{fmt(r.target)}</td><td>{fmt(r.comparison)}</td>
                  <td>{r.diff === null ? '-' : r.diff.toLocaleString('ja-JP', { maximumFractionDigits: 2 })}</td>
                  <td>{r.ratio === null ? '-' : r.ratio.toFixed(2)}</td>
                  <td>{r.missing_rate_diff === null ? '-'
                    : `${(r.missing_rate_diff * 100).toFixed(1)}pt`}</td>
                  <td>{r.flags.join(' / ')}</td>
                </tr>))}
            </tbody>
          </table>
          <h3>周遊構造（対象地域訪問者）</h3>
          <p>併訪先: {(result.itinerary.co_visited_places ?? []).slice(0, 10)
            .map((e: any) => `${e.label}(n=${e.n})`).join('、') || 'なし'}</p>
          <p>併訪都道府県: {(result.itinerary.co_visited_prefectures ?? []).slice(0, 10)
            .map((e: any) => `${e.label}(n=${e.n})`).join('、') || 'なし'}</p>
          <p>地域内訳: {(result.itinerary.internal_places ?? [])
            .map((e: any) => `${e.label}(n=${e.n})`).join('、') || 'なし'}</p>
          <p>{result.itinerary.note}</p>
        </>
      )}
    </section>
  )
}
