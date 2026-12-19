"""上下文装配（阶段 0）：无字符硬上限、token 窗口预算、超窗逐层压缩。

运行（在 services/core 下）::

    uv run pytest -q tests/test_context_assembler.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from context.assembler import (
    DEFAULT_PERSONA,
    ContextAssembler,
    ContextOverflowError,
    importance_label,
    render_candidate,
)
from context.tokens import estimate_messages_tokens, estimate_tokens
from memory.db import Database
from memory.retrieval import Candidate
from memory.sessions import ConversationStore


def _conversations(tmp_path: Path) -> ConversationStore:
    return ConversationStore(Database(tmp_path / "chat.db"))


def _candidate(
    content: str = "她说下周三要去面试",
    *,
    importance: float = 0.8,
    created_at: str = "2026-12-10T10:00:00+00:00",
) -> Candidate:
    return Candidate(
        id="mem-1",
        content=content,
        type="fact",
        source_tag="remembered_fact",
        created_at=created_at,
        importance=importance,
        score=0.9,
    )


def test_build_orders_l1_l3_l4_l5(tmp_path: Path) -> None:
    conversations = _conversations(tmp_path)
    conversations.add_message("char-001", "user", "上一轮问题")
    conversations.add_message("char-001", "assistant", "上一轮回答")
    assembler = ContextAssembler(conversations)

    context = asyncio.run(assembler.build("char-001", "这一轮问题", [_candidate()]))

    assert [message["role"] for message in context.messages] == [
        "system",
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert context.messages[0]["content"] == DEFAULT_PERSONA
    assert "【可参考的记忆】" in str(context.messages[1]["content"])
    assert "[2026-12-10][remembered_fact][高] 她说下周三要去面试" in str(
        context.messages[1]["content"]
    )
    assert context.messages[2] == {"role": "user", "content": "上一轮问题"}
    assert context.messages[3] == {"role": "assistant", "content": "上一轮回答"}
    assert context.messages[-1] == {"role": "user", "content": "这一轮问题"}
    assert context.compressed is False
    assert context.observation["windowTokens"] == 262144
    assert context.observation["compressedLayers"] == []


def test_build_without_history_or_candidates(tmp_path: Path) -> None:
    assembler = ContextAssembler(_conversations(tmp_path))

    context = asyncio.run(assembler.build("char-001", "你好"))

    assert [message["role"] for message in context.messages] == ["system", "user"]
    assert context.messages[-1]["content"] == "你好"
    assert context.compressed is False


def test_default_carries_only_recent_turns_not_whole_window(tmp_path: Path) -> None:
    """不按窗口“装得下就全带”：默认只带最近 8 轮，控制每轮 token 费用。"""
    conversations = _conversations(tmp_path)
    for index in range(12):
        conversations.add_message("char-001", "user", f"问题{index}")
        conversations.add_message("char-001", "assistant", f"回答{index}")
    assembler = ContextAssembler(conversations)

    context = asyncio.run(assembler.build("char-001", "当前问题"))

    history = [message["content"] for message in context.messages[1:-1]]
    assert len(history) == 16
    assert history[0] == "问题4"
    assert history[-2:] == ["问题11", "回答11"]
    assert "问题0" not in str(context.messages)
    assert context.compressed is False


def test_recent_turns_is_configurable_and_zero_disables_history(tmp_path: Path) -> None:
    conversations = _conversations(tmp_path)
    for index in range(6):
        conversations.add_message("char-001", "user", f"问题{index}")
        conversations.add_message("char-001", "assistant", f"回答{index}")
    assembler = ContextAssembler(conversations)

    two = asyncio.run(assembler.build("char-001", "现在", recent_turns=2))
    assert [m["content"] for m in two.messages[1:-1]] == ["问题4", "回答4", "问题5", "回答5"]

    none = asyncio.run(assembler.build("char-001", "现在", recent_turns=0))
    assert [m["role"] for m in none.messages] == ["system", "user"]


def test_no_8000_char_hard_cap(tmp_path: Path) -> None:
    """20k+ 字符的完整历史在 256k 窗口内原样保留，不出现 8000 字符截断。"""
    conversations = _conversations(tmp_path)
    long_text = "这是很重要的旧事，不能因为总长超过八千字符就丢掉。" * 80  # 约 2.2k 字符
    for index in range(6):
        conversations.add_message("char-001", "user", f"{index}:{long_text}")
        conversations.add_message("char-001", "assistant", f"回应{index}：{long_text}")
    assembler = ContextAssembler(conversations)

    context = asyncio.run(assembler.build("char-001", "当轮问题"))

    full = "\n".join(str(message["content"]) for message in context.messages)
    assert len(full) > 8000
    assert context.compressed is False
    assert all(f"{index}:{long_text}" in full for index in range(6))
    assert context.observation["totalTokens"] <= 262144


def test_overflow_compresses_older_history_instead_of_dropping(tmp_path: Path) -> None:
    conversations = _conversations(tmp_path)
    for index in range(16):
        conversations.add_message("char-001", "user", f"旧问题{index}：" + "内容" * 20)
        conversations.add_message("char-001", "assistant", f"旧回答{index}：" + "内容" * 20)
    conversations.add_message("char-001", "user", "最近的问题")
    conversations.add_message("char-001", "assistant", "最近的回答")

    calls: list[tuple[str, int]] = []

    async def fake_summarize(text: str, target_tokens: int) -> str:
        calls.append((text, target_tokens))
        return "用户与助手聊过很多旧话题（摘要）"

    assembler = ContextAssembler(conversations, window_tokens=900)
    context = asyncio.run(
        assembler.build("char-001", "这一轮问题", recent_turns=20, summarize=fake_summarize)
    )

    assert context.compressed is True
    assert "history_older" in context.observation["compressedLayers"]
    assert len(calls) == 1
    assert calls[0][1] < estimate_tokens(calls[0][0])
    assert "旧问题0" in calls[0][0]
    assert "【更早的对话摘要】" in str(context.messages)
    assert "用户与助手聊过很多旧话题（摘要）" in str(context.messages)
    # 最近两轮和当轮原样在。
    assert {"role": "user", "content": "最近的问题"} in context.messages
    assert {"role": "assistant", "content": "最近的回答"} in context.messages
    assert context.messages[-1] == {"role": "user", "content": "这一轮问题"}
    assert context.observation["totalTokens"] <= 900


def test_overflow_compresses_memory_block(tmp_path: Path) -> None:
    long_memory = "记忆内容" * 120
    calls: list[str] = []

    async def fake_summarize(text: str, target_tokens: int) -> str:
        calls.append(text)
        return "[2026-12-10][remembered_fact][高] 压缩后的记忆"

    assembler = ContextAssembler(_conversations(tmp_path), window_tokens=500)
    context = asyncio.run(
        assembler.build(
            "char-001",
            "你好",
            [_candidate(long_memory)],
            summarize=fake_summarize,
        )
    )

    assert "memory" in context.observation["compressedLayers"]
    assert calls and "[2026-12-10][remembered_fact]" in calls[0]
    assert "压缩后的记忆" in str(context.messages)
    assert context.observation["totalTokens"] <= 500


def test_current_input_is_never_truncated(tmp_path: Path) -> None:
    assembler = ContextAssembler(_conversations(tmp_path), window_tokens=100)
    with pytest.raises(ContextOverflowError) as exc_info:
        asyncio.run(assembler.build("char-001", "这一轮输入本身就很长" * 50))
    assert "超过" in str(exc_info.value)


def test_extractive_fallback_compresses_without_summarizer(tmp_path: Path) -> None:
    conversations = _conversations(tmp_path)
    for index in range(12):
        conversations.add_message("char-001", "user", f"第{index}次约定：" + "明天再说。" * 15)
        conversations.add_message("char-001", "assistant", "好的，我记住这个约定。" * 8)
    assembler = ContextAssembler(conversations, window_tokens=800)

    context = asyncio.run(assembler.build("char-001", "现在的问题"))

    assert context.compressed is True
    assert context.messages[-1] == {"role": "user", "content": "现在的问题"}
    assert context.observation["totalTokens"] <= 800


def test_default_persona_states_memory_capability() -> None:
    """人设必须写明会记住重要信息，且不得自述记不住/断片/重新认识。"""
    assert "记住" in DEFAULT_PERSONA
    assert "重复自我介绍" in DEFAULT_PERSONA
    assert "编造" in DEFAULT_PERSONA
    assert "记忆库" in DEFAULT_PERSONA
    assert "跨重启" in DEFAULT_PERSONA
    for negative in ("记不住", "忘记了", "不记得", "断片", "重新认识"):
        assert negative not in DEFAULT_PERSONA


def test_render_candidate_and_importance_labels() -> None:
    assert importance_label(0.9) == "高"
    assert importance_label(0.5) == "中"
    assert importance_label(0.2) == "低"
    assert (
        render_candidate(_candidate("她说下周三要去面试"))
        == "[2026-12-10][remembered_fact][高] 她说下周三要去面试"
    )


def test_token_estimator_is_conservative_and_monotonic() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好" * 100) > 100
    assert estimate_tokens("a" * 1000) > estimate_tokens("你" * 100)
    assert estimate_tokens("你好世界") < estimate_tokens("你好世界你好世界")
    assert estimate_messages_tokens(
        [{"role": "user", "content": "你好"}, {"role": "user", "content": "你好"}]
    ) == 2 * (estimate_tokens("你好") + 4)
