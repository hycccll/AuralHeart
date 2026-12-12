"""emotion 包：feeling 解析（T5-1）与后续 PersonModel / 规则 / projection。

当前提供 :class:`emotion.feeling.FeelingsParser`：流式截获并剥离
``<!--feeling {...}-->``，保证 feeling 原文默认不进聊天区。
"""

from emotion.feeling import (
    CLOSE_MARKER,
    MAX_BLOCK_CHARS,
    OPEN_MARKER,
    FeelingParser,
    FeelingsParser,
    parse_feeling_json,
    strip_feeling_blocks,
)

__all__ = [
    "CLOSE_MARKER",
    "MAX_BLOCK_CHARS",
    "OPEN_MARKER",
    "FeelingParser",
    "FeelingsParser",
    "parse_feeling_json",
    "strip_feeling_blocks",
]
