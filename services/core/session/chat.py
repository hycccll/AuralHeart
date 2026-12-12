"""T2-6 聊天回合运行时：``chat.send`` → ModelProvider → ``chat.delta`` / ``chat.done``。

链路（Demo-1a 主路径）：

1. ``SettingsService.model_config()`` 读设置（B3 已落地；缺失给可读错误）；
2. ``ModelProvider.stream()`` 流式生成；
3. 每片 **只把 content 推** 成 ``chat.delta``；``reasoning`` 不进正文（P0 丢弃，
   T7-3a 调试面板再存原文）；
4. content 先经 :class:`emotion.feeling.FeelingsParser`，feeling 块默认剥离
   （硬约束 §C-4），非法/未闭合块丢弃不泄漏；
5. 收尾一律发 ``chat.done``（空回复也发，带 messageId 与上游 finishReason）；
6. 错误映射成可读 ``error``：设置缺失 → ``invalid_settings``；连接失败 / 401 /
   404 / 超时 → ``model_unavailable``（文案来自 ``providers.model`` 的常量）；
7. 取消：``chat.cancel`` 取消本 turn 的 asyncio 任务，CancelledError 会穿透到
   httpx 的流式读取，关闭上游连接（不是仅仅停止发帧）。

不做（后续任务）：工具调用循环（T2-2/T2-3）、上下文 L1–L5 装配（T3-3）、feeling →
PersonModel 投影（T5-2）、把对话写入 messages 表（T4-1/T4-2）。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Protocol

from config.settings import SettingsError, SettingsService
from emotion.feeling import FeelingsParser
from protocol import (
    ChatDelta,
    ChatDeltaPayload,
    ChatDone,
    ChatDonePayload,
    ErrorCode,
    ErrorMessage,
    ErrorPayload,
)
from providers.model import ModelChunk, ModelConfig, ModelError, ModelProvider
from session.protocol_io import new_message_id

if TYPE_CHECKING:
    from session.ws import ClientSession, Turn

logger = logging.getLogger(__name__)


class StreamingProvider(Protocol):
    """本模块依赖的最小 provider 面（便于测试注入替身）。"""

    def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]: ...

    async def aclose(self) -> None: ...


ProviderFactory = Callable[[ModelConfig], StreamingProvider]


class ChatRuntime:
    """一个进程共享的聊天运行时：从设置构造 provider（每回合一个实例）。"""

    def __init__(
        self,
        settings: SettingsService,
        *,
        provider_factory: ProviderFactory | None = None,
    ) -> None:
        self.settings = settings
        self._provider_factory = provider_factory

    def create_provider(self) -> StreamingProvider:
        """按当前设置创建 provider（设置缺失抛 ``SettingsError``）。"""
        config = self.settings.model_config()
        if self._provider_factory is None:
            return ModelProvider(config)
        return self._provider_factory(config)


async def stream_turn(
    session: ClientSession,
    turn: Turn,
    text: str,
    runtime: ChatRuntime,
) -> None:
    """执行一个聊天回合：流式转发、剥离 feeling、收尾 done、错误映射。"""
    provider: StreamingProvider | None = None
    parser = FeelingsParser()
    finish_reason: str | None = None
    visible_chars = 0
    reasoning_chars = 0
    try:
        provider = runtime.create_provider()
        # T3-3 之前先用最小消息列表（L1/L4/L3 由上下文装配器接入）。
        messages: list[dict[str, object]] = [{"role": "user", "content": text}]
        async for chunk in provider.stream(messages):
            if chunk.finish_reason:
                finish_reason = chunk.finish_reason
            if chunk.reasoning:
                # reasoning 不进正文；P0 丢弃，只记录长度（不记内容）。
                reasoning_chars += len(chunk.reasoning)
            if not chunk.text:
                continue
            visible = parser.push(chunk.text)
            if visible:
                visible_chars += len(visible)
                await _send_delta(session, turn, visible)
        tail = parser.flush()
        if tail:
            visible_chars += len(tail)
            await _send_delta(session, turn, tail)
        feeling = parser.finish()
        if feeling is not None:
            # TODO(T5-2): feeling → PersonModel / emotion.update。
            logger.debug("本轮 feeling emotion=%s", feeling.emotion)
        await session.send(
            ChatDone(
                type="chat.done",
                payload=ChatDonePayload(
                    turnId=turn.turn_id,
                    messageId=new_message_id(),
                    toolCalls=[],
                    finishReason=finish_reason,
                ),
            ),
            turn.trace_id,
        )
        logger.info(
            "chat.done turnId=%s visibleChars=%d reasoningChars=%d finish=%s",
            turn.turn_id,
            visible_chars,
            reasoning_chars,
            finish_reason,
        )
    except SettingsError as exc:
        await _send_error(session, turn, ErrorCode.INVALID_SETTINGS, str(exc), retryable=False)
    except ModelError as exc:
        await _send_error(
            session, turn, ErrorCode.MODEL_UNAVAILABLE, str(exc), retryable=exc.retryable
        )
    finally:
        if provider is not None:
            await provider.aclose()
        # cancel 路径由 handle_chat_cancel 回 error(cancelled)，这里只清理回合。
        session.discard_turn(turn.turn_id)


async def _send_delta(session: ClientSession, turn: Turn, text: str) -> None:
    if not text:
        return
    await session.send(
        ChatDelta(
            type="chat.delta",
            payload=ChatDeltaPayload(turnId=turn.turn_id, text=text),
        ),
        turn.trace_id,
    )


async def _send_error(
    session: ClientSession,
    turn: Turn,
    code: ErrorCode,
    message: str,
    *,
    retryable: bool,
) -> None:
    await session.send(
        ErrorMessage(
            type="error",
            payload=ErrorPayload(code=code, message=message, retryable=retryable),
        ),
        turn.trace_id,
    )
    logger.info("chat.error turnId=%s code=%s", turn.turn_id, code.value)
