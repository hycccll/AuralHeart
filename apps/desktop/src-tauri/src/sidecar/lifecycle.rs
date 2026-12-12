//! sidecar 生命周期编排（T-S2 从 mod.rs 拆出）：端口检查 → 拉起 → 等健康 → 退出清理。
//!
//! 状态读写在短锁内完成；健康等待期间不阻塞状态查询（见 `health_wait`）。

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

use super::config::SidecarConfig;
use super::health::{self, HealthReport};
use super::health_wait;
use super::process::{SidecarProcess, StopReport};
use super::status::{SidecarError, SidecarPhase, SidecarStatus};
/// sidecar 管理器。内部只持有短锁，健康等待期间不阻塞状态查询。
pub struct Sidecar {
    pub(super) config: SidecarConfig,
    pub(super) status: Mutex<SidecarStatus>,
    pub(super) process: Mutex<Option<SidecarProcess>>,
    pub(super) stop_requested: AtomicBool,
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

        match health_wait::wait_healthy(self) {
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

    pub(super) fn process_lock(&self) -> MutexGuard<'_, Option<SidecarProcess>> {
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
