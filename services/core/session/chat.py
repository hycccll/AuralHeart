"""T2-6 聊天回合运行时：``chat.send`` → ModelProvider → ``chat.delta`` / ``chat.done``。

链路（Demo-1a 主路径）：

1. ``SettingsService.model_config()`` 读设置（B3 已落地；缺失给可读错误）；
2. ``ModelProvider.stream()`` 流式生成；
3. 每片 **只把 content 推** 成 ``chat.delta``；``reasoning`` 不进正文（P0 丢弃，
   T7-3a 调试面板再存原文）；
4. content 先经 :class:`emotion.feeling.FeelingsParser`，feeling 块默认剥离
   （硬约束 §C-4），非法/未闭合块丢弃不泄漏；
5. 发 prompt 前用 :class:`context.assembler.ContextAssembler` 做最小四层装配
   （L1 人设 + L3 检索记忆 + L4 最近 N 轮 + L5 当轮，超预算直接截断，B7）；
6. 收尾一律发 ``chat.done``（空回复也发，带 messageId 与上游 finishReason）；
   之后把 user/assistant 写入 ``messages`` 表（下一轮 L4 用），并把用户原文丢给
   ``MemoryWriteback`` 异步写回（T4-7），回复延迟不受写库影响；
7. 错误映射成可读 ``error``：设置缺失 → ``invalid_settings``；连接失败 / 401 /
   404 / 超时 → ``model_unavailable``（文案来自 ``providers.errors`` 的常量）；
8. 取消：``chat.cancel`` 取消本 turn 的 asyncio 任务，CancelledError 会穿透到
   httpx 的流式读取，关闭上游连接（不是仅仅停止发帧）。

不做（后续任务）：工具调用循环（T2-2/T2-3）、五层预算/token 估算与注入四道闸
（T3-4/T3-5）、feeling → PersonModel 投影（T5-2）、记忆检索的打分/rerank（T4-4 完整版）。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from typing import TYPE_CHECKING, Protocol

from config.settings import SettingsError, SettingsService
from context.assembler import ContextAssembler, ContextOverflowError
from context.compression import Summarizer
from emotion.feeling import FeelingsParser
from memory.db import utc_now_iso
from memory.retrieval import DEFAULT_INTENT, Candidate, MemoryRetriever
from memory.sessions import ConversationStore
from memory.store import MemoryRecord, new_memory_id
from memory.writeback import MemoryWriteback
from protocol import (
    ChatDelta,
    ChatDeltaPayload,
    ChatDone,
    ChatDonePayload,
    ErrorCode,
    ErrorMessage,
    ErrorPayload,
)
from providers.errors import ModelError
from providers.provider import ModelConfig, ModelProvider
from providers.sse import ModelChunk
from session.bubbles import BubbleSplitter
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
        writeback: MemoryWriteback | None = None,
        retriever: MemoryRetriever | None = None,
        conversations: ConversationStore | None = None,
        assembler: ContextAssembler | None = None,
    ) -> None:
        self.settings = settings
        self._provider_factory = provider_factory
        #: T4-7 异步写回队列；None 表示本轮不落记忆（测试/纯聊天场景）。
        self.writeback = writeback
        #: T4-4 检索桩；None 表示不做 L3 检索注入（测试/纯聊天场景）。
        self.retriever = retriever
        #: T3-3 会话历史（L4）与上下文装配；None 时退回最小 messages 列表。
        self.conversations = conversations
        self.assembler = assembler

    def create_provider(self) -> StreamingProvider:
        """按当前设置创建 provider（设置缺失抛 ``SettingsError``）。"""
        config = self.settings.model_config()
        if self._provider_factory is None:
            return ModelProvider(config)
        return self._provider_factory(config)


async def stream_turn(
    session: ClientSession,
    turn: Turn,
    user_texts: Sequence[str],
    runtime: ChatRuntime,
) -> None:
    """执行一个聊天回合：多气泡流式转发、剥离 feeling、收尾 done、错误映射。"""
    provider: StreamingProvider | None = None
    parser = FeelingsParser()
    splitter = BubbleSplitter()
    finish_reason: str | None = None
    reasoning_chars = 0
    visible_chars = 0
    bubbles: list[tuple[str, str]] = []
    current_id: str | None = None
    current_parts: list[str] = []

    async def close_bubble() -> None:
        nonlocal current_id, current_parts
        if current_id is None:
            return
        joined = "".join(current_parts).strip()
        if joined:
            bubbles.append((current_id, joined))
        current_id = None
        current_parts = []

    async def feed(events: list[str | None]) -> None:
        nonlocal current_id, current_parts, visible_chars
        for event in events:
            if event is None:
                await close_bubble()
                continue
            text = event
            if current_id is None:
                # 新气泡开头不显示分隔符留下的换行/空白。
                text = text.lstrip("\r\n \t")
                if not text:
                    continue
                current_id = new_message_id()
                current_parts = []
            current_parts.append(text)
            visible_chars += len(text)
            await _send_delta(session, turn, current_id, len(bubbles), text)

    try:
        provider = runtime.create_provider()
        messages, observation = await _build_messages(
            session, user_texts, runtime, provider, turn.turn_id
        )
        logger.info(
            "context turnId=%s window=%s total=%s compressed=%s layers=%s",
            turn.turn_id,
            observation.get("windowTokens") if observation else None,
            observation.get("totalTokens") if observation else None,
            observation.get("compressedLayers") if observation else None,
            observation.get("layers") if observation else None,
        )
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
                await feed(splitter.push(visible))
        tail = parser.flush()
        if tail:
            await feed(splitter.push(tail))
        await feed(splitter.flush())
        await close_bubble()
        feeling = parser.finish()
        if feeling is not None:
            # TODO(T5-2): feeling → PersonModel / emotion.update。
            logger.debug("本轮 feeling emotion=%s", feeling.emotion)
        message_ids = [message_id for message_id, _text in bubbles]
        reply_message_id = message_ids[-1] if message_ids else new_message_id()
        await session.send(
            ChatDone(
                type="chat.done",
                payload=ChatDonePayload(
                    turnId=turn.turn_id,
                    messageId=reply_message_id,
                    messageIds=message_ids,
                    toolCalls=[],
                    finishReason=finish_reason,
                ),
            ),
            turn.trace_id,
        )
        logger.info(
            "chat.done turnId=%s bubbles=%d visibleChars=%d reasoningChars=%d finish=%s",
            turn.turn_id,
            len(bubbles),
            visible_chars,
            reasoning_chars,
            finish_reason,
        )
        # 用户消息已由 chat_worker 在回合成立时落库；这里只写助手气泡。
        _record_assistant_bubbles(session, turn.turn_id, bubbles, runtime)
        for text in user_texts:
            _submit_turn_memory(session, text, runtime)
    except SettingsError as exc:
        await _send_error(session, turn, ErrorCode.INVALID_SETTINGS, str(exc), retryable=False)
    except ContextOverflowError as exc:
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


def _summary_system_prompt(target_tokens: int) -> str:
    return (
        "你是对话记忆压缩器。把下面内容压缩成简明中文摘要，控制在约 "
        f"{target_tokens} tokens 以内。保留人物称呼、事实、偏好、时间、约定、"
        "未完成事项和重要情绪；如果原文有 [时间][来源][重要度] 标记请保留；"
        "不要编造，不要评论，只输出摘要正文。"
    )


def _make_summarizer(provider: StreamingProvider) -> Summarizer:
    """超窗时用同一个模型做一次摘要调用（非流式收集，不进聊天区）。"""

    async def summarize(text: str, target_tokens: int) -> str:
        params: dict[str, object] = {"max_tokens": max(256, min(target_tokens, 8192))}
        prompt: list[dict[str, object]] = [
            {"role": "system", "content": _summary_system_prompt(target_tokens)},
            {"role": "user", "content": text},
        ]
        parts: list[str] = []
        async for chunk in provider.stream(prompt, tools=None, params=params):
            if chunk.text:
                parts.append(chunk.text)
        return "".join(parts).strip()

    return summarize


async def _build_messages(
    session: ClientSession,
    user_texts: Sequence[str],
    runtime: ChatRuntime,
    provider: StreamingProvider,
    turn_id: str,
) -> tuple[list[dict[str, object]], dict[str, object] | None]:
    """装配本轮 prompt（L1 人设 + L3 记忆 + L4 历史 + L5 当轮）。

    有 ``ContextAssembler`` 时走它：窗口与最近轮数取设置里的
    ``context_window_tokens`` / ``recent_turns``，超窗由当前模型逐层摘要压缩；
    没有时退回最小列表「本轮输入 + 最多一条记忆」。
    """
    session_id = session.character_id
    candidates = _retrieve_candidates(session_id, "\n".join(user_texts), runtime)
    if runtime.assembler is not None and session_id:
        settings = runtime.settings.snapshot()
        assembled = await runtime.assembler.build(
            session_id,
            user_texts,
            candidates,
            window_tokens=settings.context_window_tokens,
            recent_turns=settings.recent_turns,
            exclude_turn_id=turn_id,
            summarize=_make_summarizer(provider),
        )
        return assembled.messages, assembled.observation
    messages: list[dict[str, object]] = [{"role": "user", "content": text} for text in user_texts]
    if candidates:
        messages.insert(
            0,
            {"role": "system", "content": f"（可参考的记忆）{candidates[0].content}"},
        )
    return messages, None


def _retrieve_candidates(
    session_id: str | None, user_text: str, runtime: ChatRuntime
) -> list[Candidate]:
    """检索失败只记日志并返回空列表，不影响回复（设计 §11）。"""
    retriever = runtime.retriever
    if retriever is None or not session_id:
        return []
    try:
        return retriever.retrieve(user_text, session_id, intent=DEFAULT_INTENT, k=1)
    except Exception:
        logger.exception("记忆检索失败，跳过 L3 注入（不影响回复）")
        return []


def _record_assistant_bubbles(
    session: ClientSession,
    turn_id: str,
    bubbles: Sequence[tuple[str, str]],
    runtime: ChatRuntime,
) -> None:
    """把本轮助手气泡写入 messages 表（带 turn_id，供 L4 历史）；失败不影响回复。"""
    conversations = runtime.conversations
    session_id = session.character_id
    if conversations is None or not session_id:
        return
    for message_id, text in bubbles:
        if not text.strip():
            continue
        try:
            conversations.add_message(
                session_id,
                "assistant",
                text,
                message_id=message_id,
                turn_id=turn_id,
            )
        except Exception:
            logger.exception("助手气泡写入 messages 表失败（不影响回复）")


def _submit_turn_memory(session: ClientSession, user_text: str, runtime: ChatRuntime) -> None:
    """把本轮用户原文作为记忆候选异步写回；失败不影响已完成的回复。"""
    writeback = runtime.writeback
    session_id = session.character_id
    if writeback is None or not session_id or not user_text.strip():
        return
    try:
        writeback.submit(
            MemoryRecord(
                id=new_memory_id(),
                session_id=session_id,
                content=user_text,
                # type/source_tag 走 memory.store 的白名单校验（MEMORY_TYPES /
                # SOURCE_TAGS）；这里只用合法常量，非法值会在构造时被拒绝。
                type="smalltalk",
                source_tag="remembered_fact",
                created_at=utc_now_iso(),
                importance=0.3,
            )
        )
    except Exception:
        # 只记异常栈，不记原文。
        logger.exception("提交记忆写回失败（不影响回复）")


async def _send_delta(
    session: ClientSession, turn: Turn, message_id: str, index: int, text: str
) -> None:
    if not text:
        return
    await session.send(
        ChatDelta(
            type="chat.delta",
            payload=ChatDeltaPayload(
                turnId=turn.turn_id,
                messageId=message_id,
                index=index,
                text=text,
            ),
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
