/**
 * pages/Settings.tsx
 * セグメント設定 GUI（条件式ビルダー + 訪問地ピッカー）
 */

import { useEffect, useId, useRef, useState } from 'react'
import { api, PrefectureGroup, Segment, SegmentCondition, SegmentRules } from '@/api/client'
import { useStore } from '@/store/useStore'

const OPERATORS = [
  { value: 'eq',       label: '＝ 一致' },
  { value: 'neq',      label: '≠ 不一致' },
  { value: 'contains', label: '含む' },
  { value: 'in',       label: 'いずれかに一致' },
  { value: 'not_in',   label: 'いずれにも不一致' },
  { value: 'gt',       label: '＞ より大きい' },
  { value: 'gte',      label: '≧ 以上' },
  { value: 'lt',       label: '＜ より小さい' },
  { value: 'lte',      label: '≦ 以下' },
  { value: 'is_null',  label: 'null である' },
  { value: 'not_null', label: 'null でない' },
]

// D1_* / D2_* 列（訪問地列）かどうか判定
const isPlaceCol = (variable: string) => /^D[12]_\d+$/i.test(variable.trim())

// value ↔ string[] 変換
function toArray(value: string | number | string[]): string[] {
  if (Array.isArray(value)) return value
  if (typeof value === 'string') return value ? value.split(',').map(s => s.trim()).filter(Boolean) : []
  return []
}

const newCondition = (): SegmentCondition => ({ variable: '', operator: 'eq', value: '' })
const newSegment   = (): Segment => ({ name: '新規セグメント', logic: 'AND', conditions: [newCondition()] })

// ══════════════════════════════════════════════════════════════
// PlacePicker コンポーネント（都道府県グループ付き訪問地マルチ選択）
// ══════════════════════════════════════════════════════════════

interface PlacePickerProps {
  prefectures: PrefectureGroup[]
  selected: string[]
  onChange: (names: string[]) => void
  onClose: () => void
}

function PlacePicker({ prefectures, selected, onChange, onClose }: PlacePickerProps) {
  const [search,   setSearch]   = useState('')
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const panelRef = useRef<HTMLDivElement>(null)

  // パネル外クリックで閉じる
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (panelRef.current && !panelRef.current.contains(e.target as Node)) onClose()
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [onClose])

  const toggle = (name: string) =>
    onChange(selected.includes(name) ? selected.filter(n => n !== name) : [...selected, name])

  const togglePref = (pref: PrefectureGroup) => {
    const names = pref.places.map(p => p.name)
    const allChecked = names.every(n => selected.includes(n))
    onChange(allChecked ? selected.filter(n => !names.includes(n)) : [...new Set([...selected, ...names])])
  }

  const toggleExpand = (id: string) => {
    const next = new Set(expanded); next.has(id) ? next.delete(id) : next.add(id); setExpanded(next)
  }

  const lowerSearch = search.toLowerCase()
  const filtered = prefectures
    .map(pref => ({
      ...pref,
      places: pref.places.filter(p =>
        !lowerSearch || p.name.toLowerCase().includes(lowerSearch) || pref.name.toLowerCase().includes(lowerSearch)
      ),
    }))
    .filter(pref => pref.places.length > 0)

  // 検索中は一致する都道府県をすべて展開
  useEffect(() => {
    if (search) setExpanded(new Set(filtered.map(p => p.id)))
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search])

  return (
    <div
      ref={panelRef}
      className="absolute z-50 mt-1 w-96 bg-white border border-gray-200 rounded-xl shadow-xl flex flex-col"
      style={{ maxHeight: '440px' }}
    >
      {/* ヘッダー検索 */}
      <div className="px-3 pt-3 pb-2 border-b border-gray-100 flex items-center gap-2">
        <input
          autoFocus
          className="input text-sm flex-1"
          placeholder="都道府県・市区町村を検索…"
          value={search}
          onChange={e => setSearch(e.target.value)}
        />
        <button className="text-xs text-gray-400 hover:text-gray-600 px-1" onClick={onClose}>✕</button>
      </div>

      {/* 選択数バー */}
      {selected.length > 0 && (
        <div className="px-3 py-1.5 bg-brand-50 border-b border-brand-100 flex items-center justify-between">
          <span className="text-xs text-brand-700 font-medium">{selected.length} 件選択中</span>
          <button className="text-xs text-red-400 hover:text-red-600" onClick={() => onChange([])}>すべて解除</button>
        </div>
      )}

      {/* 都道府県アコーディオン */}
      <div className="overflow-y-auto flex-1">
        {filtered.length === 0 && (
          <p className="text-center text-gray-400 py-6 text-xs">該当する地名が見つかりません</p>
        )}
        {filtered.map(pref => {
          const isOpen       = expanded.has(pref.id)
          const checkedCount = pref.places.filter(p => selected.includes(p.name)).length
          const allChecked   = checkedCount === pref.places.length && pref.places.length > 0
          const someChecked  = checkedCount > 0 && !allChecked
          return (
            <div key={pref.id} className="border-b border-gray-50 last:border-0">
              {/* 都道府県ヘッダー行 */}
              <div className="flex items-center gap-2 px-3 py-2 hover:bg-gray-50 select-none">
                <input
                  type="checkbox"
                  className="cursor-pointer accent-brand-600 flex-shrink-0"
                  checked={allChecked}
                  ref={el => { if (el) el.indeterminate = someChecked }}
                  onChange={() => togglePref(pref)}
                  onClick={e => e.stopPropagation()}
                />
                <span
                  className="flex-1 font-medium text-gray-700 text-xs cursor-pointer"
                  onClick={() => toggleExpand(pref.id)}
                >
                  {pref.name}
                  {checkedCount > 0 && (
                    <span className="ml-1.5 text-brand-600 font-bold">({checkedCount})</span>
                  )}
                </span>
                <span
                  className="text-gray-400 text-xs w-4 text-center cursor-pointer"
                  onClick={() => toggleExpand(pref.id)}
                >
                  {isOpen ? '▲' : '▼'}
                </span>
              </div>
              {/* 市区町村リスト */}
              {isOpen && (
                <div className="pl-8 pb-1 grid grid-cols-2 gap-x-2">
                  {pref.places.map(place => (
                    <label
                      key={place.id}
                      className="flex items-center gap-1.5 py-0.5 px-1 rounded hover:bg-gray-50 cursor-pointer"
                    >
                      <input
                        type="checkbox"
                        className="cursor-pointer accent-brand-600"
                        checked={selected.includes(place.name)}
                        onChange={() => toggle(place.name)}
                      />
                      <span className="text-xs text-gray-600 truncate">{place.name}</span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* フッター */}
      <div className="px-3 py-2 border-t border-gray-100 flex justify-end">
        <button className="btn-primary text-xs" onClick={onClose}>
          確定 ({selected.length})
        </button>
      </div>
    </div>
  )
}

// ══════════════════════════════════════════════════════════════
// ConditionValueInput — 値入力（訪問地列なら PlacePicker 表示）
// ══════════════════════════════════════════════════════════════

interface ConditionValueInputProps {
  cond: SegmentCondition
  prefectures: PrefectureGroup[]
  onChange: (updates: Partial<SegmentCondition>) => void
}

function ConditionValueInput({ cond, prefectures, onChange }: ConditionValueInputProps) {
  const [pickerOpen, setPickerOpen] = useState(false)
  if (['is_null', 'not_null'].includes(cond.operator)) return null

  const isPlace  = isPlaceCol(cond.variable) && prefectures.length > 0
  const selected = isPlace ? toArray(cond.value) : []

  const handlePlaceChange = (names: string[]) =>
    onChange({ value: names, operator: names.length > 1 ? 'in' : 'contains' })

  if (isPlace) {
    return (
      <div className="flex-1 relative">
        {/* タグ表示エリア（クリックでピッカー開閉） */}
        <div
          className="input min-h-[34px] flex flex-wrap gap-1 items-center cursor-pointer"
          onClick={() => setPickerOpen(v => !v)}
        >
          {selected.length === 0 ? (
            <span className="text-gray-400 text-xs">🏙 地名を選択…</span>
          ) : (
            selected.map(name => (
              <span
                key={name}
                className="inline-flex items-center gap-0.5 bg-brand-100 text-brand-700 text-xs rounded px-1.5 py-0.5"
              >
                {name}
                <button
                  className="hover:text-red-500 leading-none"
                  onClick={e => { e.stopPropagation(); handlePlaceChange(selected.filter(n => n !== name)) }}
                >×</button>
              </span>
            ))
          )}
        </div>
        {pickerOpen && (
          <PlacePicker
            prefectures={prefectures}
            selected={selected}
            onChange={handlePlaceChange}
            onClose={() => setPickerOpen(false)}
          />
        )}
      </div>
    )
  }

  return (
    <input
      className="input flex-1 text-xs"
      placeholder="値"
      value={cond.value as string}
      onChange={e => onChange({ value: e.target.value })}
    />
  )
}

export default function Settings() {
  const [rules,       setRules]      = useState<SegmentRules>({ dmo_name: '', segments: [] })
  const [saving,      setSaving]     = useState(false)
  const [saved,       setSaved]      = useState(false)
  const [previewSql,  setPreview]    = useState<string | null>(null)
  const [columns,     setColumns]    = useState<string[]>([])
  const [prefectures, setPrefectures] = useState<PrefectureGroup[]>([])
  const datalistId = useId()
  const { setRules: storeSetRules } = useStore()

  useEffect(() => {
    api.getSettings().then(r => setRules(r)).catch(() => {})
    api.getColumns().then(c => setColumns(c.all ?? [])).catch(() => {})
    api.getPlaces().then(p => setPrefectures(p.prefectures)).catch(() => {})
  }, [])

  const save = async () => {
    setSaving(true); setSaved(false)
    try {
      await api.updateSettings(rules)
      storeSetRules(rules)
      setSaved(true)
      setTimeout(() => setSaved(false), 3000)
    } catch (err) {
      alert((err as Error).message)
    } finally {
      setSaving(false)
    }
  }

  const preview = async () => {
    await api.updateSettings(rules)
    const p = await api.previewSql()
    setPreview(p.sql)
  }

  // ── Segment helpers ────────────────────────────────────────

  const addSegment = () => setRules(r => ({ ...r, segments: [...r.segments, newSegment()] }))
  const removeSegment = (si: number) =>
    setRules(r => ({ ...r, segments: r.segments.filter((_, i) => i !== si) }))
  const updateSegment = (si: number, updates: Partial<Segment>) =>
    setRules(r => ({
      ...r,
      segments: r.segments.map((s, i) => i === si ? { ...s, ...updates } : s),
    }))
  const moveSegment = (si: number, dir: -1 | 1) => {
    const segs = [...rules.segments]
    const ni = si + dir
    if (ni < 0 || ni >= segs.length) return
    ;[segs[si], segs[ni]] = [segs[ni], segs[si]]
    setRules(r => ({ ...r, segments: segs }))
  }

  // ── Condition helpers ──────────────────────────────────────

  const addCondition = (si: number) =>
    updateSegment(si, { conditions: [...rules.segments[si].conditions, newCondition()] })
  const removeCondition = (si: number, ci: number) =>
    updateSegment(si, { conditions: rules.segments[si].conditions.filter((_, i) => i !== ci) })
  const updateCondition = (si: number, ci: number, updates: Partial<SegmentCondition>) =>
    updateSegment(si, {
      conditions: rules.segments[si].conditions.map((c, i) => i === ci ? { ...c, ...updates } : c),
    })

  return (
    <div className="p-6 max-w-5xl mx-auto space-y-6">
      {/* カラム名 datalist（全入力から共有） */}
      {columns.length > 0 && (
        <datalist id={datalistId}>
          {columns.map(col => <option key={col} value={col} />)}
        </datalist>
      )}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-gray-800">⚙️ セグメント設定</h1>
          <p className="text-sm text-gray-500 mt-1">訪問者のグループ分け条件を定義します。</p>
        </div>
        <div className="flex items-center gap-2">
          {columns.length > 0 ? (
            <span className="text-xs text-gray-400 bg-gray-100 px-2 py-1 rounded-full">
              📋 {columns.length} カラム利用可
            </span>
          ) : (
            <span className="text-xs text-amber-600 bg-amber-50 px-2 py-1 rounded-full">
              ⚠ CSV 未読込
            </span>
          )}
          {prefectures.length > 0 && (
            <span className="text-xs text-green-600 bg-green-50 px-2 py-1 rounded-full">
              🏙 {prefectures.reduce((s, p) => s + p.places.length, 0).toLocaleString()} 地名
            </span>
          )}
          <button
            onClick={() => {
              api.getColumns().then(c => setColumns(c.all ?? [])).catch(() => {})
              api.getPlaces().then(p => setPrefectures(p.prefectures)).catch(() => {})
            }}
            className="btn-secondary text-xs"
            title="カラム・地名一覧を再取得"
          >
            🔄 カラム更新
          </button>
          <button onClick={preview} className="btn-secondary text-xs">SQL プレビュー</button>
          <button onClick={save} disabled={saving} className="btn-primary text-xs">
            {saving ? '保存中…' : saved ? '✓ 保存済み' : '💾 保存'}
          </button>
        </div>
      </div>

      {/* DMO 名 */}
      <div className="card">
        <label className="label">DMO 名（ダッシュボードタイトル）</label>
        <input
          className="input max-w-sm"
          value={rules.dmo_name}
          onChange={e => setRules(r => ({ ...r, dmo_name: e.target.value }))}
        />
      </div>

      {/* セグメントリスト */}
      <div className="space-y-4">
        {rules.segments.map((seg, si) => (
          <div key={si} className="card border-l-4 border-brand-500">
            {/* セグメントヘッダー */}
            <div className="flex items-center gap-3 mb-4">
              <div className="flex-1">
                <label className="label">セグメント名</label>
                <input
                  className="input font-semibold"
                  value={seg.name}
                  onChange={e => updateSegment(si, { name: e.target.value })}
                />
              </div>
              <div>
                <label className="label">論理結合</label>
                <select
                  className="select w-24"
                  value={seg.logic}
                  onChange={e => updateSegment(si, { logic: e.target.value as 'AND' | 'OR' })}
                >
                  <option value="AND">AND</option>
                  <option value="OR">OR</option>
                </select>
              </div>
              <div className="flex gap-1 mt-5">
                <button onClick={() => moveSegment(si, -1)} className="btn-secondary text-xs px-2">↑</button>
                <button onClick={() => moveSegment(si, +1)} className="btn-secondary text-xs px-2">↓</button>
                <button onClick={() => removeSegment(si)} className="btn-danger text-xs px-2">✕</button>
              </div>
            </div>

            {/* 条件リスト */}
            <div className="space-y-2">
              {seg.conditions.map((cond, ci) => (
                <div key={ci} className="flex items-start gap-2">
                  {ci > 0 && (
                    <span className="text-xs font-bold text-brand-500 w-8 flex-shrink-0 pt-2">
                      {seg.logic}
                    </span>
                  )}
                  {ci === 0 && <span className="w-8 flex-shrink-0" />}

                  {/* 変数 — カラム名コンボボックス */}
                  <div className="w-36 flex-shrink-0">
                    <input
                      list={datalistId}
                      className="input w-full text-xs font-mono"
                      placeholder="変数名 (例:D1_1)"
                      value={cond.variable}
                      onChange={e => updateCondition(si, ci, { variable: e.target.value })}
                    />
                    {isPlaceCol(cond.variable) && prefectures.length > 0 && (
                      <p className="text-xs text-brand-500 mt-0.5 pl-0.5">🏙 地名ピッカー有効</p>
                    )}
                  </div>

                  {/* 演算子 */}
                  <select
                    className="select w-36 flex-shrink-0 text-xs"
                    value={cond.operator}
                    onChange={e => updateCondition(si, ci, { operator: e.target.value })}
                  >
                    {OPERATORS.map(op => (
                      <option key={op.value} value={op.value}>{op.label}</option>
                    ))}
                  </select>

                  {/* 値（訪問地列は PlacePicker、それ以外はテキスト入力） */}
                  <ConditionValueInput
                    cond={cond}
                    prefectures={prefectures}
                    onChange={updates => updateCondition(si, ci, updates)}
                  />

                  <button
                    onClick={() => removeCondition(si, ci)}
                    className="text-gray-400 hover:text-red-500 text-xs flex-shrink-0 px-1 pt-2"
                  >✕</button>
                </div>
              ))}
            </div>

            <button
              onClick={() => addCondition(si)}
              className="mt-3 text-xs text-brand-600 hover:underline"
            >
              ＋ 条件を追加
            </button>
          </div>
        ))}
      </div>

      <button onClick={addSegment} className="btn-secondary text-sm w-full border-dashed border-2 border-gray-300 py-3">
        ＋ セグメントを追加
      </button>

      {/* SQL プレビュー */}
      {previewSql && (
        <div className="card">
          <div className="flex items-center justify-between mb-2">
            <h3 className="text-sm font-semibold text-gray-700">🔍 生成 SQL（CASE WHEN）</h3>
            <button onClick={() => setPreview(null)} className="text-xs text-gray-400">閉じる</button>
          </div>
          <pre className="text-xs bg-gray-900 text-green-300 p-4 rounded-lg overflow-x-auto whitespace-pre-wrap">
            {previewSql}
          </pre>
        </div>
      )}
    </div>
  )
}
