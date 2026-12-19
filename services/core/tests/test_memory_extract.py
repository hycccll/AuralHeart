"""写回候选抽取：拆句、意图过滤、类型/重要度、轮内去重与上限。"""

from __future__ import annotations

from memory.extract import extract_memory_candidates


def test_extracts_memory_worthy_sentences_and_skips_chatter() -> None:
    candidates = extract_memory_candidates(
        "你好呀。我今天有点难过。明天早上七点提醒我吃药。我最喜欢喝乌龙茶。"
    )
    by_content = {candidate.content: candidate for candidate in candidates}

    assert set(by_content) == {
        "我今天有点难过",
        "明天早上七点提醒我吃药",
        "我最喜欢喝乌龙茶",
    }
    assert by_content["我今天有点难过"].type == "emotion"
    assert by_content["明天早上七点提醒我吃药"].type == "event"
    assert by_content["我最喜欢喝乌龙茶"].type == "fact"
    assert by_content["我最喜欢喝乌龙茶"].importance >= 0.6


def test_greeting_and_command_produce_no_candidates() -> None:
    assert extract_memory_candidates("早安") == []
    assert extract_memory_candidates("帮我翻译一下这句话") == []


def test_questions_are_not_written_as_facts() -> None:
    assert extract_memory_candidates("我喜欢喝什么？") == []
    assert extract_memory_candidates("你还记得我面试的事吗？") == []


def test_duplicate_sentences_are_removed_within_turn() -> None:
    candidates = extract_memory_candidates("我叫小明。我叫小明。我最喜欢喝乌龙茶。")
    assert [candidate.content for candidate in candidates] == ["我叫小明", "我最喜欢喝乌龙茶"]


def test_candidates_are_capped_per_turn() -> None:
    candidates = extract_memory_candidates(
        "我喜欢苹果。我喜欢香蕉。我喜欢橙子。我喜欢葡萄。我喜欢西瓜。我喜欢草莓。我喜欢芒果。"
    )
    assert len(candidates) == 5
    assert all(candidate.type == "fact" for candidate in candidates)
