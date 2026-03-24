import type { PersonaSampleRecord } from '@/api/client'

interface Props {
  records: PersonaSampleRecord[]
  loading?: boolean
}

const EXPENDITURE_LABELS: Record<string, string> = {
  F_a: '宿泊費',
  F_b: '飲食費',
  F_c: '交通費',
  F_d: '娯楽等サービス費',
  F_e: '買物代',
  F_f: 'その他',
}

function expenditureLabel(key: string): string {
  return EXPENDITURE_LABELS[key] ?? key
}

function yen(v: number): string {
  return `¥${Math.round(v).toLocaleString('ja-JP')}`
}

export default function PersonaCardView({ records, loading }: Props) {
  if (loading) {
    return <p className="text-sm text-gray-400 p-4">個票サンプルを読み込み中…</p>
  }

  if (!records.length) {
    return <p className="text-sm text-gray-400 p-4">該当セグメントの個票サンプルがありません</p>
  }

  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
      {records.map((r, i) => {
        const sortedSpend = Object.entries(r.expenditures)
          .filter(([, v]) => Number.isFinite(v) && v > 0)
          .sort((a, b) => b[1] - a[1])

        return (
          <article
            key={`${i}-${r.nationality ?? 'unknown'}`}
            className="rounded-2xl border border-slate-200 bg-white/80 backdrop-blur-sm shadow-sm"
          >
            <header className="px-4 py-3 border-b border-slate-100 bg-gradient-to-r from-sky-50 to-cyan-50 rounded-t-2xl">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-slate-800">旅行者ペルソナ #{i + 1}</h3>
                <span className="text-[11px] px-2 py-0.5 rounded-full bg-white text-slate-600 border border-slate-200">
                  {r.nationality ?? '国籍不明'}
                </span>
              </div>
              <p className="text-xs text-slate-600 mt-1">
                年齢層: {r.age_group ?? '不明'} ・ 来訪回数: {r.visit_count ?? '不明'}
              </p>
            </header>

            <div className="p-4 space-y-4">
              <section>
                <h4 className="text-xs font-semibold text-slate-700 mb-2">実際の消費レシート</h4>
                {sortedSpend.length > 0 ? (
                  <ul className="space-y-1.5">
                    {sortedSpend.map(([k, v]) => (
                      <li
                        key={k}
                        className="flex items-center justify-between text-xs bg-slate-50 rounded-lg px-2.5 py-1.5 border border-slate-100"
                      >
                        <span className="text-slate-600">{expenditureLabel(k)}</span>
                        <span className="font-semibold text-slate-800">{yen(v)}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-slate-400">費目データなし</p>
                )}
              </section>

              <section>
                <h4 className="text-xs font-semibold text-slate-700 mb-2">訪問地タイムライン</h4>
                {r.route.length > 0 ? (
                  <ol className="space-y-1.5">
                    {r.route.map((place, idx) => (
                      <li key={`${place}-${idx}`} className="flex items-start gap-2 text-xs">
                        <span className="mt-0.5 w-5 h-5 rounded-full bg-cyan-600 text-white flex items-center justify-center text-[10px] font-semibold">
                          {idx + 1}
                        </span>
                        <span className="text-slate-700 leading-5">{place}</span>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="text-xs text-slate-400">ルートデータなし</p>
                )}
              </section>
            </div>
          </article>
        )
      })}
    </div>
  )
}
