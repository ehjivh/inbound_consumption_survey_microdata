import { formatSettingsSummary } from '../format'
import type { AggregateSettingsInput } from '../types'

type Props = {
  settings: AggregateSettingsInput
  onOpenSettings: () => void
  note?: string
}

/** 各結果画面の冒頭に現在の集計設定（閾値・挙動）を共通表示するバー。 */
export default function SettingsBar({ settings, onOpenSettings, note }: Props) {
  return (
    <div
      className="notice-box"
      style={{
        marginTop: 8,
        marginBottom: 10,
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 8,
      }}
    >
      <div>
        <strong>現在の集計設定:</strong> {formatSettingsSummary(settings)}
        {note && <span className="meta-note">（{note}）</span>}
      </div>
      <button type="button" className="btn-ghost" onClick={onOpenSettings}>
        設定を変更
      </button>
    </div>
  )
}
