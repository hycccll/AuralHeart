//! sidecar 子进程管理：拉起、日志落盘、退出时按进程树终止。
//!
//! Windows 关键点：`uv run uvicorn` 会形成 `uv.exe → uvicorn.exe → python.exe → python.exe`
//! 的进程链，只 kill 直接子进程会留下孤儿 uvicorn（实测会继续占用端口）。
//! 因此这里优先把子进程放进 Windows Job Object：显式终止用 `TerminateJobObject`，
//! 应用异常退出（含 panic/被强杀）时 Job 句柄随进程关闭，Windows 会连带杀掉整棵树。
//! Job 创建失败时退回 `taskkill /PID <pid> /T /F`。

use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(windows)]
use std::os::windows::io::AsRawHandle;
#[cfg(windows)]
use std::os::windows::process::CommandExt;

use super::config::SidecarConfig;
use super::SidecarError;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// 一次启动后的子进程句柄。
pub struct SidecarProcess {
    child: Child,
    pid: u32,
    log_path: PathBuf,
    stop_timeout: Duration,
    #[cfg(windows)]
    job: Option<win_job::JobHandle>,
    terminated: bool,
}

#[derive(Debug, Clone)]
pub struct StopReport {
    pub pid: u32,
    pub exit_code: Option<i32>,
    /// 是否走了强制终止（Job Object / taskkill / kill）。
    pub forced: bool,
    pub elapsed_ms: u128,
}

impl SidecarProcess {
    pub fn spawn(config: &SidecarConfig, core_dir: &Path) -> Result<Self, SidecarError> {
        let log_path =
            build_log_path(config, core_dir).map_err(|error| SidecarError::SpawnFailed {
                detail: error,
                log_path: config.log_dir.clone(),
            })?;
        let stdout = File::create(&log_path).map_err(|error| SidecarError::SpawnFailed {
            detail: format!("无法创建 sidecar 日志文件：{error}"),
            log_path: log_path.display().to_string(),
        })?;
        let stderr = stdout
            .try_clone()
            .map_err(|error| SidecarError::SpawnFailed {
                detail: format!("无法复制 sidecar 日志句柄：{error}"),
                log_path: log_path.display().to_string(),
            })?;

        let mut command = Command::new(&config.program);
        command
            .args(config.spawn_args())
            .current_dir(core_dir)
            .stdin(Stdio::null())
            .stdout(Stdio::from(stdout))
            .stderr(Stdio::from(stderr));
        #[cfg(windows)]
        command.creation_flags(CREATE_NO_WINDOW);

        let child = command.spawn().map_err(|error| {
            if error.kind() == std::io::ErrorKind::NotFound {
                SidecarError::ProgramMissing {
                    program: config.program.clone(),
                    log_path: log_path.display().to_string(),
                }
            } else {
                SidecarError::SpawnFailed {
                    detail: format!("启动 {} 失败：{error}", config.program),
                    log_path: log_path.display().to_string(),
                }
            }
        })?;
        let pid = child.id();
        #[cfg(windows)]
        let job = win_job::JobHandle::assign(child.as_raw_handle(), pid);

        Ok(Self {
            child,
            pid,
            log_path,
            stop_timeout: Duration::from_millis(config.stop_timeout_ms),
            #[cfg(windows)]
            job,
            terminated: false,
        })
    }

    pub fn pid(&self) -> u32 {
        self.pid
    }

    pub fn log_path(&self) -> &Path {
        &self.log_path
    }

    /// 非阻塞检查子进程是否已退出。
    pub fn try_wait(&mut self) -> std::io::Result<Option<std::process::ExitStatus>> {
        self.child.try_wait()
    }

    /// 读取日志末尾，用于启动失败时给出可读原因。
    pub fn log_tail(&self, max_bytes: usize) -> String {
        let mut file = match File::open(&self.log_path) {
            Ok(file) => file,
            Err(_) => return String::new(),
        };
        let length = file.metadata().map(|meta| meta.len()).unwrap_or(0);
        let start = length.saturating_sub(max_bytes as u64);
        if file.seek(SeekFrom::Start(start)).is_err() {
            return String::new();
        }
        let mut buffer = Vec::new();
        let _ = file.take(max_bytes as u64).read_to_end(&mut buffer);
        String::from_utf8_lossy(&buffer).trim().to_string()
    }

    /// 终止整棵进程树并等待直接子进程退出。可重复调用。
    pub fn terminate(&mut self) -> StopReport {
        if self.terminated {
            return StopReport {
                pid: self.pid,
                exit_code: None,
                forced: false,
                elapsed_ms: 0,
            };
        }
        self.terminated = true;
        let started = Instant::now();
        let forced;

        #[cfg(windows)]
        {
            let killed_by_job = self
                .job
                .as_ref()
                .map(|job| job.terminate())
                .unwrap_or(false);
            if !killed_by_job {
                // Job 不可用时的兜底：taskkill /T 会连同子孙进程一起结束。
                let _ = Command::new("taskkill")
                    .args(["/PID", &self.pid.to_string(), "/T", "/F"])
                    .creation_flags(CREATE_NO_WINDOW)
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            }
            forced = true;
        }

        #[cfg(not(windows))]
        {
            let _ = self.child.kill();
            forced = true;
        }

        let deadline = started + self.stop_timeout;
        let mut exit_code = None;
        loop {
            match self.child.try_wait() {
                Ok(Some(status)) => {
                    exit_code = status.code();
                    break;
                }
                Ok(None) => {}
                Err(_) => break,
            }
            if Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(Duration::from_millis(50));
        }

        if exit_code.is_none() {
            let _ = self.child.kill();
            if let Ok(status) = self.child.wait() {
                exit_code = status.code();
            }
        }

        StopReport {
            pid: self.pid,
            exit_code,
            forced,
            elapsed_ms: started.elapsed().as_millis(),
        }
    }
}

impl Drop for SidecarProcess {
    fn drop(&mut self) {
        self.terminate();
    }
}

/// 判断 PID 是否仍存活（用于冒烟脚本之外的 Rust 侧自检）。
pub fn pid_alive(pid: u32) -> bool {
    if pid == 0 {
        return false;
    }
    #[cfg(windows)]
    {
        if let Some(alive) = win_job::process_is_alive(pid) {
            return alive;
        }
    }
    #[cfg(not(windows))]
    {
        return Path::new(&format!("/proc/{pid}")).exists();
    }
    #[cfg(windows)]
    false
}

fn build_log_path(config: &SidecarConfig, core_dir: &Path) -> Result<PathBuf, String> {
    let configured = Path::new(&config.log_dir);
    let log_dir = if configured.is_absolute() {
        configured.to_path_buf()
    } else {
        // core_dir = <repo>/services/core → 日志放到 <repo>/.sidecar-logs/
        let repo_root = core_dir.parent().and_then(Path::parent).unwrap_or(core_dir);
        repo_root.join(configured)
    };
    fs::create_dir_all(&log_dir)
        .map_err(|error| format!("创建日志目录 {} 失败：{error}", log_dir.display()))?;
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_millis())
        .unwrap_or(0);
    Ok(log_dir.join(format!("sidecar-{stamp}-{}.log", std::process::id())))
}

#[cfg(windows)]
mod win_job {
    use std::ffi::c_void;
    use std::mem::size_of;

    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE, STILL_ACTIVE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{
        GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
    };

    pub struct JobHandle(HANDLE);

    // HANDLE 本身是进程内指针；JobHandle 只在互斥的进程管理路径上使用。
    unsafe impl Send for JobHandle {}
    unsafe impl Sync for JobHandle {}

    impl JobHandle {
        /// 把子进程放进 Job。失败时返回 None（调用方退回 taskkill），并打印警告。
        pub fn assign(process: HANDLE, pid: u32) -> Option<Self> {
            unsafe {
                let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if job.is_null() {
                    eprintln!("[sidecar] 创建 Job Object 失败，将退回 taskkill 清理（pid {pid}）");
                    return None;
                }

                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let set_ok = SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const c_void,
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                );
                if set_ok == 0 {
                    eprintln!(
                        "[sidecar] 设置 Job Object 限制失败（pid {pid}），将退回 taskkill 清理"
                    );
                    CloseHandle(job);
                    return None;
                }
                if AssignProcessToJobObject(job, process) == 0 {
                    eprintln!(
                        "[sidecar] 把进程加入 Job Object 失败（pid {pid}），将退回 taskkill 清理"
                    );
                    CloseHandle(job);
                    return None;
                }
                Some(Self(job))
            }
        }

        pub fn terminate(&self) -> bool {
            unsafe { TerminateJobObject(self.0, 1) != 0 }
        }
    }

    impl Drop for JobHandle {
        fn drop(&mut self) {
            unsafe {
                CloseHandle(self.0);
            }
        }
    }

    pub fn process_is_alive(pid: u32) -> Option<bool> {
        unsafe {
            let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if handle.is_null() {
                return Some(false);
            }
            let mut exit_code: u32 = 0;
            let ok = GetExitCodeProcess(handle, &mut exit_code);
            CloseHandle(handle);
            if ok == 0 {
                return None;
            }
            Some(exit_code == STILL_ACTIVE as u32)
        }
    }
}
