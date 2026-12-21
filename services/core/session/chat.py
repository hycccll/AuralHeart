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

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol, cast

from agent.tools import MemoryToolbox, tool_call_payloads
from config.settings import SettingsError, SettingsService
from context.assembler import ContextAssembler, ContextOverflowError, render_relationship_guard
from context.compression import make_model_summarizer
from emotion.feeling import FeelingsParser
from emotion.person import PersonStore, emotion_state_fields
from intent.classifier import classify_intent
from intent.quota import DEFAULT_QUOTA
from memory.consolidation import MemoryConsolidationService
from memory.db import utc_now_iso
from memory.extract import extract_memory_candidates
from memory.reconstruct import maybe_reconstruct_candidate, reconstruction_needed
from memory.retrieval_contract import Candidate, MemoryRetrieverLike, mark_injected
from memory.sessions import ConversationStore
from memory.store import MemoryRecord, new_memory_id
from memory.summary import MemorySummaryStore
from memory.writeback import MemoryWriteback
from protocol import (
    ChatDelta,
    ChatDeltaPayload,
    ChatDone,
    ChatDonePayload,
    EmotionState,
    EmotionUpdate,
    EmotionUpdatePayload,
    ErrorCode,
    ErrorMessage,
    ErrorPayload,
    Feeling,
    ToolStatus,
    ToolStatusPayload,
)
from providers.errors import ModelError
from providers.provider import ModelConfig, ModelProvider
from providers.sse import ModelChunk
from providers.tools import SupportsStream, converse
from session.bubbles import BubbleSplitter
from session.debug_trace import DebugTraceStore
from session.protocol_io import new_message_id

if TYPE_CHECKING:
    from session.ws import ClientSession, Turn
    from world.service import WorldService

logger = logging.getLogger(__name__)

PROACTIVE_IDLE_NUDGE = (
    "【主动发起】此刻没有新的用户消息。你有一阵子没和对方说话了；如果你想主动打个招呼、"
    "分享一个念头或轻轻问一句，就像平时一样发 1–2 条短消息。不要催促、不要责怪对方没回；"
    "如果不知道说什么，就说一句自然的问候。"
)

#: 仅 PersonStore 启用时追加在本轮末尾：长对话里历史缺少 feeling 块会削弱格式遵循。
FEELING_FORMAT_REMINDER = (
    "格式要求：这条回复的最后必须附上一个隐藏自评块，格式严格为 "
    '<!--feeling {"emotion":"一句此刻真实的感受","trust":0.0,"attachment":0.0,'
    '"security":0.0,"connection":0.0}--> '
    "emotion 写一句此刻的感受，不是标签、不是套话；"
    "四个数在 0–1 之间，表示本轮你对用户的信任、依恋、安全感、连接感；只写这一个块，不要省略。"
)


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
        retriever: MemoryRetrieverLike | None = None,
        conversations: ConversationStore | None = None,
        assembler: ContextAssembler | None = None,
        person_store: PersonStore | None = None,
        debug: DebugTraceStore | None = None,
        tools: MemoryToolbox | None = None,
        summaries: MemorySummaryStore | None = None,
        world: WorldService | None = None,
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
        #: M5-1 最小 PersonModel（trust/attachment）；None 时不更新状态、不发 emotion.update。
        self.person_store = person_store
        #: 调试模式内存追踪；只有 settings.debug_enabled 为真时回合才写入。
        self.debug = debug
        #: 记忆工具白名单；settings.tools_enabled 为真且非 None 时走工具循环。
        self.tools = tools
        #: 第三层「相处摘要」；None 时不注入。
        self.summaries = summaries
        #: 澄音自己的生活房间（world_state / tick / 对话工具）；None 表示无房间上下文。
        self.world = world
        #: 摘要自动触发服务（main 装配时挂上；None 表示纯手动/测试）。
        self.consolidation: MemoryConsolidationService | None = None
        #: 多气泡之间的显示停顿（秒）；由 create_app 从 ServerConfig 写入，首个气泡不等。
        self.bubble_delay_s = 0.0

    def create_provider(self) -> StreamingProvider:
        """按当前设置创建 provider（设置缺失抛 ``SettingsError``）。"""
        config = self.settings.model_config()
        if self._provider_factory is None:
            return ModelProvider(config)
        return self._provider_factory(config)


async def _publish_emotion(
    session: ClientSession,
    turn: Turn,
    feeling: Feeling,
    runtime: ChatRuntime,
) -> None:
    """M5-1：feeling 投影到 PersonStore → 发 emotion.update；失败不影响已生成的回复。"""
    store = runtime.person_store
    if store is None or not session.character_id:
        return
    try:
        store.apply(session.character_id, feeling)
        await session.send(
            EmotionUpdate(
                type="emotion.update",
                payload=EmotionUpdatePayload(
                    state=EmotionState(**emotion_state_fields(feeling)),
                    feeling=feeling,
                ),
            ),
            turn.trace_id,
        )
    except Exception:
        logger.exception("情绪状态更新或 emotion.update 发送失败（不影响回复）")


async def stream_turn(
    session: ClientSession,
    turn: Turn,
    user_texts: Sequence[str],
    runtime: ChatRuntime,
    *,
    proactive: bool = False,
) -> None:
    """执行一个聊天回合：多气泡流式转发、剥离 feeling、收尾 done、错误映射。"""
    provider: StreamingProvider | None = None
    parser = FeelingsParser()
    splitter = BubbleSplitter()
    finish_reason: str | None = None
    reasoning_chars = 0
    reasoning_parts: list[str] = []
    visible_chars = 0
    debug_enabled = False
    debug_trace: dict[str, Any] | None = None
    tool_call_payload: list[dict[str, str]] = []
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
                if bubbles and runtime.bubble_delay_s > 0:
                    await asyncio.sleep(runtime.bubble_delay_s)
                current_id = new_message_id()
                current_parts = []
            current_parts.append(text)
            visible_chars += len(text)
            await _send_delta(session, turn, current_id, len(bubbles), text)

    def collect_reasoning(text: str) -> None:
        nonlocal reasoning_chars
        reasoning_chars += len(text)
        if debug_enabled:
            reasoning_parts.append(text)

    try:
        provider = runtime.create_provider()
        current_settings = runtime.settings.snapshot()
        debug_enabled = runtime.debug is not None and current_settings.debug_enabled
        messages, observation, candidates = await _build_messages(
            session, user_texts, runtime, provider, turn.turn_id, proactive
        )
        if debug_enabled:
            debug_trace = {
                "turnId": turn.turn_id,
                "sessionId": session.character_id or "",
                "createdAt": utc_now_iso(),
                "userTexts": list(user_texts),
                "proactive": proactive,
                "intent": classify_intent("\n".join(user_texts)).intent,
                "model": current_settings.model,
                "context": [
                    {
                        "role": str(message.get("role", "")),
                        "content": str(message.get("content", "")),
                    }
                    for message in messages
                ],
                "contextObservation": observation,
                "retrieval": [_candidate_trace(candidate) for candidate in candidates],
            }
        logger.info(
            "context turnId=%s window=%s total=%s compressed=%s layers=%s",
            turn.turn_id,
            observation.get("windowTokens") if observation else None,
            observation.get("totalTokens") if observation else None,
            observation.get("compressedLayers") if observation else None,
            observation.get("layers") if observation else None,
        )
        use_tools = current_settings.tools_enabled and runtime.tools is not None
        if use_tools:
            toolbox = runtime.tools
            assert toolbox is not None

            async def send_tool_status(tool_name: str, state: str) -> None:
                try:
                    await session.send(
                        ToolStatus(
                            type="tool.status",
                            payload=ToolStatusPayload(
                                turnId=turn.turn_id, tool=tool_name, state=state
                            ),
                        ),
                        turn.trace_id,
                    )
                except Exception:
                    logger.exception("发送 tool.status 失败（继续回合）")

            async def execute_tool(name: str, arguments: str) -> str:
                tool_name = toolbox.display_name(name)
                await send_tool_status(tool_name, "running")
                try:
                    result = await asyncio.wait_for(
                        toolbox.execute(
                            name,
                            arguments,
                            runtime=runtime,
                            provider=provider,
                            session_id=session.character_id or "",
                            context_text="\n".join(user_texts),
                            exclude_turn_id=turn.turn_id,
                        ),
                        timeout=10.0,
                    )
                except Exception:
                    await send_tool_status(tool_name, "failed")
                    raise
                await send_tool_status(tool_name, "succeeded")
                return result

            conversation = await converse(
                cast(SupportsStream, provider),
                messages,
                toolbox.definitions(include_room=runtime.world is not None),
                execute_tool,
                on_reasoning=collect_reasoning,
            )
            tool_call_payload = tool_call_payloads(conversation.tool_calls)
            if debug_enabled and debug_trace is not None:
                debug_trace["toolCalls"] = tool_call_payload
            visible = parser.push(conversation.text)
            if visible:
                await feed(splitter.push(visible))
        else:
            async for chunk in provider.stream(messages):
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason
                if chunk.reasoning:
                    # reasoning 不进正文；仅在 debug 模式保留原文供调试页查看。
                    collect_reasoning(chunk.reasoning)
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
            logger.debug("本轮 feeling emotion=%s", feeling.emotion)
            await _publish_emotion(session, turn, feeling, runtime)
        if debug_enabled and runtime.debug is not None and debug_trace is not None:
            debug_trace.update(
                {
                    "reasoning": "".join(reasoning_parts),
                    "bubbles": [text for _message_id, text in bubbles],
                    "feeling": feeling.model_dump() if feeling is not None else None,
                    "finishReason": finish_reason,
                    "toolCalls": tool_call_payload,
                }
            )
            runtime.debug.record(debug_trace)
        message_ids = [message_id for message_id, _text in bubbles]
        reply_message_id = message_ids[-1] if message_ids else new_message_id()
        await session.send(
            ChatDone(
                type="chat.done",
                payload=ChatDonePayload(
                    turnId=turn.turn_id,
                    messageId=reply_message_id,
                    messageIds=message_ids,
                    toolCalls=tool_call_payload,
                    finishReason=finish_reason,
                ),
            ),
            turn.trace_id,
        )
        if runtime.world is not None and session.character_id:
            try:
                # 说出口之后才真的做：本轮工具登记的台灯动作等 chat.done 之后再生效并广播。
                await runtime.world.flush_pending(session.character_id)
            except Exception:
                logger.exception("执行待生效房间动作失败（不影响已完成的回复）")
        logger.info(
            "chat.done turnId=%s bubbles=%d visibleChars=%d reasoningChars=%d "
            "toolCalls=%d finish=%s",
            turn.turn_id,
            len(bubbles),
            visible_chars,
            reasoning_chars,
            len(tool_call_payload),
            finish_reason,
        )
        # 用户消息已由 chat_worker 在回合成立时落库；这里只写助手气泡。
        _record_assistant_bubbles(session, turn.turn_id, bubbles, runtime, proactive=proactive)
        for text in user_texts:
            _submit_turn_memory(session, text, runtime)
        if not proactive and session.character_id and runtime.consolidation is not None:
            runtime.consolidation.notify_turn(session.character_id)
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
        if runtime.world is not None and session.character_id:
            runtime.world.discard_pending(session.character_id)
        # cancel 路径由 handle_chat_cancel 回 error(cancelled)，这里只清理回合。
        session.discard_turn(turn.turn_id)


async def _build_messages(
    session: ClientSession,
    user_texts: Sequence[str],
    runtime: ChatRuntime,
    provider: StreamingProvider,
    turn_id: str,
    proactive: bool = False,
) -> tuple[list[dict[str, object]], dict[str, object] | None, list[Candidate]]:
    """装配本轮 prompt（L1 人设 + L3 记忆 + L4 历史 + L5 当轮）。

    有 ``ContextAssembler`` 时走它：窗口与最近轮数取设置里的
    ``context_window_tokens`` / ``recent_turns``，超窗由当前模型逐层摘要压缩；
    没有时退回最小列表「本轮输入 + 最多一条记忆」。
    """
    session_id = session.character_id
    person = (
        runtime.person_store.get(session_id)
        if runtime.person_store is not None and session_id
        else None
    )
    relationship_guard = render_relationship_guard(person)
    room_line: str | None = None
    if runtime.world is not None and session_id:
        try:
            room_line = runtime.world.context_line(session_id)
        except Exception:
            logger.exception("读取房间状态失败，跳过房间上下文")
    candidates = _retrieve_candidates(session_id, "\n".join(user_texts), runtime)
    if candidates:
        candidates = list(candidates)
        for index, candidate in enumerate(candidates):
            if not reconstruction_needed(candidate):
                continue
            reflected, new_record = await maybe_reconstruct_candidate(
                candidate,
                runtime=runtime,
                provider=provider,
                context_text="\n".join(user_texts),
            )
            if new_record is not None:
                candidates[index] = reflected
                break
    if runtime.assembler is not None and session_id:
        settings = runtime.settings.snapshot()
        summary_text: str | None = None
        if runtime.summaries is not None:
            try:
                summary_text = runtime.summaries.render_latest(session_id)
            except Exception:
                logger.exception("读取相处摘要失败，跳过摘要注入")
        assembled = await runtime.assembler.build(
            session_id,
            user_texts,
            candidates,
            window_tokens=settings.context_window_tokens,
            recent_turns=settings.recent_turns,
            exclude_turn_id=turn_id,
            summarize=make_model_summarizer(provider),
            person=person,
            summary_text=summary_text,
        )
        assembled_messages = list(assembled.messages)
        if room_line is not None:
            assembled_messages.append({"role": "system", "content": room_line})
        if proactive:
            assembled_messages.append({"role": "system", "content": PROACTIVE_IDLE_NUDGE})
        if runtime.person_store is not None:
            assembled_messages.append({"role": "system", "content": FEELING_FORMAT_REMINDER})
        if relationship_guard is not None:
            assembled_messages.append({"role": "system", "content": relationship_guard})
        return assembled_messages, assembled.observation, candidates
    messages: list[dict[str, object]] = [{"role": "user", "content": text} for text in user_texts]
    if candidates:
        messages.insert(
            0,
            {"role": "system", "content": f"（可参考的记忆）{candidates[0].content}"},
        )
    if room_line is not None:
        messages.append({"role": "system", "content": room_line})
    if proactive:
        messages.append({"role": "system", "content": PROACTIVE_IDLE_NUDGE})
    if runtime.person_store is not None:
        messages.append({"role": "system", "content": FEELING_FORMAT_REMINDER})
    if relationship_guard is not None:
        messages.append({"role": "system", "content": relationship_guard})
    return messages, None, candidates


def _candidate_trace(candidate: Candidate) -> dict[str, object]:
    return {
        "id": candidate.id,
        "content": candidate.content,
        "type": candidate.type,
        "sourceTag": candidate.source_tag,
        "createdAt": candidate.created_at,
        "importance": candidate.importance,
        "score": round(candidate.score, 6),
    }


def _retrieve_candidates(
    session_id: str | None, user_text: str, runtime: ChatRuntime
) -> list[Candidate]:
    """检索失败只记日志并返回空列表，不影响回复（设计 §11）。"""
    retriever = runtime.retriever
    if retriever is None or not session_id:
        return []
    classification = classify_intent(user_text)
    quota = DEFAULT_QUOTA.quota_for(classification.intent)
    if quota <= 0:
        logger.debug("intent=%s 不需要检索，跳过 L3", classification.intent)
        return []
    try:
        hits = list(
            retriever.retrieve(user_text, session_id, intent=classification.intent, k=quota)
        )
        if hits:
            mark_injected(retriever, [candidate.id for candidate in hits])
        return hits
    except Exception:
        logger.exception("记忆检索失败，跳过 L3 注入（不影响回复）")
        return []


def _record_assistant_bubbles(
    session: ClientSession,
    turn_id: str,
    bubbles: Sequence[tuple[str, str]],
    runtime: ChatRuntime,
    *,
    proactive: bool = False,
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
                proactive=proactive,
            )
        except Exception:
            logger.exception("助手气泡写入 messages 表失败（不影响回复）")


def _submit_turn_memory(session: ClientSession, user_text: str, runtime: ChatRuntime) -> None:
    """把本轮用户原文抽成记忆候选异步写回；失败不影响已完成的回复。"""
    writeback = runtime.writeback
    session_id = session.character_id
    if writeback is None or not session_id or not user_text.strip():
        return
    try:
        for candidate in extract_memory_candidates(user_text):
            writeback.submit(
                MemoryRecord(
                    id=new_memory_id(),
                    session_id=session_id,
                    content=candidate.content,
                    type=candidate.type,
                    source_tag="remembered_fact",
                    created_at=utc_now_iso(),
                    importance=candidate.importance,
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
