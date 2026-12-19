"""意图分类（7 类）与检索配额：非每轮检索的第一层门槛。"""

from __future__ import annotations

import pytest

from intent.classifier import INTENTS, classify_intent
from intent.quota import DEFAULT_QUOTA, QuotaConfig


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("明天早上七点提醒我吃药", "约定"),
        ("我生日是五月三号", "事实"),
        ("我叫小明，你可以记住吗", "事实"),
        ("我最喜欢喝乌龙茶", "偏好"),
        ("今天真的很难过", "情绪"),
        ("早安，在吗", "日常"),
        ("帮我翻译一下这句话", "指令"),
        ("随便走走", "其他"),
    ],
)
def test_classifier_covers_seven_intents(text: str, expected: str) -> None:
    result = classify_intent(text)
    assert result.intent == expected
    assert result.intent in INTENTS
    assert 0.0 <= result.confidence <= 1.0


def test_greeting_and_unknown_are_not_retrieval_worthy() -> None:
    assert classify_intent("").needs_retrieval is False
    assert classify_intent("早安").needs_retrieval is False
    assert classify_intent("随便走走").needs_retrieval is False


def test_memory_related_intents_need_retrieval_and_get_quota() -> None:
    for text in ("明天提醒我吃药", "我的生日是五月三号", "我喜欢喝乌龙茶", "我今天很难过"):
        result = classify_intent(text)
        assert result.needs_retrieval is True, (text, result)
        assert DEFAULT_QUOTA.quota_for(result.intent) == 20  # 基础 15 + tag 5


def test_slots_capture_time_hint() -> None:
    result = classify_intent("明天早上七点提醒我吃药")
    assert result.slots.get("time") == "明天"


def test_quota_is_config_driven_and_can_be_lowered() -> None:
    custom = QuotaConfig(total=10, base=6, intent_tags=(("约定", 4),))
    assert custom.quota_for("约定") == 10
    assert custom.quota_for("事实") == 0  # 未配置 tag 的意图不检索
    assert DEFAULT_QUOTA.quota_for("日常") == 0
