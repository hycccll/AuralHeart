//! 等 sidecar 就绪（T-S2 从 mod.rs 拆出）：轮询 `/healthz`、提前退出检测、超时错误、可中断 sleep。

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use super::health::{self, HealthReport};
use super::lifecycle::Sidecar;
use super::status::SidecarError;

/// 轮询 `/healthz` 直到就绪/失败/超时；`sidecar.stop_requested` 置位时返回 Cancelled。
pub(super) fn wait_healthy(sidecar: &Sidecar) -> Result<HealthReport, SidecarError> {
    let timeout = Duration::from_millis(sidecar.config.health_timeout_ms);
    let poll = Duration::from_millis(sidecar.config.health_poll_ms);
    let deadline = Instant::now() + timeout;
    let mut last_error = String::from("尚未收到 /healthz 响应");

    loop {
        if sidecar.stop_requested.load(Ordering::SeqCst) {
            return Err(SidecarError::Cancelled);
        }

        // 子进程提前退出时，不要把剩余超时时间耗完。
        let early_exit = {
            let mut slot = sidecar.process_lock();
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
            let (log_path, log_tail) = log_snapshot(sidecar);
            return Err(SidecarError::HealthTimeout {
                timeout_ms: sidecar.config.health_timeout_ms,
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
            &sidecar.config.host,
            sidecar.config.port,
            &sidecar.config.health_path,
            attempt_timeout,
        ) {
            Ok(report) if report.is_ok() => return Ok(report),
            Ok(report) => last_error = format!("/healthz status={}（期望 ok）", report.status),
            Err(error) => last_error = error.to_string(),
        }

        sleep_interruptible(&sidecar.stop_requested, poll.min(remaining));
    }
}

fn log_snapshot(sidecar: &Sidecar) -> (String, String) {
    let slot = sidecar.process_lock();
    match slot.as_ref() {
        Some(process) => (
            process.log_path().display().to_string(),
            process.log_tail(4000),
        ),
        None => (String::new(), String::new()),
    }
}

fn sleep_interruptible(stop_requested: &AtomicBool, total: Duration) {
    let mut remaining = total;
    while remaining > Duration::ZERO {
        if stop_requested.load(Ordering::SeqCst) {
            return;
        }
        let slice = remaining.min(Duration::from_millis(100));
        std::thread::sleep(slice);
        remaining = remaining.saturating_sub(slice);
    }
}
