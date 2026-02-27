/**
 * electron/preload.js
 * コンテキストブリッジ：レンダラーへ安全な API を公開する
 */

const {
	contextBridge,
	ipcRenderer
} = require('electron')

contextBridge.exposeInMainWorld('electronAPI', {
	getApiUrl: () => ipcRenderer.invoke('get-api-url'),
})