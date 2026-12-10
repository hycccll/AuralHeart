//! sidecar 启动配置。
//!
//! 配置单一来源是仓库内的 `apps/desktop/src-tauri/sidecar.config.json`，
//! 通过 `include_str!` 编译进二进制：开发期不依赖运行时 CWD，打包时也不用额外资源文件。
//! 允许用环境变量覆盖端口/目录/程序，便于换端口与测试。

use std::collections::HashSet;
use std::env;
use std::path::{Path, PathBuf};

use serde::Deserialize;

const EMBEDDED_CONFIG: &str = include_str!("../../sidecar.config.json");

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RawConfig {
    host: String,
    port: u16,
    health_path: String,
    health_timeout_ms: u64,
    health_poll_ms: u64,
    stop_timeout_ms: u64,
    core_dir: String,
    program: String,
    args: Vec<String>,
    log_dir: String,
    #[serde(default = "default_true")]
    enabled: bool,
}

fn default_true() -> bool {
    true
}

/// sidecar 的运行参数（编译期默认值 + 环境变量覆盖）。
#[derive(Debug, Clone)]
pub struct SidecarConfig {
    pub host: String,
    pub port: u16,
    pub health_path: String,
    pub health_timeout_ms: u64,
    pub health_poll_ms: u64,
    pub stop_timeout_ms: u64,
    /// 相对路径按「仓库根 / 可执行文件祖先 / CWD 祖先」解析，绝对路径直接使用。
    pub core_dir: String,
    /// 开发期是 `uv`；打包后由 T8-1 指向 PyInstaller 产物（或用环境变量覆盖）。
    pub program: String,
    /// 参数模板，支持 `{host}` / `{port}`。
    pub args: Vec<String>,
    /// 日志目录；相对路径以仓库根为基准。
    pub log_dir: String,
    pub enabled: bool,
}

impl SidecarConfig {
    /// 读取内嵌配置并应用环境变量覆盖。
    pub fn load() -> Result<Self, String> {
        let mut config = Self::from_embedded()?;
        config.apply_env()?;
        config.validate()?;
        Ok(config)
    }

    /// 只读取编译期内嵌配置（不读环境变量），用于配置出错时的兜底展示。
    pub fn from_embedded() -> Result<Self, String> {
        let raw: RawConfig = serde_json::from_str(EMBEDDED_CONFIG)
            .map_err(|error| format!("解析 sidecar.config.json 失败：{error}"))?;
        Ok(Self {
            host: raw.host,
            port: raw.port,
            health_path: raw.health_path,
            health_timeout_ms: raw.health_timeout_ms,
            health_poll_ms: raw.health_poll_ms,
            stop_timeout_ms: raw.stop_timeout_ms,
            core_dir: raw.core_dir,
            program: raw.program,
            args: raw.args,
            log_dir: raw.log_dir,
            enabled: raw.enabled,
        })
    }

    fn apply_env(&mut self) -> Result<(), String> {
        if let Some(value) = non_empty_env("LIAOXIN_CORE_HOST") {
            self.host = value;
        }
        if let Some(value) = non_empty_env("LIAOXIN_CORE_PORT") {
            self.port = value.parse::<u16>().map_err(|_| {
                format!("环境变量 LIAOXIN_CORE_PORT={value} 不是合法端口（1-65535）")
            })?;
        }
        if let Some(value) = non_empty_env("LIAOXIN_CORE_DIR") {
            self.core_dir = value;
        }
        if let Some(value) = non_empty_env("LIAOXIN_SIDECAR_PROGRAM") {
            self.program = value;
        }
        if let Some(value) = non_empty_env("LIAOXIN_SIDECAR_ARGS") {
            self.args = serde_json::from_str(&value).map_err(|error| {
                format!("环境变量 LIAOXIN_SIDECAR_ARGS 不是合法 JSON 字符串数组：{error}")
            })?;
        }
        if let Some(value) = non_empty_env("LIAOXIN_SIDECAR_LOG_DIR") {
            self.log_dir = value;
        }
        if let Some(value) = non_empty_env("LIAOXIN_HEALTH_TIMEOUT_MS") {
            self.health_timeout_ms = value.parse::<u64>().map_err(|_| {
                format!("环境变量 LIAOXIN_HEALTH_TIMEOUT_MS={value} 不是合法毫秒数")
            })?;
        }
        if let Some(value) = non_empty_env("LIAOXIN_SIDECAR_DISABLED") {
            self.enabled = !matches!(
                value.to_ascii_lowercase().as_str(),
                "1" | "true" | "yes" | "on"
            );
        }
        Ok(())
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.host.trim().is_empty() {
            return Err("sidecar 配置 host 不能为空".to_string());
        }
        if self.port == 0 {
            return Err("sidecar 配置 port 必须在 1-65535 之间".to_string());
        }
        if !self.health_path.starts_with('/') {
            return Err("sidecar 配置 healthPath 必须以 / 开头".to_string());
        }
        if self.program.trim().is_empty() {
            return Err("sidecar 配置 program 不能为空".to_string());
        }
        if self.args.is_empty() {
            return Err("sidecar 配置 args 不能为空".to_string());
        }
        if self.health_timeout_ms < 1000 {
            return Err("sidecar 配置 healthTimeoutMs 不能小于 1000".to_string());
        }
        if self.health_poll_ms < 50 {
            return Err("sidecar 配置 healthPollMs 不能小于 50".to_string());
        }
        if self.stop_timeout_ms < 500 {
            return Err("sidecar 配置 stopTimeoutMs 不能小于 500".to_string());
        }
        Ok(())
    }

    pub fn base_url(&self) -> String {
        format!("http://{}:{}", self.host, self.port)
    }

    pub fn health_url(&self) -> String {
        format!("{}{}", self.base_url(), self.health_path)
    }

    /// 替换参数模板里的 `{host}` / `{port}`。
    pub fn spawn_args(&self) -> Vec<String> {
        let port = self.port.to_string();
        self.args
            .iter()
            .map(|arg| arg.replace("{host}", &self.host).replace("{port}", &port))
            .collect()
    }

    /// 定位 `services/core`：先看环境变量/绝对路径，再从仓库根、可执行文件祖先、CWD 祖先里找
    /// 含 `app/main.py` 的目录。找不到时返回可读错误（列出尝试过的路径）。
    pub fn resolve_core_dir(&self) -> Result<PathBuf, String> {
        let configured = Path::new(&self.core_dir);
        let mut candidates: Vec<PathBuf> = Vec::new();
        let mut seen: HashSet<PathBuf> = HashSet::new();
        let mut push = |path: PathBuf| {
            if seen.insert(path.clone()) {
                candidates.push(path);
            }
        };

        if configured.is_absolute() {
            push(configured.to_path_buf());
        } else {
            for start in search_starts() {
                for ancestor in start.ancestors().take(9) {
                    push(ancestor.join(configured));
                }
            }
        }

        for candidate in &candidates {
            if candidate.join("app").join("main.py").is_file() {
                return Ok(candidate.clone());
            }
        }

        let tried = candidates
            .iter()
            .map(|path| format!("  - {}", path.display()))
            .collect::<Vec<_>>()
            .join("\n");
        Err(format!(
            "找不到 Python core 目录（需要包含 app/main.py）。当前 coreDir={}。已尝试：\n{tried}\n\
             可通过环境变量 LIAOXIN_CORE_DIR 指向 services/core 的绝对路径。",
            self.core_dir
        ))
    }
}

fn non_empty_env(name: &str) -> Option<String> {
    match env::var(name) {
        Ok(value) if !value.trim().is_empty() => Some(value.trim().to_string()),
        _ => None,
    }
}

fn search_starts() -> Vec<PathBuf> {
    let mut starts = Vec::new();
    if let Ok(cwd) = env::current_dir() {
        starts.push(cwd);
    }
    if let Ok(exe) = env::current_exe() {
        if let Some(dir) = exe.parent() {
            starts.push(dir.to_path_buf());
        }
    }
    #[cfg(debug_assertions)]
    {
        // 开发期兜底：无论从哪个 CWD 启动，都能找到源码树。
        starts.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")));
    }
    starts
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_config_parses_and_validates() {
        let config = SidecarConfig::from_embedded().expect("内嵌配置应可解析");
        config.validate().expect("内嵌配置应合法");
        assert_eq!(config.port, 8787);
        assert!(!config.health_path.is_empty());
    }

    #[test]
    fn spawn_args_replace_templates() {
        let config = SidecarConfig::from_embedded().unwrap();
        let args = config.spawn_args();
        assert!(args
            .iter()
            .all(|arg| !arg.contains("{host}") && !arg.contains("{port}")));
        assert!(args.iter().any(|arg| arg == &config.host));
        assert!(args.iter().any(|arg| arg == &config.port.to_string()));
    }

    #[test]
    fn absolute_core_dir_is_honored() {
        let mut config = SidecarConfig::from_embedded().unwrap();
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let core = manifest
            .join("..")
            .join("..")
            .join("..")
            .join("services")
            .join("core");
        let core = core.canonicalize().expect("测试仓库应存在 services/core");
        config.core_dir = core.to_string_lossy().to_string();
        let resolved = config.resolve_core_dir().expect("绝对路径应可解析");
        assert!(resolved.join("app").join("main.py").is_file());
    }
}
