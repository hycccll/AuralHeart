"""内置 WS 处理器：

- ``session.open``：校验 characterId / contextWindowTokens，记录连接会话；
- ``chat.send``：T2-6 起接真实模型（``session.chat.stream_turn``）：读设置 →
  ``ModelProvider.stream()`` → 逐片 ``chat.delta``（只推 content）→ ``chat.done``；
- ``chat.cancel``：取消对应回合的 asyncio 任务，CancelledError 穿透到上游 httpx
  流式读取，真正中断请求（不是只停发帧）；回 ``error(cancelled)``，不再发
  ``chat.done``。

记忆/设置类消息由后续任务注册 handler，本任务不注册它们（未注册的已实现协议
类型会收到 ``unknown_message`` 与“尚未实现”说明）。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from pydantic import BaseModel

from protocol import (
    ChatCancel,
    ChatSend,
    ErrorCode,
    SessionOpen,
)
from session.chat_worker import enqueue_user_message
from session.errors import SessionError
from session.registry import HandlerRegistry, MessageContext

logger = logging.getLogger(__name__)

#: session.open 参数校验：schema 只约束非空/>0，这里补上服务端可运行的边界。
MIN_CONTEXT_WINDOW_TOKENS = 1024
MAX_CONTEXT_WINDOW_TOKENS = 2_000_000
MAX_CHARACTER_ID_LENGTH = 128


def build_default_registry() -> HandlerRegistry:
    """本任务内置的处理器注册表。"""
    registry = HandlerRegistry()
    registry.register("session.open", handle_session_open)
    registry.register("chat.send", handle_chat_send)
    registry.register("chat.cancel", handle_chat_cancel)
    return registry


async def handle_session_open(ctx: MessageContext, message: BaseModel) -> None:
    """握手：校验参数并记录连接级会话状态。

    §8 没有 ``session.opened`` 成功 ack（见 docs/协议消息说明.md §6-4），
    所以握手成功不回消息，客户端以“未收到 error”为成功；失败一律回 error。
    同一连接重复 open 幂等：characterId 相同才允许，contextWindowTokens 可更新。
    """
    if not isinstance(message, SessionOpen):
        raise SessionError(ErrorCode.INTERNAL_ERROR, "消息分发类型不一致")

    character_id = message.payload.characterId.strip()
    context_window_tokens = message.payload.contextWindowTokens

    if not character_id:
        raise SessionError(
            ErrorCode.PROTOCOL_ERROR,
            "session.open.payload.characterId 不能为空白字符串",
        )
    if len(character_id) > MAX_CHARACTER_ID_LENGTH:
        raise SessionError(
            ErrorCode.PROTOCOL_ERROR,
            f"session.open.payload.characterId 长度不能超过 {MAX_CHARACTER_ID_LENGTH}",
        )
    if not MIN_CONTEXT_WINDOW_TOKENS <= context_window_tokens <= MAX_CONTEXT_WINDOW_TOKENS:
        raise SessionError(
            ErrorCode.PROTOCOL_ERROR,
            "session.open.payload.contextWindowTokens 超出支持范围 "
            f"[{MIN_CONTEXT_WINDOW_TOKENS}, {MAX_CONTEXT_WINDOW_TOKENS}]",
        )

    session = ctx.session
    if session.opened:
        if session.character_id != character_id:
            raise SessionError(
                ErrorCode.PROTOCOL_ERROR,
                "本连接已绑定其他角色，不支持在同一连接切换角色；请重连后重新 session.open",
            )
        session.context_window_tokens = context_window_tokens
        logger.info(
            "重复 session.open（幂等） connectionId=%s traceId=%s contextWindowTokens=%d",
            session.connection_id,
            ctx.trace_id,
            context_window_tokens,
        )
        return

    session.bind(character_id, context_window_tokens)
    runtime = session.chat_runtime
    world_service = getattr(runtime, "world", None) if runtime is not None else None
    if world_service is not None:
        await world_service.send_snapshot(session, ctx.trace_id)
    logger.info(
        "session.open 成功 connectionId=%s traceId=%s character=%s contextWindowTokens=%d",
        session.connection_id,
        ctx.trace_id,
        character_id,
        context_window_tokens,
    )


async def handle_chat_send(ctx: MessageContext, message: BaseModel) -> None:
    """``chat.send``：进连接 inbox；静默窗口后由 worker 合成一批并生成回复。"""
    if not isinstance(message, ChatSend):
        raise SessionError(ErrorCode.INTERNAL_ERROR, "消息分发类型不一致")
    _require_open(ctx)

    session = ctx.session
    runtime = session.chat_runtime
    if runtime is None:
        raise SessionError(
            ErrorCode.INVALID_SETTINGS,
            "模型服务未初始化；请确认 sidecar 正常启动后重试",
        )
    enqueue_user_message(session, message.payload.text, ctx.trace_id, runtime)
    logger.info("chat.send 入队 connectionId=%s traceId=%s", session.connection_id, ctx.trace_id)


async def handle_chat_cancel(ctx: MessageContext, message: BaseModel) -> None:
    """``chat.cancel``：中断流式任务；取消成功回 ``cancelled``，不再发 ``chat.done``。"""
    if not isinstance(message, ChatCancel):
        raise SessionError(ErrorCode.INTERNAL_ERROR, "消息分发类型不一致")
    _require_open(ctx)

    session = ctx.session
    turn_id = message.payload.turnId
    turn = session.pop_turn(turn_id)
    if turn is None:
        raise SessionError(
            ErrorCode.NOT_FOUND,
            f"回合 {turn_id!r} 不存在或已结束，无法取消",
        )

    if turn.task is not None:
        turn.task.cancel()
        # 这是被取消的子任务，不是本 handler 被取消；继续回取消确认。
        with contextlib.suppress(asyncio.CancelledError):
            await turn.task

    await ctx.send_error(
        ErrorCode.CANCELLED,
        f"回合 {turn_id} 已取消；本轮不再发送 chat.done",
        retryable=False,
    )
    logger.info(
        "chat.cancel 成功 connectionId=%s traceId=%s turnId=%s",
        session.connection_id,
        ctx.trace_id,
        turn_id,
    )


def _require_open(ctx: MessageContext) -> None:
    if not ctx.session.opened:
        raise SessionError(
            ErrorCode.PROTOCOL_ERROR,
            "尚未完成 session.open 握手；发送业务消息前必须先 session.open",
        )
