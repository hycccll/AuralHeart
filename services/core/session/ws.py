"""WS 服务端入口（T-S2 拆分后的薄入口）。

按职责拆分到同目录模块：

- ``session.connection``：连接状态、turn/task、发送/关闭/清理（``ClientSession``、
  ``ServerConfig``）；
- ``session.heartbeat``：服务端 ping 与静默超时关闭；
- ``session.dispatch``：入站帧收发与按 type 分发；
- 本模块只保留 FastAPI 端点与对外 re-export，调用方 import 不变。
"""

from __future__ import annotations

from fastapi import WebSocket

from session.chat import ChatRuntime
from session.connection import ClientSession, ServerConfig, Turn
from session.hub import ConnectionHub
from session.registry import HandlerRegistry

__all__ = ["ClientSession", "ServerConfig", "Turn", "WebSocketEndpoint"]


class WebSocketEndpoint:
    """把注册表、配置与聊天运行时绑定到 FastAPI 的 WS 路由。"""

    def __init__(
        self,
        registry: HandlerRegistry,
        config: ServerConfig | None = None,
        chat_runtime: ChatRuntime | None = None,
        hub: ConnectionHub | None = None,
    ) -> None:
        self.registry = registry
        self.config = config if config is not None else ServerConfig()
        self.chat_runtime = chat_runtime
        self.hub = hub

    async def handle(self, websocket: WebSocket) -> None:
        session = ClientSession(
            websocket, self.registry, self.config, self.chat_runtime, hub=self.hub
        )
        await session.run()
