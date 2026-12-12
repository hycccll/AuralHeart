"""T2-1 ModelProvider：OpenAI 兼容模型接入（流式 / 工具调用 / 可选降级）。

范围（弱规范下的最小可用实现）：

- ``base_url`` / ``api_key`` / ``model`` 由设置（T4-1 ``settings`` 表）读入后构造
  ``ModelConfig``；本模块不落盘、不读环境变量，也**不写死任何端点或模型名**。
  ``ModelConfig.from_mapping`` 缺 ``base_url`` / ``model`` 时给出可读中文提示。
- 空 ``api_key`` 是合法主路径（本地 Qwen 等无鉴权端点）：此时**不发送**
  ``Authorization`` 头，也不因 key 为空报错；``http://`` 本地地址允许。
- 流式：POST ``{base_url}/chat/completions``，``stream=true``，逐行解析 SSE
  ``data: {...}``，跳过 ``: keep-alive`` 注释行；``delta.reasoning_content`` 只进
  ``ModelChunk.reasoning`` 字段（聊天区只用 ``delta.content``），``data: [DONE]``
  结束；默认 ``max_tokens=1024``（太小会被 reasoning 吃光导致空回复）。
- 工具调用：SSE 里的 ``tool_calls`` 分片按 ``index`` 聚合，流结束后一次性以
  ``ModelChunk.tool_calls`` 交回；``arguments`` 是 JSON 字符串，需
  ``ToolCall.arguments_json()`` 二次解析；``content`` 为 ``null`` 时不影响结构。
  ``converse()`` 负责工具循环（最多 ``MAX_TOOL_ROUNDS`` 轮），工具异常只记该
  工具名，不中断回复。
- 降级：设置关闭工具（``ModelConfig.tools_enabled=False``）时不发送工具定义；
  若上游在「还没吐出任何增量」前以 400/404/422 明确拒绝工具，则本次自动重试
  纯文本并置 ``last_degraded=True``，保证主链路不被不支持工具的模型卡死。
- 错误：连接失败 / 404（模型名不存在）/ 超时 / 401 分别抛 ``ModelError``，文案
  在 ``CONNECT_FAILED_MESSAGE`` 等常量里统一给出、可直接展示给用户（不抛栈、
  不带密钥）；上游响应体只以脱敏后的 debug 日志留痕。
- 不做：重试策略、多 provider 适配层、reasoning 内容与正文的协议映射（reasoning
  只作为 ``ModelChunk.reasoning`` 原样交回，由上层决定用途）。
- 密钥：``api_key`` 只进 ``Authorization`` 头；错误信息与日志一律经
  ``redact_secret`` 处理，绝不出现密钥明文。

运行（在 services/core 下）::

    uv run pytest -q tests/test_model_provider.py
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx2

logger = logging.getLogger(__name__)

#: 工具循环最多轮数（设计 §3.1：默认 3）。
MAX_TOOL_ROUNDS = 3

#: 单次模型请求默认超时（秒）。
DEFAULT_TIMEOUT_S = 60.0

#: SSE 心跳/注释行前缀；``data: [DONE]`` 表示本次流结束。
_SSE_DONE = "[DONE]"

#: 错误响应体进日志时的最大字符数（先脱敏再截断）。
_MAX_ERROR_BODY_CHARS = 500

#: 单次回复 token 上限默认值（真实端点 reasoning 也吃 token，16/32 会导致正文为空）。
DEFAULT_MAX_TOKENS = 1024

#: 设置缺失时的可读提示（代码里不写死默认端点/模型，缺失就明确报给用户）。
MISSING_BASE_URL_MESSAGE = "请先在设置页填写 base_url（模型服务地址）"
MISSING_MODEL_MESSAGE = "请先在设置页填写 model（模型名）"

#: 三种错误场景的固定中文文案（报告/自测直接引用；不得包含密钥）。
CONNECT_FAILED_MESSAGE = "连不上模型服务，请检查 base_url 是否正确、服务是否已启动"
TIMEOUT_MESSAGE = "模型响应超时，请稍后重试或检查网络/服务"

Message = dict[str, Any]
ToolDefinition = dict[str, Any]
ToolExecutor = Callable[[str, str], Awaitable[str]]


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


class ModelError(RuntimeError):
    """可读的模型调用错误。

    ``message`` 面向用户/UI，不含密钥与上游响应原文；``retryable`` 供上层决定
    是否提示重试（本任务不做自动重试）；``status_code`` 仅便于日志定位。
    """

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        tools_unsupported: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        #: 上游是否明确表示「不支持工具调用」（用于自动降级纯文本）。
        self.tools_unsupported = tools_unsupported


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


@dataclass(frozen=True, slots=True)
class ToolCall:
    """模型请求的一次工具调用（``arguments`` 是上游给的 JSON **字符串**）。"""

    id: str
    name: str
    arguments: str

    def arguments_json(self) -> dict[str, Any]:
        """把 arguments 二次解析为 dict；非法 JSON 返回空 dict（不抛给用户）。"""
        try:
            parsed = json.loads(self.arguments) if self.arguments.strip() else {}
        except json.JSONDecodeError:
            logger.warning("工具调用参数不是合法 JSON，按空参数处理 tool=%s", self.name)
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def as_openai_dict(self) -> dict[str, Any]:
        """转成回填 messages 所需的 assistant.tool_calls 元素。"""
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass(frozen=True, slots=True)
class ModelChunk:
    """一条流式增量。

    ``text`` 是可直接推给聊天区的正文；``reasoning`` 是模型推理片段（P0 只透传，
    默认不进聊天区）；``tool_calls`` 只在流的末尾一次性给出。
    """

    text: str = ""
    reasoning: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """一轮工具执行的记录（工具名 + 结果摘要，供 chat.done.toolCalls 用）。"""

    name: str
    arguments: str
    result: str


@dataclass(frozen=True, slots=True)
class ConversationResult:
    """``converse()`` 的结果：最终文本 + 工具执行记录 + 是否发生了降级。"""

    text: str
    tool_calls: tuple[ToolCallRecord, ...]
    degraded: bool


class SupportsStream(Protocol):
    """``converse()`` 依赖的最小接口（便于测试注入假 provider）。"""

    def stream(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[ModelChunk]: ...


def redact_secret(text: str, secret: str) -> str:
    """把 ``secret`` 从文本中抹掉（空密钥原样返回，避免误伤空串）。"""
    if not secret:
        return text
    return text.replace(secret, "***")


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
    # 单次请求与 SSE 解析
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
        """一次 HTTP 请求 + SSE 增量解析；工具调用分片在流末尾聚合返回。"""
        payload = self._request_payload(messages, tools, params)
        tool_buffer: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        try:
            async with self._client.stream(
                "POST",
                self.config.completions_url(),
                headers=self._headers(),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise self._http_error(response.status_code, body)

                async for line in response.aiter_lines():
                    data = _sse_data(line)
                    if data is None:
                        continue
                    if data == _SSE_DONE:
                        break
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        logger.debug("忽略无法解析的 SSE 数据行（非 JSON）")
                        continue
                    chunk, finish_reason = _parse_event(event, tool_buffer, finish_reason)
                    if chunk is not None and _has_content(chunk):
                        yield chunk
        except ModelError:
            raise
        except httpx2.ConnectTimeout as exc:
            # 连接阶段超时通常意味着地址不可达/被防火墙丢弃，按「连不上」处理。
            raise ModelError(CONNECT_FAILED_MESSAGE, retryable=True) from exc
        except httpx2.TimeoutException as exc:
            raise ModelError(TIMEOUT_MESSAGE, retryable=True) from exc
        except httpx2.ConnectError as exc:
            raise ModelError(CONNECT_FAILED_MESSAGE, retryable=True) from exc
        except httpx2.HTTPError as exc:
            raise ModelError("模型请求失败（网络错误），请稍后重试", retryable=True) from exc

        if tool_buffer:
            calls = tuple(
                ToolCall(
                    id=data["id"] or f"call_{index}",
                    name=data["name"],
                    arguments=data["arguments"],
                )
                for index, data in sorted(tool_buffer.items())
            )
            yield ModelChunk(tool_calls=calls, finish_reason=finish_reason or "tool_calls")
        elif finish_reason is not None:
            # 纯文本流：上游通常只在末帧给 finish_reason（该帧没有 content/reasoning），
            # 补一帧只带结束原因的增量，保证 chat.done 能带上 finishReason
            # （B1 follow-up：末帧被 _has_content 过滤的问题在此修复）。
            yield ModelChunk(finish_reason=finish_reason)

    def _http_error(self, status_code: int, body: str) -> ModelError:
        """把上游 HTTP 错误翻译成不含密钥的可读错误。"""
        safe_body = redact_secret(body, self.config.api_key)
        logger.debug(
            "模型上游错误 status=%s body=%s",
            status_code,
            safe_body[:_MAX_ERROR_BODY_CHARS],
        )
        lowered = safe_body.lower()
        if status_code == 401 or status_code == 403:
            return ModelError("模型鉴权失败，请检查设置里的 api_key", status_code=status_code)
        # 先判定「上游拒绝工具」：有的端点用 404/400/422 报 tools 不支持，
        # 若先按 404（模型名不存在）归类，降级路径永远不会触发。
        if status_code in (400, 404, 422) and "tool" in lowered:
            return ModelError(
                "模型不支持工具调用，已降级为纯文本对话",
                status_code=status_code,
                tools_unsupported=True,
            )
        if status_code == 404:
            return ModelError(
                f"模型名 {self.config.model} 在服务端不存在，请检查设置",
                status_code=status_code,
            )
        if status_code == 429:
            return ModelError(
                "模型服务限流或额度不足，请稍后再试",
                retryable=True,
                status_code=status_code,
            )
        return ModelError(
            f"模型服务返回 HTTP {status_code}，请检查模型配置", status_code=status_code
        )


# ---------------------------------------------------------------------------
# SSE 解析辅助
# ---------------------------------------------------------------------------


def _sse_data(line: str) -> str | None:
    """从一行 SSE 中取 ``data:`` 负载；注释/空行/其他字段返回 None。"""
    stripped = line.strip()
    if not stripped or stripped.startswith(":"):
        return None
    if not stripped.startswith("data:"):
        return None
    return stripped[len("data:") :].strip()


def _has_content(chunk: ModelChunk) -> bool:
    return bool(chunk.text or chunk.reasoning)


def _parse_event(
    event: Any,
    tool_buffer: dict[int, dict[str, str]],
    finish_reason: str | None,
) -> tuple[ModelChunk | None, str | None]:
    """解析一条 SSE JSON：返回（可立即下发的增量, 最新 finish_reason）。"""
    if not isinstance(event, dict):
        return None, finish_reason
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices:
        return None, finish_reason
    choice = choices[0]
    if not isinstance(choice, dict):
        return None, finish_reason
    new_finish = choice.get("finish_reason")
    if isinstance(new_finish, str) and new_finish:
        finish_reason = new_finish
    delta = choice.get("delta")
    if not isinstance(delta, dict):
        return None, finish_reason

    for call in _iter_tool_call_deltas(delta):
        _accumulate_tool_call(tool_buffer, call)

    text = delta.get("content")
    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
    return (
        ModelChunk(
            text=text if isinstance(text, str) else "",
            reasoning=reasoning if isinstance(reasoning, str) and reasoning else None,
        ),
        finish_reason,
    )


def _iter_tool_call_deltas(delta: dict[str, Any]) -> list[Any]:
    calls = delta.get("tool_calls")
    return calls if isinstance(calls, list) else []


def _accumulate_tool_call(buffer: dict[int, dict[str, str]], call: Any) -> None:
    """把 OpenAI 流式 tool_calls 分片按 index 合并；容错缺字段的片段。"""
    if not isinstance(call, dict):
        return
    index = call.get("index")
    if not isinstance(index, int):
        index = len(buffer)
    entry = buffer.setdefault(index, {"id": "", "name": "", "arguments": ""})
    call_id = call.get("id")
    if isinstance(call_id, str) and call_id:
        entry["id"] = call_id
    function = call.get("function")
    if isinstance(function, dict):
        name = function.get("name")
        arguments = function.get("arguments")
        if isinstance(name, str):
            entry["name"] += name
        if isinstance(arguments, str):
            entry["arguments"] += arguments


# ---------------------------------------------------------------------------
# 工具循环（最多 MAX_TOOL_ROUNDS 轮）
# ---------------------------------------------------------------------------


async def converse(
    provider: SupportsStream,
    messages: Sequence[Message],
    tools: Sequence[ToolDefinition] | None,
    execute_tool: ToolExecutor,
    *,
    max_tool_rounds: int = MAX_TOOL_ROUNDS,
) -> ConversationResult:
    """跑完一次「模型 → 工具 → 模型」对话，返回最终文本。

    工具执行异常被隔离：只记录工具名，结果回填可读失败文案，继续生成；最多执行
    ``max_tool_rounds`` 轮，超出则以不带工具的最后一次请求收尾。
    """
    conversation: list[Message] = [dict(message) for message in messages]
    records: list[ToolCallRecord] = []
    degraded = False

    for _round in range(max_tool_rounds):
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        async for chunk in provider.stream(conversation, tools=tools):
            if chunk.text:
                text_parts.append(chunk.text)
            calls.extend(chunk.tool_calls)
        if getattr(provider, "last_degraded", False):
            degraded = True
        if not calls:
            return ConversationResult(
                text="".join(text_parts),
                tool_calls=tuple(records),
                degraded=degraded,
            )

        assistant_text = "".join(text_parts)
        conversation.append(
            {
                "role": "assistant",
                "content": assistant_text,
                "tool_calls": [call.as_openai_dict() for call in calls],
            }
        )
        for call in calls:
            result = await _execute_tool_safely(execute_tool, call)
            records.append(ToolCallRecord(name=call.name, arguments=call.arguments, result=result))
            conversation.append({"role": "tool", "tool_call_id": call.id, "content": result})

    # 工具轮次用尽：最后一次显式不带工具，强制模型给出文本收尾。
    final_parts: list[str] = []
    async for chunk in provider.stream(conversation, tools=None):
        if chunk.text:
            final_parts.append(chunk.text)
    if getattr(provider, "last_degraded", False):
        degraded = True
    return ConversationResult(
        text="".join(final_parts),
        tool_calls=tuple(records),
        degraded=degraded,
    )


async def _execute_tool_safely(execute_tool: ToolExecutor, call: ToolCall) -> str:
    """执行单个工具；异常只记录工具名（不含参数，避免密钥/隐私入日志）。"""
    try:
        return await execute_tool(call.name, call.arguments)
    except Exception:
        logger.exception("工具执行失败 tool=%s（已跳过，不中断回复）", call.name)
        return f"工具 {call.name} 执行失败，已跳过"
