//! sidecar 生命周期总控（T0-4；T-S2 拆分后只做模块声明与 re-export）。
//!
//! - `config`：启动配置（内嵌 JSON + 环境变量覆盖）；
//! - `status`：`SidecarPhase`/`SidecarStatus`/`SidecarError`；
//! - `lifecycle`：`Sidecar` 启动/停止/状态迁移；
//! - `health_wait`：等 `/healthz` 就绪与超时处理；
//! - `health`/`process`：HTTP 探测与子进程句柄。
//!
//! 对外仍从 `sidecar::` 取同一批名字，调用方不变。

pub mod config;
pub mod health;
mod health_wait;
mod lifecycle;
pub mod process;
mod status;

pub use config::SidecarConfig;
pub use health::HealthReport;
pub use lifecycle::Sidecar;
pub use process::{pid_alive, SidecarProcess, StopReport};
pub use status::{SidecarError, SidecarPhase, SidecarStatus};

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
