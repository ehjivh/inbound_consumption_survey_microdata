/**
 * App.tsx
 * ルーティングとレイアウト
 */

import { Routes, Route } from 'react-router-dom'
import { useEffect } from 'react'
import Sidebar from '@/components/Sidebar'
import Dashboard from '@/pages/Dashboard'
import Upload from '@/pages/Upload'
import Settings from '@/pages/Settings'
import DataOverview from '@/pages/DataOverview'
import { useStore } from '@/store/useStore'
import { api } from '@/api/client'

export default function App() {
  const { setRules, setGlobalError, globalError } = useStore()

  useEffect(() => {
    api.getSettings()
      .then(setRules)
      .catch(() => {/* server not yet ready */})
  }, [setRules])

  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <main className="flex-1 overflow-auto bg-gray-50">
        {globalError && (
          <div className="bg-red-50 border-b border-red-200 px-5 py-3 text-sm text-red-700 flex justify-between">
            <span>⚠ {globalError}</span>
            <button onClick={() => setGlobalError(null)} className="ml-4 text-red-400 hover:text-red-600">✕</button>
          </div>
        )}
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/overview" element={<DataOverview />} />
          <Route path="/upload" element={<Upload />} />
          <Route path="/settings" element={<Settings />} />
        </Routes>
      </main>
    </div>
  )
}
