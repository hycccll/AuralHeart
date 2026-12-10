//! sidecar 生命周期总控：端口检查 → 拉起 → 等待 `/healthz` → 退出时清理进程树。
//!
//! 状态通过 `SidecarStatus` 暴露给 Tauri 命令与前端；启动在后台线程执行，
//! 窗口先显示「启动中」，健康通过后才标记为可用。

pub mod config;
pub mod health;
pub mod process;

use std::fmt;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde::Serialize;

pub use config::SidecarConfig;
pub use health::HealthReport;
pub use process::{pid_alive, SidecarProcess, StopReport};

/// sidecar 当前阶段（序列化给前端）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum SidecarPhase {
    Starting,
    Online,
    Failed,
    Stopped,
    Disabled,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SidecarStatus {
    pub phase: SidecarPhase,
    pub host: String,
    pub port: u16,
    pub base_url: String,
    pub version: Option<String>,
    pub pid: Option<u32>,
    /// 面向用户的中文状态/错误说明。
    pub message: Option<String>,
    pub log_path: Option<String>,
}

/// 启动失败的分类；`Display` 直接给用户看。
#[derive(Debug, Clone)]
pub enum SidecarError {
    Disabled,
    Cancelled,
    PortInUse {
        host: String,
        port: u16,
    },
    PortCheckFailed {
        host: String,
        port: u16,
        detail: String,
    },
    CoreDirMissing {
        detail: String,
    },
    ProgramMissing {
        program: String,
        log_path: String,
    },
    SpawnFailed {
        detail: String,
        log_path: String,
    },
    EarlyExit {
        status: String,
        log_path: String,
        log_tail: String,
    },
    HealthTimeout {
        timeout_ms: u64,
        last_error: String,
        log_path: String,
        log_tail: String,
    },
}

impl SidecarError {
    pub fn log_path(&self) -> Option<&str> {
        match self {
            SidecarError::ProgramMissing { log_path, .. }
            | SidecarError::SpawnFailed { log_path, .. }
            | SidecarError::EarlyExit { log_path, .. }
            | SidecarError::HealthTimeout { log_path, .. } => Some(log_path),
            _ => None,
        }
    }
}

impl fmt::Display for SidecarError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            SidecarError::Disabled => {
                write!(f, "sidecar 已禁用（LIAOXIN_SIDECAR_DISABLED=1）")
            }
            SidecarError::Cancelled => write!(f, "sidecar 启动已取消（应用正在退出）"),
            SidecarError::PortInUse { host, port } => write!(
                f,
                "端口 {host}:{port} 已被占用，无法启动 sidecar。\n\
                 可能原因：上一次开发残留的 uvicorn，或其它程序占用了该端口。\n\
                 处理：执行 netstat -ano | findstr :{port} 找到 PID，再执行 taskkill /PID <PID> /T /F；\
                 或设置环境变量 LIAOXIN_CORE_PORT 换一个端口（同时设置 VITE_CORE_BASE_URL）。"
            ),
            SidecarError::PortCheckFailed { host, port, detail } => write!(
                f,
                "检查端口 {host}:{port} 是否可用失败：{detail}"
            ),
            SidecarError::CoreDirMissing { detail } => write!(f, "{detail}"),
            SidecarError::ProgramMissing { program, log_path } => write!(
                f,
                "无法启动 sidecar 程序 “{program}”：系统找不到该文件。\n\
                 开发期请安装 uv（https://docs.astral.sh/uv/），\
                 或用环境变量 LIAOXIN_SIDECAR_PROGRAM 指向可执行文件。日志：{log_path}"
            ),
            SidecarError::SpawnFailed { detail, log_path } => {
                write!(f, "启动 sidecar 失败：{detail}\n日志：{log_path}")
            }
            SidecarError::EarlyExit {
                status,
                log_path,
                log_tail,
            } => write!(
                f,
                "sidecar 进程提前退出（{status}），未能通过 /healthz 健康检查。\n\
                 日志：{log_path}\n日志尾部：\n{log_tail}"
            ),
            SidecarError::HealthTimeout {
                timeout_ms,
                last_error,
                log_path,
                log_tail,
            } => write!(
                f,
                "等待 sidecar /healthz 超时（{timeout_ms}ms）。最后一次错误：{last_error}\n\
                 日志：{log_path}\n日志尾部：\n{log_tail}"
            ),
        }
    }
}

/// sidecar 管理器。内部只持有短锁，健康等待期间不阻塞状态查询。
pub struct Sidecar {
    config: SidecarConfig,
    status: Mutex<SidecarStatus>,
    process: Mutex<Option<SidecarProcess>>,
    stop_requested: AtomicBool,
}

impl Sidecar {
    pub fn new(config: SidecarConfig) -> Arc<Self> {
        let enabled = config.enabled;
        let status = SidecarStatus {
            phase: if enabled {
                SidecarPhase::Starting
            } else {
                SidecarPhase::Disabled
            },
            host: config.host.clone(),
            port: config.port,
            base_url: config.base_url(),
            version: None,
            pid: None,
            message: Some(if enabled {
                "尚未启动 sidecar".to_string()
            } else {
                "sidecar 已通过 LIAOXIN_SIDECAR_DISABLED 禁用".to_string()
            }),
            log_path: None,
        };
        Arc::new(Self {
            config,
            status: Mutex::new(status),
            process: Mutex::new(None),
            stop_requested: AtomicBool::new(false),
        })
    }

    pub fn config(&self) -> &SidecarConfig {
        &self.config
    }

    pub fn status(&self) -> SidecarStatus {
        self.status_lock().clone()
    }

    /// 启动 sidecar 并等待健康。阻塞到成功/失败/超时；应在后台线程调用。
    pub fn start(&self) -> Result<HealthReport, SidecarError> {
        if !self.config.enabled {
            let error = SidecarError::Disabled;
            self.set_status(
                SidecarPhase::Disabled,
                None,
                None,
                Some(error.to_string()),
                None,
            );
            return Err(error);
        }
        if self.stop_requested.load(Ordering::SeqCst) {
            return Err(SidecarError::Cancelled);
        }

        self.set_status(
            SidecarPhase::Starting,
            None,
            None,
            Some(format!(
                "正在检查端口 {}:{} …",
                self.config.host, self.config.port
            )),
            None,
        );

        match health::port_is_free(&self.config.host, self.config.port) {
            Ok(true) => {}
            Ok(false) => {
                let error = SidecarError::PortInUse {
                    host: self.config.host.clone(),
                    port: self.config.port,
                };
                self.apply_error(&error);
                return Err(error);
            }
            Err(detail) => {
                let error = SidecarError::PortCheckFailed {
                    host: self.config.host.clone(),
                    port: self.config.port,
                    detail,
                };
                self.apply_error(&error);
                return Err(error);
            }
        }

        let core_dir = match self.config.resolve_core_dir() {
            Ok(path) => path,
            Err(detail) => {
                let error = SidecarError::CoreDirMissing { detail };
                self.apply_error(&error);
                return Err(error);
            }
        };

        let process = match SidecarProcess::spawn(&self.config, &core_dir) {
            Ok(process) => process,
            Err(error) => {
                self.apply_error(&error);
                return Err(error);
            }
        };
        let pid = process.pid();
        let log_path = process.log_path().display().to_string();
        {
            let mut slot = self.process_lock();
            *slot = Some(process);
        }

        self.set_status(
            SidecarPhase::Starting,
            Some(pid),
            None,
            Some(format!(
                "sidecar 已拉起（pid {pid}），等待 {} 就绪 …",
                self.config.health_url()
            )),
            Some(log_path.clone()),
        );

        match self.wait_healthy(pid) {
            Ok(report) => {
                let version = report.version.clone();
                let version_note = version
                    .as_deref()
                    .map(|version| format!("，版本 {version}"))
                    .unwrap_or_default();
                self.set_status(
                    SidecarPhase::Online,
                    Some(pid),
                    version,
                    Some(format!("sidecar 已就绪（pid {pid}{version_note}）")),
                    Some(log_path),
                );
                Ok(report)
            }
            Err(error) => {
                if matches!(error, SidecarError::Cancelled) {
                    self.stop_process();
                    self.set_status(
                        SidecarPhase::Stopped,
                        None,
                        None,
                        Some("sidecar 启动已取消（应用正在退出）".to_string()),
                        Some(log_path),
                    );
                } else {
                    self.apply_error(&error);
                }
                Err(error)
            }
        }
    }

    /// 强制终止 sidecar 进程树，并更新状态。可重复调用。
    pub fn shutdown(&self) -> Option<StopReport> {
        self.stop_requested.store(true, Ordering::SeqCst);
        let report = self.stop_process();
        let mut status = self.status_lock();
        if status.phase != SidecarPhase::Failed {
            status.phase = SidecarPhase::Stopped;
            status.pid = None;
            status.version = None;
            status.message = Some(match &report {
                Some(report) => format!(
                    "sidecar 已停止（pid {}，耗时 {}ms）",
                    report.pid, report.elapsed_ms
                ),
                None => "sidecar 未在运行".to_string(),
            });
        }
        report
    }

    /// 配置错误等场景直接标记失败，避免前端一直停在「启动中」。
    pub fn mark_failed(&self, message: impl Into<String>) {
        self.stop_requested.store(true, Ordering::SeqCst);
        self.set_status(SidecarPhase::Failed, None, None, Some(message.into()), None);
    }

    fn wait_healthy(&self, _pid: u32) -> Result<HealthReport, SidecarError> {
        let timeout = Duration::from_millis(self.config.health_timeout_ms);
        let poll = Duration::from_millis(self.config.health_poll_ms);
        let deadline = Instant::now() + timeout;
        let mut last_error = String::from("尚未收到 /healthz 响应");

        loop {
            if self.stop_requested.load(Ordering::SeqCst) {
                return Err(SidecarError::Cancelled);
            }

            // 子进程提前退出时，不要把剩余超时时间耗完。
            let early_exit = {
                let mut slot = self.process_lock();
                match slot.as_mut() {
                    Some(process) => match process.try_wait() {
                        Ok(Some(status)) => Some((
                            status.to_string(),
                            process.log_path().display().to_string(),
                            process.log_tail(4000),
                        )),
                        Ok(None) => None,
                        Err(error) => Some((
                            format!("无法读取进程状态：{error}"),
                            process.log_path().display().to_string(),
                            process.log_tail(4000),
                        )),
                    },
                    None => Some((
                        "sidecar 进程不存在".to_string(),
                        String::new(),
                        String::new(),
                    )),
                }
            };
            if let Some((status, log_path, log_tail)) = early_exit {
                return Err(SidecarError::EarlyExit {
                    status,
                    log_path,
                    log_tail,
                });
            }

            let now = Instant::now();
            if now >= deadline {
                let (log_path, log_tail) = self.log_snapshot();
                return Err(SidecarError::HealthTimeout {
                    timeout_ms: self.config.health_timeout_ms,
                    last_error,
                    log_path,
                    log_tail,
                });
            }

            let remaining = deadline.saturating_duration_since(now);
            let attempt_timeout = remaining
                .min(Duration::from_millis(1200))
                .max(Duration::from_millis(100));
            match health::probe(
                &self.config.host,
                self.config.port,
                &self.config.health_path,
                attempt_timeout,
            ) {
                Ok(report) if report.is_ok() => return Ok(report),
                Ok(report) => last_error = format!("/healthz status={}（期望 ok）", report.status),
                Err(error) => last_error = error.to_string(),
            }

            self.sleep_interruptible(poll.min(remaining));
        }
    }

    fn apply_error(&self, error: &SidecarError) {
        self.stop_process();
        let log_path = error
            .log_path()
            .map(ToOwned::to_owned)
            .or_else(|| self.status_lock().log_path.clone());
        self.set_status(
            SidecarPhase::Failed,
            None,
            None,
            Some(error.to_string()),
            log_path,
        );
    }

    fn stop_process(&self) -> Option<StopReport> {
        let mut slot = self.process_lock();
        slot.take().map(|mut process| process.terminate())
    }

    fn log_snapshot(&self) -> (String, String) {
        let slot = self.process_lock();
        match slot.as_ref() {
            Some(process) => (
                process.log_path().display().to_string(),
                process.log_tail(4000),
            ),
            None => (String::new(), String::new()),
        }
    }

    fn sleep_interruptible(&self, total: Duration) {
        let mut remaining = total;
        while remaining > Duration::ZERO {
            if self.stop_requested.load(Ordering::SeqCst) {
                return;
            }
            let slice = remaining.min(Duration::from_millis(100));
            std::thread::sleep(slice);
            remaining = remaining.saturating_sub(slice);
        }
    }

    fn set_status(
        &self,
        phase: SidecarPhase,
        pid: Option<u32>,
        version: Option<String>,
        message: Option<String>,
        log_path: Option<String>,
    ) {
        let mut status = self.status_lock();
        status.phase = phase;
        status.pid = pid;
        status.version = version;
        status.message = message;
        if let Some(log_path) = log_path {
            status.log_path = Some(log_path);
        }
    }

    fn status_lock(&self) -> MutexGuard<'_, SidecarStatus> {
        self.status
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn process_lock(&self) -> MutexGuard<'_, Option<SidecarProcess>> {
        self.process
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

impl Drop for Sidecar {
    fn drop(&mut self) {
        self.stop_requested.store(true, Ordering::SeqCst);
        let slot = self
            .process
            .get_mut()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(mut process) = slot.take() {
            let _ = process.terminate();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn disabled_config_reports_disabled() {
        let mut config = SidecarConfig::from_embedded().unwrap();
        config.enabled = false;
        let sidecar = Sidecar::new(config);
        assert_eq!(sidecar.status().phase, SidecarPhase::Disabled);
        let error = sidecar.start().unwrap_err();
        assert!(matches!(error, SidecarError::Disabled));
    }

    #[test]
    fn shutdown_without_start_is_safe() {
        let config = SidecarConfig::from_embedded().unwrap();
        let sidecar = Sidecar::new(config);
        assert!(sidecar.shutdown().is_none());
        assert_eq!(sidecar.status().phase, SidecarPhase::Stopped);
    }
}
