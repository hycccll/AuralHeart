"""保守 token 估算：只用标准库，后续可换成 tiktoken / Qwen tokenizer。

只用于上下文预算与压缩目标；不写回任何记忆或消息原文。中日韩字符按 1:1
估算，其他字符约 4:1，再乘 1.15 安全余量；每条消息加固定格式开销。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

_CJK_START = 0x2E80
_SAFETY_NUM = 115
_SAFETY_DEN = 100
MESSAGE_OVERHEAD_TOKENS = 4


def estimate_tokens(text: str) -> int:
    """估算一段文本的 token 数（空串为 0）。"""
    if not text:
        return 0
    cjk = sum(1 for char in text if ord(char) >= _CJK_START)
    other = len(text) - cjk
    raw = cjk + (other + 3) // 4
    return max(1, (raw * _SAFETY_NUM + _SAFETY_DEN - 1) // _SAFETY_DEN)


def estimate_message_tokens(message: Mapping[str, Any]) -> int:
    """一条 chat message 的估算（正文 + 角色/分隔开销）。"""
    return estimate_tokens(str(message.get("content", ""))) + MESSAGE_OVERHEAD_TOKENS


def estimate_messages_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    """整组消息的估算总量。"""
    return sum(estimate_message_tokens(message) for message in messages)
