/**
 * components/Sidebar.tsx
 * 左サイドバー：ナビゲーション & フィルタ
 */

import { Link, useLocation } from 'react-router-dom'
import { useEffect } from 'react'
import { api } from '@/api/client'
import { useStore } from '@/store/useStore'

const NAV = [
  { to: '/',         label: '📊 ダッシュボード' },
  { to: '/overview', label: '🌏 全国マクロ/辞書' },
  { to: '/upload',   label: '📤 データアップロード' },
  { to: '/settings', label: '⚙️ セグメント設定' },
]

const FILTER_LABELS: Record<string, string> = {
  survey_year:    '調査年',
  survey_quarter: '四半期',
  nationality:    '国籍・地域',
  visit_count:    '来訪回数',
  purpose:        '主な目的',
}

export default function Sidebar() {
  const { pathname } = useLocation()
  const { filters, filterOptions, setFilter, resetFilters, setFilterOptions, dmoName } = useStore()

  useEffect(() => {
    if (!filterOptions) {
      api.getFilters()
        .then(setFilterOptions)
        .catch(() => {/* ignore – data not yet uploaded */})
    }
  }, [filterOptions, setFilterOptions])

  return (
    <aside className="w-60 min-h-screen bg-brand-900 text-white flex flex-col">
      {/* ロゴ */}
      <div className="p-5 border-b border-brand-700">
        <div className="text-xs text-brand-100 font-semibold uppercase tracking-widest mb-1">インバウンド消費動向</div>
        <div className="text-sm font-bold leading-tight text-white">{dmoName}</div>
      </div>

      {/* ナビゲーション */}
      <nav className="mt-4 px-3 space-y-1">
        {NAV.map(n => (
          <Link
            key={n.to}
            to={n.to}
            className={`flex items-center gap-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
              pathname === n.to
                ? 'bg-brand-600 text-white'
                : 'text-brand-100 hover:bg-brand-700'
            }`}
          >
            {n.label}
          </Link>
        ))}
      </nav>

      {/* フィルタ */}
      {pathname === '/' && filterOptions && (
        <div className="mt-6 px-4 flex-1 overflow-y-auto">
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs font-semibold text-brand-200 uppercase tracking-widest">フィルタ</span>
            <button
              onClick={resetFilters}
              className="text-xs text-brand-300 hover:text-white"
            >リセット</button>
          </div>

          {(Object.keys(FILTER_LABELS) as (keyof typeof filters)[]).map(key => {
            const opts = filterOptions[key as keyof typeof filterOptions] as string[]
            if (!opts || opts.length === 0) return null
            return (
              <div key={key} className="mb-4">
                <label className="text-xs text-brand-300 block mb-1">{FILTER_LABELS[key]}</label>
                <select
                  multiple
                  size={Math.min(opts.length, 5)}
                  value={filters[key]}
                  onChange={e => {
                    const sel = Array.from(e.target.selectedOptions).map(o => o.value)
                    setFilter(key, sel)
                  }}
                  className="w-full bg-white border border-brand-400 rounded text-xs text-gray-900 p-1
                             [&>option]:py-0.5 [&>option:checked]:bg-brand-100 [&>option:checked]:text-brand-800
                             focus:outline-none focus:ring-1 focus:ring-brand-400"
                >
                  {opts.map(o => <option key={o} value={o}>{o}</option>)}
                </select>
              </div>
            )
          })}
        </div>
      )}

      <div className="p-4 text-xs text-brand-400 mt-auto border-t border-brand-700">
        © 観光庁 インバウンド消費動向調査
      </div>
    </aside>
  )
}
