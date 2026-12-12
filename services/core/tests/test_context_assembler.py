"""T3-3 最小上下文装配测试：L1/L3/L4/L5 顺序、L4 上限、超预算截断、渲染格式。

运行（在 services/core 下）::

    uv run pytest -q tests/test_context_assembler.py
"""

from __future__ import annotations

from pathlib import Path

from context.assembler import (
    DEFAULT_PERSONA,
    ContextAssembler,
    importance_label,
    render_candidate,
)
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

    context = assembler.build("char-001", "这一轮问题", [_candidate()])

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
    assert context.truncated is False


def test_build_without_history_or_candidates(tmp_path: Path) -> None:
    assembler = ContextAssembler(_conversations(tmp_path))

    context = assembler.build("char-001", "你好")

    assert [message["role"] for message in context.messages] == ["system", "user"]
    assert context.messages[-1]["content"] == "你好"
    assert context.truncated is False


def test_recent_turns_limit(tmp_path: Path) -> None:
    conversations = _conversations(tmp_path)
    for index in range(4):
        conversations.add_message("char-001", "user", f"问题{index}")
        conversations.add_message("char-001", "assistant", f"回答{index}")
    assembler = ContextAssembler(conversations, recent_turns=2)

    context = assembler.build("char-001", "当前问题")

    history = [message["content"] for message in context.messages[1:-1]]
    assert history == ["问题2", "回答2", "问题3", "回答3"]


def test_truncation_drops_oldest_history_and_keeps_current(tmp_path: Path) -> None:
    conversations = _conversations(tmp_path)
    for index in range(5):
        conversations.add_message("char-001", "user", f"很长很长的旧消息{index}" * 8)
        conversations.add_message("char-001", "assistant", f"很长很长的旧回答{index}" * 8)
    assembler = ContextAssembler(conversations, max_chars=200)

    context = assembler.build("char-001", "当前问题")

    assert context.truncated is True
    assert sum(len(str(message["content"])) for message in context.messages) <= 200
    assert context.messages[-1] == {"role": "user", "content": "当前问题"}
    assert "旧消息0" not in str(context.messages)


def test_truncation_drops_l3_before_persona(tmp_path: Path) -> None:
    # 预算只够「人设 + 当轮输入」，L3 记忆块必须先被丢掉、人设保持完整。
    budget = len(DEFAULT_PERSONA) + len("你好") + 2
    assembler = ContextAssembler(_conversations(tmp_path), max_chars=budget)

    context = assembler.build("char-001", "你好", [_candidate("很长的记忆内容" * 20)])

    assert context.truncated is True
    assert [message["role"] for message in context.messages] == ["system", "user"]
    assert context.messages[0]["content"] == DEFAULT_PERSONA
    assert context.messages[-1]["content"] == "你好"


def test_persona_is_truncated_as_last_resort(tmp_path: Path) -> None:
    assembler = ContextAssembler(_conversations(tmp_path), max_chars=20)

    context = assembler.build("char-001", "你好")

    assert context.truncated is True
    assert sum(len(str(message["content"])) for message in context.messages) <= 20
    assert context.messages[-1]["content"] == "你好"


def test_default_persona_states_memory_capability() -> None:
    """Demo 文案：人设必须写明会记住重要信息，且不得自述记不住/断片/重新认识。"""
    assert "记住" in DEFAULT_PERSONA
    assert "重复自我介绍" in DEFAULT_PERSONA
    assert "编造" in DEFAULT_PERSONA
    # 本地记忆持久：必须对用户说明记忆存在，不能声称会断片或重新认识。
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
