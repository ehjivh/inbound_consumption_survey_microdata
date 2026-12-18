#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use rand::rngs::OsRng;
use rand::RngCore;
use serde::Serialize;
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;
use tauri_plugin_updater::UpdaterExt;

const SIDECAR_BIN_NAME: &str = "binaries/inbound-sidecar";
const SIDECAR_READY_TIMEOUT: Duration = Duration::from_secs(15);
const SIDECAR_POLL_INTERVAL: Duration = Duration::from_millis(100);

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct ApiConfig {
    base_url: String,
    token: String,
    data_dir: String,
}

#[derive(Default)]
struct SidecarState {
    child: Mutex<Option<CommandChild>>,
}

impl SidecarState {
    fn set_child(&self, child: CommandChild) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(prev) = guard.take() {
                let _ = prev.kill();
            }
            *guard = Some(child);
        }
    }

    fn shutdown(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(child) = guard.take() {
                let _ = child.kill();
            }
        }
    }
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct UpdateCheckResult {
    available: bool,
    current_version: String,
    version: Option<String>,
    body: Option<String>,
    date: Option<String>,
}

/// 127.0.0.1 の空きポートを確保して番号を返す。
fn allocate_loopback_port() -> Result<u16, String> {
    let listener = TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("ローカル空きポートの確保に失敗しました: {e}"))?;
    let port = listener
        .local_addr()
        .map_err(|e| format!("ローカルポート番号の取得に失敗しました: {e}"))?
        .port();
    drop(listener);
    Ok(port)
}

/// 起動ごとに OS の暗号論的乱数生成器から 256-bit (64文字hex) の API トークンを生成する。
fn generate_api_token() -> String {
    let mut bytes = [0u8; 32];
    OsRng.fill_bytes(&mut bytes);
    let mut hex = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{b:02x}");
    }
    hex
}

/// 利用者データフォルダをアプリ本体の外に解決する（更新時にデータを保持するため）。
fn resolve_user_data_dir(app: &AppHandle) -> Result<PathBuf, String> {
    if let Ok(override_dir) = std::env::var("INBOUND_DATA_DIR") {
        let trimmed = override_dir.trim();
        if !trimmed.is_empty() {
            let path = PathBuf::from(trimmed);
            std::fs::create_dir_all(&path)
                .map_err(|e| format!("データフォルダの作成に失敗しました ({}): {e}", path.display()))?;
            return Ok(path);
        }
    }

    let base_dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("利用者データフォルダの取得に失敗しました: {e}"))?;
    let data_dir = base_dir.join("data_local");
    std::fs::create_dir_all(&data_dir)
        .map_err(|e| format!("データフォルダの作成に失敗しました ({}): {e}", data_dir.display()))?;
    Ok(data_dir)
}

/// サイドカーが 127.0.0.1:<port> で待受開始するまで短時間待機する。
fn wait_for_sidecar_ready(port: u16, timeout: Duration) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_ok() {
            return true;
        }
        std::thread::sleep(SIDECAR_POLL_INTERVAL);
    }
    false
}

fn spawn_python_sidecar(
    app: &AppHandle,
    port: u16,
    token: &str,
    data_dir: &PathBuf,
) -> Result<CommandChild, String> {
    let data_dir_str = data_dir.to_string_lossy().to_string();
    let command = app
        .shell()
        .sidecar(SIDECAR_BIN_NAME)
        .map_err(|e| format!("サイドカー定義の解決に失敗しました: {e}"))?
        .args([
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
            "--data-dir",
            &data_dir_str,
        ])
        // トークンはコマンドライン引数ではなく環境変数で渡す（プロセス一覧からの漏洩防止）
        .env("INBOUND_API_TOKEN", token)
        .env("INBOUND_DATA_DIR", &data_dir_str);

    let (mut rx, child) = command
        .spawn()
        .map_err(|e| format!("Pythonサイドカーの起動に失敗しました: {e}"))?;

    // パイプ詰まり防止のため標準出力・標準エラーをバックグラウンドでドレインする
    tauri::async_runtime::spawn(async move {
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stderr(line) => {
                    let msg = String::from_utf8_lossy(&line);
                    eprintln!("[sidecar] {}", msg.trim_end());
                }
                CommandEvent::Error(err) => {
                    eprintln!("[sidecar:error] {err}");
                }
                CommandEvent::Terminated(payload) => {
                    eprintln!(
                        "[sidecar:terminated] code={:?} signal={:?}",
                        payload.code, payload.signal
                    );
                    break;
                }
                _ => {}
            }
        }
    });

    Ok(child)
}

#[tauri::command]
fn get_api_config(state: tauri::State<'_, ApiConfig>) -> ApiConfig {
    state.inner().clone()
}

#[tauri::command]
async fn check_for_updates(app: AppHandle) -> Result<UpdateCheckResult, String> {
    let updater = app
        .updater()
        .map_err(|e| format!("アップデーターの初期化に失敗しました: {e}"))?;
    match updater
        .check()
        .await
        .map_err(|e| format!("更新の確認に失敗しました: {e}"))?
    {
        Some(update) => Ok(UpdateCheckResult {
            available: true,
            current_version: update.current_version.clone(),
            version: Some(update.version.clone()),
            body: update.body.clone(),
            date: update.date.map(|d| d.to_string()),
        }),
        None => Ok(UpdateCheckResult {
            available: false,
            current_version: app.package_info().version.to_string(),
            version: None,
            body: None,
            date: None,
        }),
    }
}

#[tauri::command]
async fn install_update(app: AppHandle) -> Result<bool, String> {
    let updater = app
        .updater()
        .map_err(|e| format!("アップデーターの初期化に失敗しました: {e}"))?;
    let Some(update) = updater
        .check()
        .await
        .map_err(|e| format!("更新の確認に失敗しました: {e}"))?
    else {
        return Ok(false);
    };

    update
        .download_and_install(|_, _| {}, || {})
        .await
        .map_err(|e| format!("更新のダウンロードまたは適用に失敗しました: {e}"))?;
    Ok(true)
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(SidecarState::default())
        .invoke_handler(tauri::generate_handler![
            get_api_config,
            check_for_updates,
            install_update
        ])
        .setup(|app| {
            let handle = app.handle();
            let data_dir = resolve_user_data_dir(handle)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
            let data_dir_str = data_dir.to_string_lossy().to_string();

            // 開発時に外部 uvicorn を使う場合（INBOUND_EXTERNAL_BACKEND=1）はサイドカー起動を省略できる
            let use_external_backend = cfg!(debug_assertions)
                && std::env::var("INBOUND_EXTERNAL_BACKEND").is_ok();

            let api_config = if use_external_backend {
                let base_url = std::env::var("INBOUND_DEV_BACKEND_URL")
                    .unwrap_or_else(|_| "http://127.0.0.1:8000".to_string());
                let token = std::env::var("INBOUND_API_TOKEN").unwrap_or_default();
                ApiConfig {
                    base_url,
                    token,
                    data_dir: data_dir_str,
                }
            } else {
                let port = allocate_loopback_port()
                    .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
                let token = generate_api_token();
                let child = spawn_python_sidecar(handle, port, &token, &data_dir)
                    .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
                app.state::<SidecarState>().set_child(child);

                if !wait_for_sidecar_ready(port, SIDECAR_READY_TIMEOUT) {
                    eprintln!(
                        "[sidecar] ポート {port} の待受確認がタイムアウトしました（バックグラウンドで起動継続）"
                    );
                }

                ApiConfig {
                    base_url: format!("http://127.0.0.1:{port}"),
                    token,
                    data_dir: data_dir_str,
                }
            };

            app.manage(api_config.clone());

            let serialized_cfg = serde_json::to_string(&api_config)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
            let init_script = format!(
                "window.__INBOUND_API__ = Object.freeze({serialized_cfg});"
            );

            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("インバウンド消費動向調査 個票分析アプリ")
                .inner_size(1280.0, 840.0)
                .min_inner_size(960.0, 640.0)
                .initialization_script(&init_script)
                .build()?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::Destroyed = event {
                window.app_handle().state::<SidecarState>().shutdown();
            }
        })
        .build(tauri::generate_context!())
        .expect("Tauri アプリケーションの初期化に失敗しました");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            app_handle.state::<SidecarState>().shutdown();
        }
    });
}
