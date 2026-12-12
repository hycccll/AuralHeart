//! sidecar 对外状态与错误类型（T-S2 从 mod.rs 拆出）。
//!
//! `SidecarPhase`/`SidecarStatus` 序列化给前端；`SidecarError` 的 `Display`
//! 直接作为可读错误展示，不额外维护一套文案。

use std::fmt;

use serde::Serialize;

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
