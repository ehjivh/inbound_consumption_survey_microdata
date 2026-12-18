import { Component, type ErrorInfo, type ReactNode } from 'react'
import { SOURCE_CREDIT } from '../format'

type Props = {
  children: ReactNode
}

type State = {
  hasError: boolean
  message: string
}

/** 画面描画中の予期せぬ例外で白画面になるのを防ぐ簡易 ErrorBoundary。 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, message: '' }

  static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      message: error?.message || '画面の表示中に予期しないエラーが発生しました。',
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 開発時の原因追跡用ログ
    console.error('UI rendering error:', error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <section className="panel" role="alert">
          <h2 className="panel-title">表示エラーが発生しました</h2>
          <p className="message error">{this.state.message}</p>
          <p className="meta-note">
            再試行するか、別のタブ・条件を選び直してください。改善しない場合はページを再読み込みしてください。
          </p>
          <div className="action-row">
            <button
              className="btn-primary"
              onClick={() => this.setState({ hasError: false, message: '' })}
            >
              再表示を試す
            </button>
            <button
              className="btn-ghost"
              onClick={() => window.location.reload()}
            >
              ページを再読み込み
            </button>
          </div>
          <p className="meta-note" style={{ marginTop: 12 }}>{SOURCE_CREDIT}</p>
        </section>
      )
    }
    return this.props.children
  }
}
