//! 最小 HTTP 健康探测与端口占用检测。
//!
//! 不额外引入 HTTP 客户端依赖：sidecar 只在回环地址上暴露一个固定路径，
//! 直接用 `std::net::TcpStream` 发 HTTP/1.1 GET 足够，也让 Tauri 侧保持轻量。

use std::fmt;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream, ToSocketAddrs};
use std::time::{Duration, Instant};

/// `/healthz` 的解析结果。
#[derive(Debug, Clone)]
pub struct HealthReport {
    /// 响应体里的 `status` 字段（约定为 `ok`）。
    pub status: String,
    /// 响应体里的 `version` 字段（可选）。
    pub version: Option<String>,
    /// 原始响应体，便于日志与冒烟脚本直接展示。
    pub body: String,
    pub elapsed_ms: u128,
}

impl HealthReport {
    pub fn is_ok(&self) -> bool {
        self.status.eq_ignore_ascii_case("ok")
    }
}

#[derive(Debug)]
pub enum ProbeError {
    Resolve(String),
    Connect(String),
    Io(String),
    Timeout(u64),
    BadResponse(String),
    HttpStatus(u16),
    BadBody(String),
}

impl fmt::Display for ProbeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ProbeError::Resolve(detail) => write!(f, "无法解析 sidecar 地址：{detail}"),
            ProbeError::Connect(detail) => write!(f, "连接 sidecar 失败：{detail}"),
            ProbeError::Io(detail) => write!(f, "读取 sidecar 响应失败：{detail}"),
            ProbeError::Timeout(ms) => write!(f, "等待 sidecar 响应超时（{ms}ms）"),
            ProbeError::BadResponse(detail) => {
                write!(f, "sidecar 返回了无法解析的 HTTP 响应：{detail}")
            }
            ProbeError::HttpStatus(code) => write!(f, "GET /healthz 返回 HTTP {code}"),
            ProbeError::BadBody(detail) => write!(f, "/healthz 响应体不符合约定：{detail}"),
        }
    }
}

/// 探测 `GET {path}`，要求 HTTP 200 且 JSON 里有 `status` 字段。
pub fn probe(
    host: &str,
    port: u16,
    path: &str,
    timeout: Duration,
) -> Result<HealthReport, ProbeError> {
    let started = Instant::now();
    let address_text = format!("{host}:{port}");
    let addresses: Vec<SocketAddr> = address_text
        .to_socket_addrs()
        .map_err(|error| ProbeError::Resolve(format!("{address_text}：{error}")))?
        .collect();
    if addresses.is_empty() {
        return Err(ProbeError::Resolve(format!("{address_text} 没有可用地址")));
    }

    let mut last_error: Option<ProbeError> = None;
    let mut stream: Option<TcpStream> = None;
    for address in addresses {
        match TcpStream::connect_timeout(&address, timeout) {
            Ok(connected) => {
                stream = Some(connected);
                break;
            }
            Err(error) if is_timeout(&error) => {
                last_error = Some(ProbeError::Timeout(timeout.as_millis() as u64));
            }
            Err(error) => {
                last_error = Some(ProbeError::Connect(format!("{address}：{error}")));
            }
        }
    }
    let mut stream = match stream {
        Some(stream) => stream,
        None => {
            return Err(
                last_error.unwrap_or_else(|| ProbeError::Connect("没有可用的连接".to_string()))
            )
        }
    };

    stream
        .set_read_timeout(Some(timeout))
        .map_err(|error| ProbeError::Io(error.to_string()))?;
    stream
        .set_write_timeout(Some(timeout))
        .map_err(|error| ProbeError::Io(error.to_string()))?;

    let request = format!(
        "GET {path} HTTP/1.1\r\nHost: {address_text}\r\nAccept: application/json\r\nConnection: close\r\n\r\n"
    );
    stream
        .write_all(request.as_bytes())
        .map_err(|error| ProbeError::Io(error.to_string()))?;

    let mut buffer = Vec::with_capacity(4096);
    let mut chunk = [0_u8; 4096];
    loop {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(read) => {
                buffer.extend_from_slice(&chunk[..read]);
                if buffer.len() > 1024 * 1024 {
                    return Err(ProbeError::BadResponse("响应超过 1MB".to_string()));
                }
            }
            Err(error) if is_timeout(&error) => {
                return Err(ProbeError::Timeout(timeout.as_millis() as u64))
            }
            Err(error) => return Err(ProbeError::Io(error.to_string())),
        }
    }

    parse_response(&buffer, started.elapsed().as_millis())
}

fn parse_response(buffer: &[u8], elapsed_ms: u128) -> Result<HealthReport, ProbeError> {
    let head_end = buffer
        .windows(4)
        .position(|window| window == b"\r\n\r\n")
        .ok_or_else(|| ProbeError::BadResponse("缺少 HTTP 头结束标记".to_string()))?;
    let head = String::from_utf8_lossy(&buffer[..head_end]);
    let body_bytes = &buffer[head_end + 4..];

    let status_line = head
        .lines()
        .next()
        .ok_or_else(|| ProbeError::BadResponse("缺少状态行".to_string()))?;
    let status_code = status_line
        .split_whitespace()
        .nth(1)
        .ok_or_else(|| ProbeError::BadResponse(format!("状态行非法：{status_line}")))?
        .parse::<u16>()
        .map_err(|_| ProbeError::BadResponse(format!("状态码非法：{status_line}")))?;
    if !(200..300).contains(&status_code) {
        return Err(ProbeError::HttpStatus(status_code));
    }

    let body = String::from_utf8_lossy(body_bytes).trim().to_string();
    let value: serde_json::Value = serde_json::from_str(&body)
        .map_err(|error| ProbeError::BadBody(format!("不是合法 JSON（{error}）：{body}")))?;
    let status = value
        .get("status")
        .and_then(|item| item.as_str())
        .unwrap_or_default()
        .to_string();
    if status.is_empty() {
        return Err(ProbeError::BadBody(format!("缺少 status 字段：{body}")));
    }
    let version = value
        .get("version")
        .and_then(|item| item.as_str())
        .map(ToOwned::to_owned);

    Ok(HealthReport {
        status,
        version,
        body,
        elapsed_ms,
    })
}

/// `Ok(true)` 表示端口空闲，`Ok(false)` 表示已被占用。
pub fn port_is_free(host: &str, port: u16) -> Result<bool, String> {
    match TcpListener::bind((host, port)) {
        Ok(listener) => {
            drop(listener);
            Ok(true)
        }
        Err(error) if error.kind() == std::io::ErrorKind::AddrInUse => Ok(false),
        Err(error) => Err(format!("检查端口 {host}:{port} 失败：{error}")),
    }
}

fn is_timeout(error: &std::io::Error) -> bool {
    matches!(
        error.kind(),
        std::io::ErrorKind::TimedOut | std::io::ErrorKind::WouldBlock
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    fn serve_once(response: &'static [u8]) -> (u16, thread::JoinHandle<()>) {
        let listener = TcpListener::bind(("127.0.0.1", 0)).expect("绑定临时端口");
        let port = listener.local_addr().unwrap().port();
        let handle = thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut request = [0_u8; 1024];
                let _ = stream.read(&mut request);
                let _ = stream.write_all(response);
            }
        });
        (port, handle)
    }

    #[test]
    fn parses_ok_healthz() {
        let (port, handle) = serve_once(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{\"status\":\"ok\",\"version\":\"0.1.0\"}",
        );
        let report =
            probe("127.0.0.1", port, "/healthz", Duration::from_secs(2)).expect("应探测成功");
        handle.join().unwrap();
        assert!(report.is_ok());
        assert_eq!(report.version.as_deref(), Some("0.1.0"));
        assert!(report.body.contains("\"status\":\"ok\""));
    }

    #[test]
    fn rejects_non_200() {
        let (port, handle) =
            serve_once(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n");
        let error = probe("127.0.0.1", port, "/healthz", Duration::from_secs(2)).unwrap_err();
        handle.join().unwrap();
        assert!(
            matches!(error, ProbeError::HttpStatus(503)),
            "实际：{error}"
        );
    }

    #[test]
    fn rejects_missing_status_field() {
        let (port, handle) =
            serve_once(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{\"ok\":true}");
        let error = probe("127.0.0.1", port, "/healthz", Duration::from_secs(2)).unwrap_err();
        handle.join().unwrap();
        assert!(matches!(error, ProbeError::BadBody(_)), "实际：{error}");
    }

    #[test]
    fn detects_busy_port() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        assert_eq!(port_is_free("127.0.0.1", port), Ok(false));
        drop(listener);
        assert_eq!(port_is_free("127.0.0.1", port), Ok(true));
    }
}
