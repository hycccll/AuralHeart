"""Layer 2 原文检索：整轮召回、原话保留、session 隔离、当前轮排除与工具入口。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, cast

import pytest

from agent.tools import MemoryToolbox
from memory.db import Database
from memory.sessions import ConversationStore
from memory.store import MemoryStore
from memory.transcript import fts_match_expr, query_terms, search_transcript
from session.chat import ChatRuntime
from tests import support_chat


def _seed(store: ConversationStore) -> None:
    store.add_message("char-001", "user", "我喜欢喝什么？", turn_id="turn-tea")
    store.add_message("char-001", "assistant", "乌龙茶呀，这个我记得的。", turn_id="turn-tea")
    store.add_message("char-001", "user", "今天有点累。", turn_id="turn-tired")
    store.add_message("char-001", "assistant", "辛苦了，先休息一下。", turn_id="turn-tired")
    store.add_message("char-002", "user", "我喜欢喝什么？", turn_id="turn-other")


def test_query_terms_filters_stop_bigrams_and_keeps_ascii_words() -> None:
    terms = query_terms("什么乌龙茶 API")
    assert "乌龙" in terms and "龙茶" in terms
    assert "什么" not in terms
    assert "api" in terms
    assert query_terms("？？") == set()


def test_fts_match_expr_requires_three_characters(tmp_path: Path) -> None:
    assert fts_match_expr("乌龙茶") == '"乌龙茶"'
    assert fts_match_expr("黑狗") is None
    expression = fts_match_expr("我喜欢喝什么")
    assert expression is not None and " OR " in expression


def test_legacy_messages_backfill_and_triggers_keep_index_in_sync(tmp_path: Path) -> None:
    database = Database(tmp_path / "legacy-fts.db")
    store = ConversationStore(database)
    _seed(store)
    # 模拟升级前只有 messages、没有 FTS 索引/插入触发器的旧库。
    connection = database.connect()
    with connection:
        connection.execute("DELETE FROM messages_fts")
        connection.execute("DROP TRIGGER messages_fts_ai")
    connection.close()

    assert search_transcript(store, "char-001", "乌龙茶")[0].turn_id == "turn-tea"
    store.add_message("char-001", "user", "我小时候养过一只小白狗。", turn_id="turn-dog")
    hits = search_transcript(store, "char-001", "小白狗")
    assert hits and hits[0].turn_id == "turn-dog"


def test_search_returns_whole_turn_original_text_and_session_isolation(tmp_path: Path) -> None:
    store = ConversationStore(Database(tmp_path / "transcripts.db"))
    _seed(store)

    hits = search_transcript(store, "char-001", "乌龙茶")
    assert len(hits) == 1
    assert hits[0].turn_id == "turn-tea"
    assert [message.role for message in hits[0].messages] == ["user", "assistant"]
    assert hits[0].messages[0].content == "我喜欢喝什么？"
    assert hits[0].messages[1].content == "乌龙茶呀，这个我记得的。"
    assert hits[0].score > 0

    assert search_transcript(store, "char-001", "乌龙茶", exclude_turn_id="turn-tea") == []
    assert search_transcript(store, "char-002", "乌龙茶") == []
    assert search_transcript(store, "char-001", "什么") == []


def test_transcript_tool_returns_parsed_hits_and_rejects_empty_query(tmp_path: Path) -> None:
    database = Database(tmp_path / "tool-transcripts.db")
    conversations = ConversationStore(database)
    _seed(conversations)
    runtime = ChatRuntime(
        support_chat.make_settings(tmp_path),
        conversations=conversations,
    )
    toolbox = MemoryToolbox(MemoryStore(database))

    async def scenario() -> str:
        return await toolbox.execute(
            "memory_search_transcript",
            json.dumps({"query": "乌龙茶", "limit": 2}, ensure_ascii=False),
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
            exclude_turn_id="turn-other",
        )

    result = json.loads(asyncio.run(scenario()))
    assert result["note"].startswith("以下为过去的对话原文")
    assert result["hits"][0]["turnId"] == "turn-tea"
    assert result["hits"][0]["messages"][1]["content"] == "乌龙茶呀，这个我记得的。"
    assert result["hits"][0]["messages"][1]["role"] == "assistant"

    async def bad() -> None:
        await toolbox.execute(
            "memory_search_transcript",
            json.dumps({"query": "？？"}, ensure_ascii=False),
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )

    with pytest.raises(ValueError):
        asyncio.run(bad())
