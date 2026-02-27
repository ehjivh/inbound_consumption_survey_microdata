/**
 * store/useStore.ts
 * グローバル状態管理（Zustand）
 */

import { create } from 'zustand'
import type { FilterOptions, SegmentRules } from '@/api/client'

interface FilterState {
  survey_year: string[]
  survey_quarter: string[]
  nationality: string[]
  visit_count: string[]
  purpose: string[]
}

interface AppStore {
  // フィルタ状態
  filters: FilterState
  setFilter: (key: keyof FilterState, vals: string[]) => void
  resetFilters: () => void

  // フィルタ選択肢（バックエンドから取得）
  filterOptions: FilterOptions | null
  setFilterOptions: (opts: FilterOptions) => void

  // セグメントルール
  rules: SegmentRules | null
  setRules: (r: SegmentRules) => void

  // DMO 名
  dmoName: string

  // 共通エラー
  globalError: string | null
  setGlobalError: (msg: string | null) => void
}

const defaultFilters: FilterState = {
  survey_year: [],
  survey_quarter: [],
  nationality: [],
  visit_count: [],
  purpose: [],
}

export const useStore = create<AppStore>((set) => ({
  filters: defaultFilters,
  setFilter: (key, vals) =>
    set((s) => ({ filters: { ...s.filters, [key]: vals } })),
  resetFilters: () => set({ filters: defaultFilters }),

  filterOptions: null,
  setFilterOptions: (opts) => set({ filterOptions: opts }),

  rules: null,
  setRules: (r) => set({ rules: r, dmoName: r.dmo_name }),

  dmoName: 'インバウンド消費動向ダッシュボード',

  globalError: null,
  setGlobalError: (msg) => set({ globalError: msg }),
}))
