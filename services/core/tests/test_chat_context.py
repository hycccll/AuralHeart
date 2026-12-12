"""T3-3 chat 集成：每轮 user/assistant 落 messages 表，下一轮 prompt 带 L4 历史。

运行（在 services/core 下）::

    uv run pytest -q tests/test_chat_context.py
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from context.assembler import ContextAssembler
from memory.db import Database
from memory.sessions import ConversationStore
from providers.model import ModelChunk
from session.chat import ChatRuntime
from tests import support_chat


class _CapturingProvider:
    """记录每次模型请求的 messages，回复固定文本。"""

    def __init__(self, reply: str = "好的") -> None:
        self.reply = reply
        self.calls: list[list[dict[str, object]]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        yield ModelChunk(text=self.reply)

    async def aclose(self) -> None:
        return None


def _runtime(
    tmp_path: Path, conversations: ConversationStore, provider: _CapturingProvider
) -> ChatRuntime:
    return ChatRuntime(
        support_chat.make_settings(tmp_path),
        provider_factory=lambda _config: provider,
        conversations=conversations,
        assembler=ContextAssembler(conversations),
    )


def test_second_turn_prompt_includes_first_turn_history(tmp_path: Path) -> None:
    conversations = ConversationStore(Database(tmp_path / "chat.db"))
    provider = _CapturingProvider()
    runtime = _runtime(tmp_path, conversations, provider)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "第一句")
        _, done_first = support_chat.drain_chat(ws)
        support_chat.send_chat(ws, "第二句")
        support_chat.drain_chat(ws)

    first_prompt, second_prompt = provider.calls
    assert [message["role"] for message in first_prompt] == ["system", "user"]
    assert first_prompt[-1]["content"] == "第一句"
    assert [message["role"] for message in second_prompt] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert second_prompt[1]["content"] == "第一句"
    assert second_prompt[2]["content"] == "好的"
    assert second_prompt[-1]["content"] == "第二句"

    rows = conversations.recent_messages("char-001")
    assert [(row.role, row.content) for row in rows] == [
        ("user", "第一句"),
        ("assistant", "好的"),
        ("user", "第二句"),
        ("assistant", "好的"),
    ]
    # chat.done 的 messageId 与 messages 表里的助手消息 id 一致。
    assert rows[1].id == done_first["messageId"]
