/**
 * electron/main.js
 * Electron メインプロセス
 * - FastAPI バックエンド（backend_server.exe / uvicorn）を子プロセスとして起動
 * - フロントエンド（./frontend/dist）を BrowserWindow で表示
 */

const {
	app,
	BrowserWindow,
	ipcMain,
	dialog
} = require('electron')
const path = require('path')
const {
	spawn
} = require('child_process')
const {
	execSync
} = require('child_process')
const http = require('http')
const fs = require('fs')

const API_PORT = 8000
const API_URL = `http://127.0.0.1:${API_PORT}`
const HEALTH_URL = `${API_URL}/api/health`

let mainWindow = null
let backendProc = null

function isRosettaTranslatedProcess() {
	if (process.platform !== 'darwin') return false
	try {
		return execSync('sysctl -in sysctl.proc_translated', {
			stdio: ['ignore', 'pipe', 'ignore'],
			encoding: 'utf8',
		}).trim() === '1'
	} catch {
		return false
	}
}

// macOS で Rosetta 変換実行時に V8 のクラッシュを回避するため、JIT を抑制する
if (isRosettaTranslatedProcess()) {
	app.commandLine.appendSwitch('js-flags', '--jitless')
	app.disableHardwareAcceleration()
	console.warn('[electron] Running under Rosetta translation. Enabled --jitless for stability.')
}

// ── バックエンドを起動 ────────────────────────────────────────

function startBackend() {
	const isDev = !app.isPackaged

	let backendCmd, backendArgs, backendCwd

	if (isDev) {
		// 開発時: uvicorn を直接起動
		backendCwd = path.join(__dirname, '..', 'backend')
		backendCmd = process.platform === 'win32' ? 'uvicorn' : 'uvicorn'
		backendArgs = ['main:app', '--host', '127.0.0.1', '--port', String(API_PORT)]
	} else {
		// 本番時: PyInstaller でビルドした backend_server を起動
		const backendName = process.platform === 'win32' ? 'backend_server.exe' : 'backend_server'
		backendCmd = path.join(process.resourcesPath, 'backend', backendName)
		backendArgs = []
		backendCwd = path.join(process.resourcesPath, 'backend')
	}

	console.log('[electron] Starting backend:', backendCmd, backendArgs.join(' '))

	backendProc = spawn(backendCmd, backendArgs, {
		cwd: backendCwd,
		stdio: 'pipe',
		env: {
			...process.env,
			PYTHONUNBUFFERED: '1'
		},
	})

	backendProc.stdout.on('data', d => console.log('[backend]', d.toString().trim()))
	backendProc.stderr.on('data', d => console.error('[backend]', d.toString().trim()))
	backendProc.on('exit', code => console.log('[backend] exited with code', code))
}

// ── バックエンドが応答するまで待機（ポーリング） ─────────────

function waitForBackend(maxRetries = 30, intervalMs = 1000) {
	return new Promise((resolve, reject) => {
		let retries = 0
		const check = () => {
			http.get(HEALTH_URL, res => {
				if (res.statusCode === 200) return resolve(true)
				retry()
			}).on('error', retry)
		}
		const retry = () => {
			retries++
			if (retries >= maxRetries) return reject(new Error('バックエンドの起動がタイムアウトしました'))
			setTimeout(check, intervalMs)
		}
		check()
	})
}

// ── BrowserWindow を作成 ───────────────────────────────────────

function createWindow() {
	mainWindow = new BrowserWindow({
		width: 1400,
		height: 900,
		minWidth: 900,
		minHeight: 600,
		title: 'インバウンド消費動向 可視化システム',
		webPreferences: {
			contextIsolation: true,
			preload: path.join(__dirname, 'preload.js'),
		},
		show: false,
	})

	const isDev = !app.isPackaged
	if (isDev) {
		// 開発時: Vite dev server
		mainWindow.loadURL('http://localhost:5173')
		mainWindow.webContents.openDevTools({
			mode: 'detach'
		})
	} else {
		// 本番時: ビルド済み dist
		mainWindow.loadFile(path.join(__dirname, '..', 'frontend', 'dist', 'index.html'))
	}

	mainWindow.once('ready-to-show', () => mainWindow.show())
	mainWindow.on('closed', () => {
		mainWindow = null
	})
}

// ── app ライフサイクル ─────────────────────────────────────────

app.whenReady().then(async () => {
	startBackend()
	try {
		await waitForBackend()
		createWindow()
	} catch (err) {
		dialog.showErrorBox('起動エラー', `バックエンドの起動に失敗しました:\n${err.message}`)
		app.quit()
	}
})

app.on('window-all-closed', () => {
	if (backendProc) {
		backendProc.kill();
		backendProc = null
	}
	if (process.platform !== 'darwin') app.quit()
})

app.on('activate', () => {
	if (BrowserWindow.getAllWindows().length === 0) createWindow()
})

// ── IPC ──────────────────────────────────────────────────────

ipcMain.handle('get-api-url', () => API_URL)