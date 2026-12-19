"""多条输入 + 多气泡：连发合批、accepted、多 messageId、生成中排队、消息落库。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from context.assembler import ContextAssembler
from memory.db import Database
from memory.sessions import ConversationStore
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from tests import support_chat


class _BubbleProvider:
    """按脚本回复（含 ||| 气泡）；记录每次模型请求的 messages。"""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict[str, object]]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        text = self.replies.pop(0) if self.replies else "好的"
        for char in text:
            yield ModelChunk(text=char)

    async def aclose(self) -> None:
        return None


def _runtime(
    tmp_path: Path,
    provider: Any,
    *,
    debounce_ms: int = 120,
) -> tuple[ChatRuntime, ConversationStore]:
    conversations = ConversationStore(Database(tmp_path / "chat.db"))
    service = support_chat.make_settings(tmp_path)
    service.patch({"reply_debounce_ms": debounce_ms})
    runtime = ChatRuntime(
        service,
        provider_factory=lambda _config: provider,
        conversations=conversations,
        assembler=ContextAssembler(conversations),
    )
    return runtime, conversations


def _send(ws: Any, text: str, trace_id: str = "trace-chat") -> None:
    ws.send_json({"type": "chat.send", "payload": {"text": text}, "traceId": trace_id})


def _read_turn(ws: Any) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """读一个回合：返回 (accepted payload, delta payloads, done payload)。"""
    message = ws.receive_json()
    assert message["type"] == "chat.accepted", message
    accepted = message["payload"]
    deltas: list[dict[str, Any]] = []
    while True:
        message = ws.receive_json()
        if message["type"] == "chat.delta":
            assert message["payload"]["turnId"] == accepted["turnId"]
            deltas.append(message["payload"])
        elif message["type"] == "chat.done":
            assert message["payload"]["turnId"] == accepted["turnId"]
            return accepted, deltas, message["payload"]
        else:
            raise AssertionError(f"unexpected frame: {message}")


def _bubble_texts(deltas: list[dict[str, Any]]) -> list[tuple[str, int, str]]:
    """按首次出现顺序聚合气泡：[(messageId, index, text)]。"""
    order: list[str] = []
    index_by_id: dict[str, int] = {}
    text_by_id: dict[str, str] = {}
    for delta in deltas:
        message_id = delta["messageId"]
        if message_id not in index_by_id:
            order.append(message_id)
            index_by_id[message_id] = delta["index"]
            text_by_id[message_id] = ""
        text_by_id[message_id] += delta["text"]
    return [(message_id, index_by_id[message_id], text_by_id[message_id]) for message_id in order]


def test_three_rapid_messages_make_one_turn_and_multiple_bubbles(tmp_path: Path) -> None:
    provider = _BubbleProvider(["第一句。|||第二句。|||第三句。"])
    runtime, conversations = _runtime(tmp_path, provider)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        _send(ws, "今天好累")
        _send(ws, "不想说话")
        _send(ws, "你陪我一会儿")
        accepted, deltas, done = _read_turn(ws)

    assert len(accepted["userMessageIds"]) == 3
    assert accepted["kind"] == "reply"
    # 三条原句一次生成，且作为三条独立 user message 进 prompt。
    assert len(provider.calls) == 1
    assert [message["content"] for message in provider.calls[0][-3:]] == [
        "今天好累",
        "不想说话",
        "你陪我一会儿",
    ]
    assert [message["role"] for message in provider.calls[0][-3:]] == ["user", "user", "user"]

    bubbles = _bubble_texts(deltas)
    assert [text for _id, _index, text in bubbles] == ["第一句。", "第二句。", "第三句。"]
    assert [index for _id, index, _text in bubbles] == [0, 1, 2]
    assert done["messageIds"] == [message_id for message_id, _index, _text in bubbles]
    assert done["messageId"] == done["messageIds"][-1]
    assert done["toolCalls"] == []

    rows = conversations.recent_messages("char-001", limit=20)
    assert [row.role for row in rows] == [
        "user",
        "user",
        "user",
        "assistant",
        "assistant",
        "assistant",
    ]
    assert [row.content for row in rows[:3]] == ["今天好累", "不想说话", "你陪我一会儿"]
    assert [row.content for row in rows[3:]] == ["第一句。", "第二句。", "第三句。"]
    assert {row.turn_id for row in rows} == {accepted["turnId"]}
    assert [row.id for row in rows[:3]] == accepted["userMessageIds"]


def test_message_sent_while_generating_goes_to_next_turn(tmp_path: Path) -> None:
    class _SlowProvider(_BubbleProvider):
        async def stream(
            self,
            messages: list[dict[str, object]],
            tools: list[dict[str, object]] | None = None,
            params: dict[str, object] | None = None,
        ) -> AsyncIterator[ModelChunk]:
            self.calls.append([dict(message) for message in messages])
            if len(self.calls) == 1:
                yield ModelChunk(text="第一轮前")
                await asyncio.sleep(0.12)
                yield ModelChunk(text="半|||第一轮后半")
            else:
                yield ModelChunk(text="第二轮回复")

    provider = _SlowProvider([])
    runtime, _conversations = _runtime(tmp_path, provider, debounce_ms=40)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        _send(ws, "第一条")
        while True:
            message = ws.receive_json()
            if message["type"] == "chat.delta":
                break
            assert message["type"] == "chat.accepted", message

        _send(ws, "第二条")  # 正在生成时发
        first_deltas: list[dict[str, Any]] = []
        while True:
            message = ws.receive_json()
            if message["type"] == "chat.done":
                first_done = message["payload"]
                break
            assert message["type"] == "chat.delta", message
            first_deltas.append(message["payload"])

        # 第一条不被打断；第二条排到下一轮。
        assert len(provider.calls) == 1
        _accepted2, _deltas2, done2 = _read_turn(ws)

    all_first = "".join(delta["text"] for delta in first_deltas)
    assert all_first.endswith("第一轮后半")
    assert len(provider.calls) == 2
    assert first_done["messageIds"]
    assert done2["messageIds"]
    assert provider.calls[1][-1] == {"role": "user", "content": "第二条"}


def test_accepted_turn_id_supports_cancel_before_first_delta(tmp_path: Path) -> None:
    """accepted 先到：服务端一接到批次就给出 turnId，不必等第一个 delta 才能取消。"""

    class _SlowStartProvider(_BubbleProvider):
        async def stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ModelChunk]:
            await asyncio.sleep(0.5)
            yield ModelChunk(text="迟到的正文")

    provider = _SlowStartProvider([])
    runtime, _conversations = _runtime(tmp_path, provider, debounce_ms=20)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        _send(ws, "取消前先拿 turnId")
        message = ws.receive_json()
        assert message["type"] == "chat.accepted"
        turn_id = message["payload"]["turnId"]
        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": turn_id},
                "traceId": "trace-cancel-early",
            }
        )
        cancelled = support_chat.expect_error(ws, "trace-cancel-early")
        assert cancelled["code"] == "cancelled"
