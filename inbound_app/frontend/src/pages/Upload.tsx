/**
 * pages/Upload.tsx
 * CSV データアップロード画面
 */

import { useState, useRef, DragEvent } from 'react'
import { api, type UploadStatusResponse, type UploadHistoryEntry } from '@/api/client'

interface UploadResult {
  status: string
  survey_type: string
  survey_year: string
  survey_quarter: string
  rows_added: number
  parquet_path: string
}

interface DuplicateResult {
  status: 'duplicate'
  message: string
}

interface FileItem {
  file: File
  surveyYear: string
  surveyQuarter: string
  surveyType: string
  result?: UploadResult
  duplicate?: DuplicateResult
  error?: string
  uploading?: boolean
}

export default function Upload() {
  const [items, setItems]     = useState<FileItem[]>([])
  const [isDrag, setIsDrag]   = useState(false)
  const inputRef              = useRef<HTMLInputElement>(null)

  const addFiles = (files: File[]) => {
    const csvFiles = files.filter(f => f.name.endsWith('.csv'))
    setItems(prev => [
      ...prev,
      ...csvFiles.map(f => ({
        file: f,
        surveyYear:    '',
        surveyQuarter: '',
        surveyType:    '',
      })),
    ])
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault(); setIsDrag(false)
    addFiles(Array.from(e.dataTransfer.files))
  }

  const onUpload = async (idx: number) => {
    const item = items[idx]
    setItems(prev => prev.map((it, i) => i === idx ? { ...it, uploading: true, error: undefined, duplicate: undefined } : it))
    try {
      const res = await api.uploadCsv(
        item.file,
        item.surveyYear   || undefined,
        item.surveyQuarter || undefined,
        item.surveyType   || undefined,
      ) as UploadResult | DuplicateResult

      if (res.status === 'duplicate') {
        setItems(prev => prev.map((it, i) => i === idx ? { ...it, duplicate: res as DuplicateResult, uploading: false } : it))
      } else {
        setItems(prev => prev.map((it, i) => i === idx ? { ...it, result: res as UploadResult, uploading: false } : it))
      }
    } catch (err) {
      setItems(prev => prev.map((it, i) => i === idx ? { ...it, error: (err as Error).message, uploading: false } : it))
    }
  }

  const remove = (idx: number) => setItems(prev => prev.filter((_, i) => i !== idx))

  const updateMeta = (idx: number, key: string, val: string) =>
    setItems(prev => prev.map((it, i) => i === idx ? { ...it, [key]: val } : it))

  return (
    <div className="p-6 max-w-4xl mx-auto space-y-6">
      <div>
        <h1 className="text-xl font-bold text-gray-800">📤 データアップロード</h1>
        <p className="text-sm text-gray-500 mt-1">A1全国調査・B1地域調査・B2クルーズ調査の CSV を追加します。</p>
      </div>

      {/* ドロップゾーン */}
      <div
        onDragOver={e => { e.preventDefault(); setIsDrag(true) }}
        onDragLeave={() => setIsDrag(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        className={`border-3 border-dashed rounded-xl p-12 text-center cursor-pointer transition-colors
          ${isDrag ? 'border-brand-500 bg-brand-50' : 'border-gray-300 hover:border-brand-400 hover:bg-gray-50'}`}
      >
        <div className="text-4xl mb-3">📂</div>
        <p className="text-gray-600 font-medium">CSV ファイルをドラッグ＆ドロップ</p>
        <p className="text-xs text-gray-400 mt-1">または クリックして選択</p>
        <input
          ref={inputRef}
          type="file"
          accept=".csv"
          multiple
          className="hidden"
          onChange={e => addFiles(Array.from(e.target.files ?? []))}
        />
      </div>

      {/* ファイルリスト */}
      {items.length > 0 && (
        <div className="space-y-3">
          {items.map((item, idx) => (
            <div key={idx} className="card">
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1 min-w-0">
                  <div className="font-medium text-sm text-gray-800 truncate">{item.file.name}</div>
                  <div className="text-xs text-gray-400">{(item.file.size / 1024).toFixed(1)} KB</div>
                </div>
                <button onClick={() => remove(idx)} className="text-gray-400 hover:text-red-500 text-sm">✕</button>
              </div>

              {/* メタデータ入力 */}
              <div className="grid grid-cols-3 gap-3 mt-3">
                <div>
                  <label className="label">調査年</label>
                  <input className="input" placeholder="例: 2024" value={item.surveyYear}
                    onChange={e => updateMeta(idx, 'surveyYear', e.target.value)} />
                </div>
                <div>
                  <label className="label">四半期</label>
                  <select className="select" value={item.surveyQuarter}
                    onChange={e => updateMeta(idx, 'surveyQuarter', e.target.value)}>
                    <option value="">自動検出</option>
                    <option value="1">Q1（1〜3月）</option>
                    <option value="2">Q2（4〜6月）</option>
                    <option value="3">Q3（7〜9月）</option>
                    <option value="4">Q4（10〜12月）</option>
                  </select>
                </div>
                <div>
                  <label className="label">調査種別</label>
                  <select className="select" value={item.surveyType}
                    onChange={e => updateMeta(idx, 'surveyType', e.target.value)}>
                    <option value="">自動検出</option>
                    <option value="A1">A1 全国調査</option>
                    <option value="B1">B1 地域調査</option>
                    <option value="B2">B2 クルーズ調査</option>
                  </select>
                </div>
              </div>

              {/* アップロードボタン & 結果 */}
              <div className="mt-3 flex items-center gap-3">
                <button
                  onClick={() => onUpload(idx)}
                  disabled={!!item.result || !!item.duplicate || item.uploading}
                  className={`btn-primary text-xs ${(item.result || item.duplicate) ? 'opacity-50 cursor-default' : ''}`}
                >
                  {item.uploading ? '処理中…' : item.result ? '完了 ✓' : item.duplicate ? '重複 ⚠' : 'アップロード'}
                </button>
                {item.result && (
                  <span className="text-xs text-green-600">
                    {item.result.survey_type} | {item.result.survey_year}-Q{item.result.survey_quarter} |
                    {' '}{item.result.rows_added.toLocaleString()} 行追加
                  </span>
                )}
                {item.duplicate && (
                  <span className="text-xs text-amber-600 bg-amber-50 border border-amber-200 rounded px-2 py-0.5">
                    ⚠ {item.duplicate.message}
                  </span>
                )}
                {item.error && <span className="text-xs text-red-600">⚠ {item.error}</span>}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 既存データ状況 */}
      <UploadStatusPanel />
    </div>
  )
}

function UploadStatusPanel() {
  const [status, setStatus] = useState<UploadStatusResponse | null>(null)

  const load = () => api.uploadStatus().then(s => setStatus(s)).catch(() => {})

  return (
    <div className="space-y-4">
      {/* Parquet ファイル状況 */}
      <div className="card">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-gray-700">📁 保存済みデータ</h3>
          <button onClick={load} className="btn-secondary text-xs">更新</button>
        </div>
        {status ? (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-gray-500 border-b">
                <th className="pb-2">種別</th>
                <th className="pb-2">行数</th>
                <th className="pb-2">期間</th>
                <th className="pb-2">状態</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(status.parquet).map(([key, s]) => (
                <tr key={key} className="border-b last:border-0">
                  <td className="py-2 font-medium">{key}</td>
                  <td>{s.exists ? (s.rows?.toLocaleString() ?? '—') : '—'}</td>
                  <td>{s.exists && s.min_year ? `${s.min_year} 〜 ${s.max_year}` : '—'}</td>
                  <td>
                    <span className={`badge ${s.exists ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'}`}>
                      {s.exists ? '✓ 利用可' : '未登録'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <button onClick={load} className="text-xs text-brand-600 hover:underline">状況を確認する</button>
        )}
      </div>

      {/* アップロード履歴 */}
      {status && status.history.length > 0 && (
        <div className="card">
          <h3 className="text-sm font-semibold text-gray-700 mb-3">🕑 アップロード履歴</h3>
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b">
                <th className="pb-2">ファイル名</th>
                <th className="pb-2">種別</th>
                <th className="pb-2">期間</th>
                <th className="pb-2">行数</th>
                <th className="pb-2">日時</th>
              </tr>
            </thead>
            <tbody>
              {status.history.map((h: UploadHistoryEntry) => (
                <tr key={h.hash} className="border-b last:border-0">
                  <td className="py-1.5 font-mono truncate max-w-48">{h.filename}</td>
                  <td>{h.survey_type}</td>
                  <td>{h.survey_year}-Q{h.survey_quarter}</td>
                  <td>{h.rows.toLocaleString()}</td>
                  <td className="text-gray-400">{h.uploaded_at.replace('T', ' ').slice(0, 16)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
