//! 无 GUI 的 sidecar 冒烟工具（被 `scripts/smoke-sidecar.ps1` 调用）。
//!
//! 复用桌面壳同一套 `sidecar` 模块：
//!   cargo run --bin sidecar-smoke -- --port 8787 --core-dir <repo>/services/core \
//!       --ready-file <file> --stop-file <file>
//!
//! 正常路径输出（供脚本断言）：
//!   SMOKE_HEALTH_BODY=... / SMOKE_HEALTH_OK
//!   SMOKE_READY file=...
//!   SMOKE_STOPPED ... / SMOKE_PID_GONE pid=... gone=true / SMOKE_RESULT ok
//!
//! `--expect-port-in-use` 用于验证端口占用错误路径：预期启动失败且报错可读。

use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::thread;
use std::time::{Duration, Instant};

use liaoxin_desktop_lib::sidecar::{health, pid_alive, Sidecar, SidecarConfig};

const USAGE: &str = "用法：sidecar-smoke [--port N] [--core-dir PATH] [--timeout-sec N] \
[--ready-file PATH] [--stop-file PATH] [--wait-sec N] [--keep-ms N] [--expect-port-in-use]";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.iter().any(|arg| arg == "--help" || arg == "-h") {
        println!("{USAGE}");
        return;
    }
    match run(&args) {
        Ok(code) => std::process::exit(code),
        Err(message) => {
            let _ = std::io::stdout().flush();
            eprintln!("SMOKE_ERROR: {message}");
            std::process::exit(2);
        }
    }
}

fn run(args: &[String]) -> Result<i32, String> {
    let expect_port_in_use = args.iter().any(|arg| arg == "--expect-port-in-use");

    let mut config =
        SidecarConfig::load().map_err(|error| format!("读取 sidecar 配置失败：{error}"))?;
    if let Some(value) = value_of(args, "--port")? {
        config.port = value
            .parse::<u16>()
            .map_err(|_| format!("--port 不是合法端口：{value}"))?;
    }
    if let Some(value) = value_of(args, "--core-dir")? {
        config.core_dir = value;
    }
    if let Some(value) = value_of(args, "--timeout-sec")? {
        let seconds = value
            .parse::<u64>()
            .map_err(|_| format!("--timeout-sec 不是合法秒数：{value}"))?;
        config.health_timeout_ms = seconds * 1000;
    }
    config.validate()?;

    println!(
        "SMOKE_CONFIG host={} port={} core_dir={} timeout_ms={} program={}",
        config.host, config.port, config.core_dir, config.health_timeout_ms, config.program
    );

    match health::port_is_free(&config.host, config.port) {
        Ok(true) => println!("SMOKE_PORT free {}:{}", config.host, config.port),
        Ok(false) => println!("SMOKE_PORT busy {}:{}", config.host, config.port),
        Err(error) => return Err(format!("检查端口失败：{error}")),
    }

    let sidecar = Sidecar::new(config.clone());
    let health = match sidecar.start() {
        Ok(report) => {
            if expect_port_in_use {
                println!("SMOKE_UNEXPECTED_SUCCESS: 端口未被占用，sidecar 启动成功");
                sidecar.shutdown();
                return Ok(3);
            }
            report
        }
        Err(error) => {
            let message = error.to_string();
            if expect_port_in_use {
                println!("SMOKE_EXPECTED_ERROR: {message}");
                let readable = message.contains("占用")
                    && message.contains("netstat")
                    && message.contains(&config.port.to_string());
                println!("SMOKE_EXPECTED_PORT_ERROR ok={readable}");
                return Ok(if readable { 0 } else { 5 });
            }
            return Err(message);
        }
    };

    println!("SMOKE_HEALTH_BODY={}", health.body);
    println!(
        "SMOKE_HEALTH_OK status={} version={}",
        health.status,
        health.version.as_deref().unwrap_or("")
    );
    println!("SMOKE_HEALTH_URL={}", config.health_url());

    let status = sidecar.status();
    let pid = status.pid.unwrap_or(0);
    println!("SMOKE_SPAWN pid={pid} base_url={}", status.base_url);

    if let Some(path) = value_of(args, "--ready-file")? {
        let path = PathBuf::from(path);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)
                .map_err(|error| format!("创建 ready 文件目录失败：{error}"))?;
        }
        let content = format!(
            "pid={pid}\nbase_url={}\nhealth={}\nversion={}\n",
            status.base_url,
            health.body,
            health.version.as_deref().unwrap_or("")
        );
        fs::write(&path, content)
            .map_err(|error| format!("写入 ready 文件 {} 失败：{error}", path.display()))?;
        println!("SMOKE_READY file={}", path.display());
    }

    let stop_file = value_of(args, "--stop-file")?.map(PathBuf::from);
    let wait_sec = value_of(args, "--wait-sec")?
        .map(|value| value.parse::<u64>())
        .transpose()
        .map_err(|_| "--wait-sec 不是合法秒数".to_string())?
        .unwrap_or(120);
    let keep_ms = value_of(args, "--keep-ms")?
        .map(|value| value.parse::<u64>())
        .transpose()
        .map_err(|_| "--keep-ms 不是合法毫秒数".to_string())?
        .unwrap_or(1500);

    if let Some(stop_file) = stop_file {
        let deadline = Instant::now() + Duration::from_secs(wait_sec);
        while !stop_file.exists() {
            if Instant::now() >= deadline {
                return Err(format!(
                    "等待停止信号超时（{wait_sec}s）：{}",
                    stop_file.display()
                ));
            }
            thread::sleep(Duration::from_millis(100));
        }
        println!("SMOKE_STOP_SIGNAL file={}", stop_file.display());
    } else {
        thread::sleep(Duration::from_millis(keep_ms));
    }

    println!("SMOKE_STOPPING pid={pid}");
    let report = sidecar.shutdown();
    match &report {
        Some(report) => println!(
            "SMOKE_STOPPED pid={} exit_code={:?} forced={} elapsed_ms={}",
            report.pid, report.exit_code, report.forced, report.elapsed_ms
        ),
        None => println!("SMOKE_STOPPED pid={pid} (进程已不在)"),
    }

    let mut gone = false;
    for _ in 0..50 {
        if !pid_alive(pid) {
            gone = true;
            break;
        }
        thread::sleep(Duration::from_millis(100));
    }
    println!("SMOKE_PID_GONE pid={pid} gone={gone}");
    if gone {
        println!("SMOKE_RESULT ok");
        Ok(0)
    } else {
        println!("SMOKE_RESULT failed: pid {pid} 仍然存活");
        Ok(4)
    }
}

fn value_of(args: &[String], name: &str) -> Result<Option<String>, String> {
    let mut index = 0;
    while index < args.len() {
        if args[index] == name {
            return args
                .get(index + 1)
                .cloned()
                .map(Some)
                .ok_or_else(|| format!("{name} 缺少参数值"));
        }
        index += 1;
    }
    Ok(None)
}
