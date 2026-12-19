"""聊天入站调度：用户连发多条 → 静默聚合 → 一批一次生成。

- ``chat.send`` 不再立即起模型请求，而是进本连接的 inbox；
- 最后一条后静默 ``reply_debounce_ms``（默认 1200ms）→ 这一批用户消息合成一个 turn，
  先发 ``chat.accepted``（含 turnId 与 userMessageIds），再跑 ``stream_turn``；
- 生成期间继续发来的消息进下一批；本模块按连接串行，不会并发多次模型请求；
- ``chat.cancel`` 只取消当前回合的生成任务，worker 继续处理后面排队的消息。
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from protocol import ChatAccepted, ChatAcceptedPayload
from session.protocol_io import new_message_id

if TYPE_CHECKING:
    from session.chat import ChatRuntime
    from session.connection import ClientSession

logger = logging.getLogger(__name__)


def enqueue_user_message(
    session: ClientSession, text: str, trace_id: str, runtime: ChatRuntime
) -> None:
    """把一条 chat.send 放进该连接的 inbox；没有 worker 时启动一个。"""
    session.chat_queue.append((text, trace_id))
    ensure_chat_worker(session, runtime, trace_id)


def ensure_chat_worker(session: ClientSession, runtime: ChatRuntime, trace_id: str) -> None:
    """queue 非空且没有活着的 worker 时启动；主动消息占着 worker 槽位时会等它结束。"""
    worker = session.chat_worker
    if session.chat_queue and (worker is None or worker.done()):
        session.chat_worker = session.start_task(_chat_worker(session, runtime), trace_id=trace_id)


async def _chat_worker(session: ClientSession, runtime: ChatRuntime) -> None:
    """按会话串行处理 inbox：静默窗口 → 取批 → 生成 → 再看 queue。"""
    from session.chat import stream_turn

    while session.chat_queue:
        debounce_ms = runtime.settings.snapshot().reply_debounce_ms
        while True:
            count = len(session.chat_queue)
            await asyncio.sleep(debounce_ms / 1000)
            if len(session.chat_queue) == count:
                break

        batch = session.chat_queue[:]
        del session.chat_queue[:]
        trace_id = batch[-1][1]
        turn = session.new_turn(trace_id)
        texts = [text for text, _trace in batch]
        user_ids = _persist_user_messages(session, runtime, turn.turn_id, texts)
        await session.send(
            ChatAccepted(
                type="chat.accepted",
                payload=ChatAcceptedPayload(
                    turnId=turn.turn_id,
                    userMessageIds=user_ids,
                    kind="reply",
                ),
            ),
            trace_id,
        )

        # 生成放子任务里：chat.cancel 取消子任务后 worker 还能继续处理后面的排队消息。
        turn.task = session.start_task(
            stream_turn(session, turn, texts, runtime), trace_id=trace_id
        )
        try:
            await turn.task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                # worker 自己被取消（断线/关闭）→ 继续向上传播。
                raise
            # 只是当前 turn 被 chat.cancel 取消；清掉它后接着看 queue。
        finally:
            session.discard_turn(turn.turn_id)


def _persist_user_messages(
    session: ClientSession, runtime: ChatRuntime, turn_id: str, texts: list[str]
) -> list[str]:
    """用户消息在被接受时立即落库（带 turn_id），返回对应的消息 ID 列表。"""
    ids: list[str] = []
    conversations = runtime.conversations
    session_id = session.character_id
    for text in texts:
        message_id = new_message_id()
        ids.append(message_id)
        if conversations is None or not session_id or not text.strip():
            continue
        try:
            conversations.add_message(
                session_id, "user", text, message_id=message_id, turn_id=turn_id
            )
        except Exception:
            # 只记异常栈，不记原文。
            logger.exception("用户消息落库失败 turnId=%s", turn_id)
    return ids
