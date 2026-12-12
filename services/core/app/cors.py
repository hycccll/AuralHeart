"""CORS 允许来源配置与中间件装配（T1-5）。

背景：前端 webview 的 origin 在 dev 下是 ``http://127.0.0.1:1420``（vite），
打包后是 Tauri 2 的 ``tauri://localhost`` / ``http://tauri.localhost`` /
``https://tauri.localhost``。webview 里对 ``http://127.0.0.1:8787`` 的
``fetch``（sidecar ``/healthz`` 探测及后续 HTTP API）是跨源请求，服务端不回
``Access-Control-Allow-Origin`` 就会被浏览器层拦掉（表现为 ``Failed to fetch``，
界面上「core 服务」一直显示未连接）。

策略：
- 允许来源优先读环境变量 ``LIAOXIN_CORS_ORIGINS``（逗号分隔）；未设置时用
  ``DEFAULT_CORS_ORIGINS``（vite dev + Tauri 2 生产壳），见
  docs/CORS与sidecar地址.md。
- 方法与头最小化：只有 GET/POST——WebSocket 握手不受 CORS 约束（浏览器对
  WebSocket 升级请求不发 preflight、不查 ACAO），无需在此声明；头只放行
  ``Accept`` / ``Content-Type``（当前探测与后续 JSON API 实际用到的两个）。
- ``allow_credentials=False``：sidecar API 不依赖 cookie/凭据；同时避免
  「通配来源 + 凭据」这类被浏览器禁止的组合。本模块从不使用 ``*``：解析出的
  来源里只要出现 ``*``（含前后空白）就在启动时抛 ``ValueError``，不静默放行。
"""

from __future__ import annotations

import os

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

#: 环境变量名：逗号分隔的允许来源列表（与 Rust 侧 LIAOXIN_CORE_PORT 同族命名）。
CORS_ORIGINS_ENV = "LIAOXIN_CORS_ORIGINS"

#: 默认允许来源：vite dev（1420 端口是 tauri dev 默认）+ Tauri 2 生产壳。
#: 打包后 origin 随平台/配置可能是 ``tauri://``、``http://tauri.localhost``
#: 或 ``https://tauri.localhost``，三者都放行。
DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://127.0.0.1:1420",
    "http://localhost:1420",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
)

#: 最小方法集：GET（健康探测 / 读取设置）/ POST（JSON API）/ PATCH（设置更新，
#: T7-2a 的 ``PATCH /settings``）。WS 握手不归 CORS 管。
CORS_ALLOW_METHODS: tuple[str, ...] = ("GET", "POST", "PATCH")

#: 最小头集：Accept（探测）与 Content-Type（后续 JSON 请求体）。
CORS_ALLOW_HEADERS: tuple[str, ...] = ("Accept", "Content-Type")


def _reject_wildcard_origins(origins: list[str]) -> list[str]:
    """来源里出现 ``*`` 就抛错（含前后空白），保证文档「从不使用 *」由代码兜底。"""
    if any(origin.strip() == "*" for origin in origins):
        raise ValueError(
            f'CORS 配置错误：{CORS_ORIGINS_ENV} 与内部默认列表都不允许通配来源 "*"。'
            "请逐个列出来源（如 http://127.0.0.1:1420），出现新 origin 时逐个追加；"
            "通配会让任意网页读取本机 sidecar 的响应。"
        )
    return origins


def allowed_cors_origins() -> list[str]:
    """返回允许来源：环境变量 ``LIAOXIN_CORS_ORIGINS`` 优先，空则用默认列表。

    逐项去首尾空白、丢弃空项；全部为空视为未配置。来源是部署方显式配置的，
    配置错属于部署问题（见 docs）；唯一的硬校验是拒绝通配来源 ``*``——出现即
    抛 ``ValueError``，避免「允许所有网页跨源访问本机 sidecar」。
    """
    raw = os.environ.get(CORS_ORIGINS_ENV, "")
    origins = [item.strip() for item in raw.split(",")]
    origins = [item for item in origins if item]
    return _reject_wildcard_origins(origins if origins else list(DEFAULT_CORS_ORIGINS))


def add_cors(app: FastAPI) -> None:
    """给应用挂 CORSMiddleware（允许来源从配置/环境变量读）。

    须在路由注册后、应用启动前调用即可；中间件包裹整个 app，对 ``/healthz``
    与后续 HTTP 路由统一生效。
    """
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_cors_origins(),
        allow_methods=list(CORS_ALLOW_METHODS),
        allow_headers=list(CORS_ALLOW_HEADERS),
        allow_credentials=False,
    )
