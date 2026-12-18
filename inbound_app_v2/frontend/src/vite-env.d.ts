/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
  readonly VITE_API_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

interface InboundApiConfig {
  baseUrl: string
  token?: string
  dataDir?: string
}

interface TauriUpdateCheckResult {
  available: boolean
  currentVersion: string
  version?: string | null
  body?: string | null
  date?: string | null
}

interface Window {
  __INBOUND_API__?: InboundApiConfig
  __TAURI__?: {
    core?: {
      invoke: <T = unknown>(cmd: string, args?: Record<string, unknown>) => Promise<T>
    }
    dialog?: {
      open: (options?: Record<string, unknown>) => Promise<string | string[] | null>
    }
  }
  __TAURI_INTERNALS__?: unknown
}
