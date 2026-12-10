//! 聆心桌面壳：Tauri 窗口 + Python sidecar 生命周期。

pub mod sidecar;

use std::sync::Arc;

use serde::Serialize;
use tauri::{Manager, State};

use sidecar::{Sidecar, SidecarConfig, SidecarStatus};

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
