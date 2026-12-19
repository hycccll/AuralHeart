"""ModelProvider 编排：``ModelConfig``（设置 → 配置）与 OpenAI 兼容流式请求/降级。

T-S1 按职责拆分后的分工（同目录）：

- ``providers.sse``：SSE 行解析、``[DONE]``、delta/tool_calls 分片聚合；
- ``providers.errors``：错误文案常量、密钥脱敏、HTTP/网络异常映射；
- ``providers.tools``：工具循环 ``converse()`` 与相关类型；
- 本模块：请求拼装、流式消费、工具降级、连接池生命周期。

行为与拆分前一致：空 key 不发 ``Authorization``、``http://`` 本地地址允许、
流式只推 content、reasoning 单独放 ``ModelChunk.reasoning``、默认
``max_tokens=1024``、上游明确拒绝工具时自动降级纯文本一次。
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx2

from providers.errors import (
    MISSING_BASE_URL_MESSAGE,
    MISSING_MODEL_MESSAGE,
    ModelError,
    map_http_error,
    transport_error_from,
)
from providers.sse import ModelChunk, iter_sse_chunks
from providers.tools import Message, ToolDefinition

logger = logging.getLogger(__name__)

#: 单次模型请求默认超时（秒）。
DEFAULT_TIMEOUT_S = 60.0

#: 单次回复 token 上限默认值（真实端点 reasoning 也吃 token，16/32 会导致正文为空）。
DEFAULT_MAX_TOKENS = 1024


def should_use_env_proxy(base_url: str) -> bool:
    """loopback 地址（本地模型）不走环境代理；远程端点仍保留代理支持。

    Windows 系统代理（如 Clash）会把 127.0.0.1:11434 也拦成 502；本地模型
    请求必须直连。传给 ``httpx.AsyncClient(trust_env=...)``。
    """
    try:
        host = (urlsplit(base_url.strip()).hostname or "").lower()
    except ValueError:
        return True
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(value, int):
        return bool(value)
    return default


def _coerce_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return default


def _coerce_float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return default
    return default


@dataclass(frozen=True, slots=True)
class ModelConfig:
    """模型接入配置（来源：设置页 / settings 表；代码里不写死地址与模型名）。"""

    base_url: str
    model: str
    api_key: str = ""
    timeout_s: float = DEFAULT_TIMEOUT_S
    #: 设置项「工具调用」开关；False 时一律走纯文本模式。
    tools_enabled: bool = True
    #: 单次回复的 token 上限；默认 1024（真实端点 reasoning 会吃 token，给 16/32
    #: 会导致正文为空）。0 表示不发送该字段、让服务端用默认值。
    max_tokens: int = DEFAULT_MAX_TOKENS
    #: 是否请求 ``stream_options.include_usage``（部分端点不支持，默认关闭）。
    include_usage: bool = False
    extra_headers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.base_url.strip():
            raise ValueError(MISSING_BASE_URL_MESSAGE)
        if not self.model.strip():
            raise ValueError(MISSING_MODEL_MESSAGE)
        if self.timeout_s <= 0:
            raise ValueError("timeout_s 必须大于 0")
        if self.max_tokens < 0:
            raise ValueError("max_tokens 不能为负数（0 表示不发送该字段）")

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> ModelConfig:
        """从设置（settings 表 / 设置页）构造；缺失项给用户可读提示。

        期望键：``base_url``、``model``、``api_key``、``timeout_s``、
        ``tools_enabled``、``max_tokens``、``include_usage``。空 key 是合法主路径
        （本地 Qwen 等无鉴权端点），不会因此报错。
        """
        base_url = str(values.get("base_url") or "").strip()
        model = str(values.get("model") or "").strip()
        if not base_url:
            raise ValueError(MISSING_BASE_URL_MESSAGE)
        if not model:
            raise ValueError(MISSING_MODEL_MESSAGE)
        #: 只接受 http/https；本地 http 端点（127.0.0.1）是主验收路径。
        if not base_url.lower().startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头，请检查设置")
        timeout = _coerce_float(values.get("timeout_s"), DEFAULT_TIMEOUT_S)
        return cls(
            base_url=base_url,
            model=model,
            api_key=str(values.get("api_key") or ""),
            timeout_s=timeout,
            tools_enabled=_coerce_bool(values.get("tools_enabled"), True),
            max_tokens=_coerce_int(values.get("max_tokens"), DEFAULT_MAX_TOKENS),
            include_usage=_coerce_bool(values.get("include_usage"), False),
        )

    def completions_url(self) -> str:
        """拼出 ``/chat/completions`` 绝对地址；已带该后缀时原样使用。"""
        base = self.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"


class ModelProvider:
    """OpenAI 兼容的模型客户端（流式 + 工具调用 + 纯文本降级）。"""

    def __init__(
        self,
        config: ModelConfig,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        #: 最近一次 ``stream()`` 是否因上游不支持工具而自动降级为纯文本。
        self.last_degraded = False
        self._client = httpx2.AsyncClient(
            timeout=httpx2.Timeout(config.timeout_s),
            trust_env=should_use_env_proxy(config.base_url),
            transport=transport,
        )

    async def aclose(self) -> None:
        """释放底层连接池。"""
        await self._client.aclose()

    async def stream(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        """流式生成回复增量。

        工具：``tools`` 非空且设置开启时才随请求发送；上游明确拒绝工具时，若本次
        还没吐出任何增量，自动去掉工具重试一次（纯文本降级）。
        """
        self.last_degraded = False
        effective_tools = list(tools) if (tools and self.config.tools_enabled) else None
        emitted = False
        try:
            async for chunk in self._stream_once(messages, effective_tools, params):
                emitted = True
                yield chunk
        except ModelError as exc:
            if effective_tools is not None and not emitted and exc.tools_unsupported:
                logger.info(
                    "上游不支持工具调用，降级为纯文本 model=%s status=%s",
                    self.config.model,
                    exc.status_code,
                )
                self.last_degraded = True
                async for chunk in self._stream_once(messages, None, params):
                    yield chunk
                return
            raise

    # ------------------------------------------------------------------
    # 单次请求（解析交给 providers.sse，错误映射交给 providers.errors）
    # ------------------------------------------------------------------

    def _request_payload(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition] | None,
        params: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": list(messages),
            "stream": True,
        }
        if self.config.max_tokens > 0:
            payload["max_tokens"] = self.config.max_tokens
        if self.config.include_usage:
            payload["stream_options"] = {"include_usage": True}
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        if params:
            payload.update(params)
        return payload

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **self.config.extra_headers,
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    async def _stream_once(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition] | None,
        params: Mapping[str, Any] | None,
    ) -> AsyncIterator[ModelChunk]:
        """一次 HTTP 请求 + SSE 流式解析；错误统一映射为可读 ``ModelError``。"""
        payload = self._request_payload(messages, tools, params)
        try:
            async with self._client.stream(
                "POST",
                self.config.completions_url(),
                headers=self._headers(),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise map_http_error(
                        response.status_code,
                        body,
                        model=self.config.model,
                        api_key=self.config.api_key,
                    )
                async for chunk in iter_sse_chunks(response.aiter_lines()):
                    yield chunk
        except ModelError:
            raise
        except Exception as exc:
            mapped = transport_error_from(exc)
            if mapped is not None:
                raise mapped from exc
            raise
