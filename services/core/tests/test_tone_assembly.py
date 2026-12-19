"""M5-1 语气注入：render_tone 三档 + ContextAssembler 只在传 person 时追加 L1 语气行。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from context.assembler import DEFAULT_PERSONA, ContextAssembler, render_tone
from emotion.person import PersonState
from memory.db import Database
from memory.sessions import ConversationStore


def test_render_tone_has_three_trust_and_attachment_bands() -> None:
    low = render_tone(PersonState(trust=0.2, attachment=0.2))
    mid = render_tone(PersonState(trust=0.5, attachment=0.5))
    high = render_tone(PersonState(trust=0.8, attachment=0.8))

    assert "克制" in low and "疏远" in low
    assert "自然、温和" in mid and "适度" in mid
    assert "亲近" in high and "依恋" in high
    assert low != mid != high


def _build(tmp_path: Path, person: PersonState | None) -> tuple[str, int]:
    conversations = ConversationStore(Database(tmp_path / "context.db"))
    assembler = ContextAssembler(conversations)
    assembled = asyncio.run(assembler.build("s1", "你好", person=person))
    return str(assembled.messages[0]["content"]), int(assembled.observation["layers"]["persona"])


def test_assembler_without_person_is_unchanged(tmp_path: Path) -> None:
    content, _tokens = _build(tmp_path, None)
    assert content == DEFAULT_PERSONA
    assert "【关系语气】" not in content


def test_assembler_appends_tone_to_l1_only_when_person_given(tmp_path: Path) -> None:
    base_content, base_tokens = _build(tmp_path, None)
    high_content, high_tokens = _build(tmp_path, PersonState(trust=0.8, attachment=0.8))

    assert high_content.startswith(base_content)
    assert "【关系语气】" in high_content
    assert "亲近" in high_content and "依恋" in high_content
    assert high_tokens > base_tokens
