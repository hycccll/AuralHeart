//! 聆心桌面壳：Tauri 窗口 + Python sidecar 生命周期。

pub mod sidecar;

use std::path::PathBuf;
use std::sync::Arc;

use serde::Serialize;
use tauri::{Manager, State, WebviewWindowBuilder};

use sidecar::{Sidecar, SidecarConfig, SidecarStatus};

/// WebView2 用户数据目录：开发期固定到仓库内 `apps/desktop/.webview2`（I: 盘），
/// 避免默认写到 `%LOCALAPPDATA%`（H: 盘）。打包后没有源码树时退回应用本地数据目录。
fn webview_data_dir(_app: &tauri::App) -> PathBuf {
    if let Some(value) = std::env::var_os("LIAOXIN_WEBVIEW2_DATA_DIR") {
        let path = PathBuf::from(value);
        if !path.as_os_str().is_empty() {
            return path;
        }
    }
    if cfg!(debug_assertions) {
        // 开发期固定到 <repo>/apps/desktop/.webview2（CARGO_MANIFEST_DIR 在 I: 工作区内）。
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join(".webview2")
    } else {
        // 打包后没有源码树，退回应用本地数据目录（安装机器上的正常位置）。
        _app.path()
            .app_local_data_dir()
            .unwrap_or_else(|_| PathBuf::from(".webview2"))
    }
}

/// 手动创建主窗口，以便在 Tauri 2 窗口构建阶段指定 WebView2 data directory。
/// `tauri.conf.json` 的 `app.windows` 置空：配置窗口会在 setup 之前创建，无法再改 data directory。
fn create_main_window(app: &tauri::App) -> tauri::Result<()> {
    let data_dir = webview_data_dir(app);
    if let Err(error) = std::fs::create_dir_all(&data_dir) {
        eprintln!(
            "[webview] 无法创建 WebView2 数据目录 {}：{error}",
            data_dir.display()
        );
    }
    eprintln!("[webview] WebView2 用户数据目录：{}", data_dir.display());
    WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::default())
        .title("聆心")
        .inner_size(1100.0, 720.0)
        .min_inner_size(880.0, 600.0)
        .resizable(true)
        .center()
        .fullscreen(false)
        .data_directory(data_dir)
        .build()?;
    Ok(())
}

/// 脚手架自检用：证明前端能调到 Rust 命令。
#[derive(Serialize)]
pub struct AppInfo {
    pub name: String,
    pub version: String,
    pub tauri_version: String,
}

#[tauri::command]
fn app_info() -> AppInfo {
    AppInfo {
        name: "聆心".to_string(),
        version: env!("CARGO_PKG_VERSION").to_string(),
        tauri_version: tauri::VERSION.to_string(),
    }
}

/// 前端轮询 sidecar 启动/健康状态（T0-4）。
#[tauri::command]
fn sidecar_status(sidecar: State<'_, Arc<Sidecar>>) -> SidecarStatus {
    sidecar.status()
}

fn spawn_sidecar_bootstrap(app: tauri::AppHandle, sidecar: Arc<Sidecar>) {
    let thread = std::thread::Builder::new()
        .name("sidecar-bootstrap".to_string())
        .spawn(move || match sidecar.start() {
            Ok(report) => {
                eprintln!(
                    "[sidecar] 健康检查通过：status={} version={} base_url={}",
                    report.status,
                    report.version.as_deref().unwrap_or("unknown"),
                    sidecar.config().base_url()
                );
            }
            Err(error) => {
                eprintln!("[sidecar] 启动失败：{error}");
                if exit_on_failure() {
                    eprintln!("[sidecar] LIAOXIN_SIDECAR_EXIT_ON_FAILURE 已设置，退出应用");
                    app.exit(1);
                }
            }
        });
    if let Err(error) = thread {
        eprintln!("[sidecar] 无法创建 sidecar 启动线程：{error}");
    }
}

fn exit_on_failure() -> bool {
    std::env::var("LIAOXIN_SIDECAR_EXIT_ON_FAILURE")
        .map(|value| {
            matches!(
                value.trim().to_ascii_lowercase().as_str(),
                "1" | "true" | "yes" | "on"
            )
        })
        .unwrap_or(false)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![app_info, sidecar_status])
        .setup(|app| {
            create_main_window(app).map_err(|error| format!("创建主窗口失败：{error}"))?;
            match SidecarConfig::load() {
                Ok(config) => {
                    let sidecar = Sidecar::new(config);
                    app.manage(Arc::clone(&sidecar));
                    if sidecar.config().enabled {
                        spawn_sidecar_bootstrap(app.handle().clone(), sidecar);
                    } else {
                        eprintln!("[sidecar] 已通过 LIAOXIN_SIDECAR_DISABLED 禁用，不拉起子进程");
                    }
                }
                Err(message) => {
                    // 配置错误也要让窗口能打开并显示可读原因，而不是静默白屏。
                    let config = SidecarConfig::from_embedded()
                        .map_err(|error| format!("{message}；且内嵌配置不可用：{error}"))?;
                    let sidecar = Sidecar::new(config);
                    sidecar.mark_failed(format!("sidecar 配置错误：{message}"));
                    eprintln!("[sidecar] 配置错误：{message}");
                    app.manage(sidecar);
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("构建 Tauri 应用失败");

    app.run(|app_handle, event| {
        if matches!(
            event,
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
        ) {
            if let Some(sidecar) = app_handle.try_state::<Arc<Sidecar>>() {
                if let Some(report) = sidecar.shutdown() {
                    eprintln!(
                        "[sidecar] 应用退出清理完成：pid={} exit_code={:?} forced={} elapsed={}ms",
                        report.pid, report.exit_code, report.forced, report.elapsed_ms
                    );
                }
            }
        }
    });
}
