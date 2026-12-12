"""T5-1 FeelingParser 测试：流式剥离、跨 chunk 分片、非法 JSON 兜底、debug 透出。

运行（在 services/core 下）::

    uv run pytest -q tests/test_feeling_parser.py
"""

from __future__ import annotations

import json

from emotion.feeling import (
    MAX_BLOCK_CHARS,
    FeelingParser,
    FeelingsParser,
    parse_feeling_json,
    strip_feeling_blocks,
)
from protocol import Feeling

FEELING_PAYLOAD: dict[str, object] = {
    "emotion": "calm",
    "trust": 0.8,
    "attachment": 0.7,
    "security": 0.6,
    "connection": 0.9,
}
FEELING_JSON = json.dumps(FEELING_PAYLOAD)
VALID_BLOCK = f"<!--feeling {FEELING_JSON}-->"


def _block(emotion: str, score: float) -> str:
    """构造一个合法 feeling 块（四分量同值，便于区分不同块）。"""
    payload = {
        "emotion": emotion,
        "trust": score,
        "attachment": score,
        "security": score,
        "connection": score,
    }
    return f"<!--feeling {json.dumps(payload)}-->"


def _feed(chunks: list[str]) -> tuple[str, FeelingsParser]:
    parser = FeelingsParser()
    visible = "".join(parser.push(chunk) for chunk in chunks)
    return visible, parser


# ---------------------------------------------------------------------------
# 基本剥离与解析
# ---------------------------------------------------------------------------


def test_single_chunk_block_is_stripped_and_parsed() -> None:
    visible, parser = _feed([f"你好{VALID_BLOCK}世界"])

    assert visible == "你好世界"
    feeling = parser.finish()
    assert isinstance(feeling, Feeling)
    assert feeling.emotion == "calm"
    assert feeling.trust == 0.8
    assert parser.parse_failures == 0


def test_block_split_across_chunks_never_leaks() -> None:
    """逐字符送入（标记、JSON、结束标记都被切开）也不泄漏 feeling。"""
    text = f"先说一句{VALID_BLOCK}再说一句"

    visible, parser = _feed(list(text))

    assert visible == "先说一句再说一句"
    assert "feeling" not in visible
    assert "trust" not in visible
    assert isinstance(parser.finish(), Feeling)


def test_marker_split_across_chunks_is_held_back() -> None:
    chunks = [
        "你好<!-",
        '-feeling {"emotion":"happy",',
        '"trust":0.5,"attachment":0.6,',
        '"security":0.6,"connection":0.7}--',
        ">世界",
    ]

    visible, parser = _feed(chunks)

    assert visible == "你好世界"
    feeling = parser.finish()
    assert feeling is not None
    assert feeling.emotion == "happy"


def test_multiple_blocks_last_one_wins_text_between_kept() -> None:
    first = _block("sad", 0.2)
    second = _block("happy", 0.9)

    visible, parser = _feed([f"A{first}中间{second}B"])

    assert visible == "A中间B"
    feeling = parser.finish()
    assert feeling is not None
    assert feeling.emotion == "happy"


# ---------------------------------------------------------------------------
# 兜底：非法 JSON / 字段不合法 / 未闭合块
# ---------------------------------------------------------------------------


def test_invalid_json_block_is_dropped_without_leaking() -> None:
    visible, parser = _feed(["你好", "<!--feeling {not json}-->", "世界"])

    assert visible == "你好世界"
    assert "not json" not in visible
    assert parser.parse_failures == 1
    assert parser.finish() is None


def test_invalid_field_block_is_dropped_without_leaking() -> None:
    bad = '<!--feeling {"emotion":"calm"}-->'  # 四分量缺失
    out_of_range = _block("calm", 1.5)  # 取值越界，pydantic 拒绝

    visible, parser = _feed(["A", bad, out_of_range, "B"])

    assert visible == "AB"
    assert parser.parse_failures == 2
    assert parser.finish() is None


def test_unclosed_block_is_dropped_at_finish() -> None:
    visible, parser = _feed(['先说话<!--feeling {"emotion":"calm","trust":0.1'])

    assert visible == "先说话"
    assert parser.has_pending is True
    assert parser.finish() is None
    assert parser.parse_failures == 1
    assert parser.trailing_text == ""
    assert "trust" not in visible


def test_overlong_block_is_dropped_without_leaking() -> None:
    payload = "a" * (MAX_BLOCK_CHARS + 100)
    visible, parser = _feed([f"<!--feeling {payload}-->结束"])

    assert visible == "结束"
    assert parser.parse_failures == 1


# ---------------------------------------------------------------------------
# 正文不丢：被扣住的前缀/尾巴在 finish 后交还
# ---------------------------------------------------------------------------


def test_pending_marker_prefix_is_flushed_as_text() -> None:
    parser = FeelingsParser()

    assert parser.push("价格 <") == "价格 "
    assert parser.finish() is None
    assert parser.trailing_text == "<"


def test_ordinary_angle_brackets_survive() -> None:
    visible, parser = _feed(["1 < 2 且 3 > 2"])

    assert visible == "1 < 2 且 3 > 2"
    assert parser.finish() is None
    assert parser.parse_failures == 0


# ---------------------------------------------------------------------------
# debug.showRawFeeling 透出
# ---------------------------------------------------------------------------


def test_raw_block_exposed_only_when_debug_enabled() -> None:
    default_parser = FeelingsParser()
    debug_parser = FeelingsParser(show_raw_feeling=True)

    default_visible = default_parser.push(f"你好{VALID_BLOCK}世界")
    debug_visible = debug_parser.push(f"你好{VALID_BLOCK}世界")

    # 两种模式聊天正文都必须是剥离后的文本。
    assert default_visible == "你好世界"
    assert debug_visible == "你好世界"
    assert default_parser.raw_blocks == ()
    assert len(debug_parser.raw_blocks) == 1
    assert "calm" in debug_parser.raw_blocks[0]


# ---------------------------------------------------------------------------
# 单次剥离 / JSON 宽容解析 / alias / reset
# ---------------------------------------------------------------------------


def test_strip_feeling_blocks_convenience() -> None:
    assert strip_feeling_blocks(f"你好{VALID_BLOCK}世界") == "你好世界"


def test_marker_is_case_insensitive() -> None:
    block = f"<!--FEELING {FEELING_JSON}-->"

    visible, parser = _feed([f"你好{block}世界"])

    assert visible == "你好世界"
    assert parser.finish() is not None


def test_parse_feeling_json_tolerates_fence_and_extra_fields() -> None:
    payload = {**FEELING_PAYLOAD, "confidence": 0.4}
    fenced = "```json\n" + json.dumps(payload) + "\n```"

    feeling = parse_feeling_json(fenced)

    assert feeling is not None
    assert feeling.emotion == "calm"


def test_parse_feeling_json_rejects_out_of_range() -> None:
    payload = {**FEELING_PAYLOAD, "trust": 1.5}

    assert parse_feeling_json(json.dumps(payload)) is None


def test_feeling_parser_alias() -> None:
    assert FeelingParser is FeelingsParser


def test_reset_drops_pending_state() -> None:
    parser = FeelingsParser()
    assert parser.push('你好<!--feeling {"emotion":') == "你好"

    parser.reset()

    assert parser.has_pending is False
    assert parser.push("重新开始") == "重新开始"
    assert parser.finish() is None


def test_empty_chunk_is_noop() -> None:
    parser = FeelingsParser()

    assert parser.push("") == ""
    assert parser.finish() is None
    assert parser.has_pending is False
