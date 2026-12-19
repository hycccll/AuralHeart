"""超窗口时的逐层压缩：优先用当前模型做摘要，未注入摘要器时用抽取式兜底。

压缩只作用于**本轮 prompt 的临时表示**，不改数据库里的原文与记忆。
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from context.tokens import estimate_tokens
from providers.sse import ModelChunk

Summarizer = Callable[[str, int], Awaitable[str]]


class SummaryProvider(Protocol):
    """摘要调用只需要流式 chat 接口。"""

    def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]: ...


SUMMARY_PREFIX = "（摘要）"
MIN_SUMMARY_TOKENS = 64

_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_KEY_HINTS = re.compile(
    r"\d|年|月|日|点|周|星期|[“”\"「」]|记住|约定|喜欢|不喜欢|叫|名字|不要|必须|答应|承诺"
)


def extractive_summary(text: str, max_tokens: int) -> str:
    """无模型时的兜底压缩：按句子抽取首尾与关键句，保留原顺序。"""
    stripped = text.strip()
    if not stripped:
        return ""
    if max_tokens <= 0:
        return ""
    if estimate_tokens(stripped) <= max_tokens:
        return stripped

    sentences = [part.strip() for part in _SENTENCE_RE.findall(stripped) if part.strip()]
    if len(sentences) <= 1:
        return _cut_to_tokens(stripped, max_tokens)

    budget = max_tokens - estimate_tokens(SUMMARY_PREFIX)
    if budget <= 0:
        return ""
    scored: list[tuple[float, int, str]] = []
    for index, sentence in enumerate(sentences):
        score = 0.0
        if index == 0 or index == len(sentences) - 1:
            score += 3.0
        if _KEY_HINTS.search(sentence):
            score += 2.0
        score -= max(0, len(sentence) - 80) / 200
        scored.append((score, index, sentence))

    chosen: set[int] = set()
    used = 0
    for _score, index, sentence in sorted(scored, key=lambda item: (-item[0], item[1])):
        cost = estimate_tokens(sentence)
        if used + cost <= budget:
            chosen.add(index)
            used += cost
    if not chosen:
        return _cut_to_tokens(stripped, max_tokens)
    return SUMMARY_PREFIX + "".join(
        sentence for index, sentence in enumerate(sentences) if index in chosen
    )


def _cut_to_tokens(text: str, max_tokens: int) -> str:
    """兜底到只剩一句时按 token 预算收尾（尽力而为，非正常路径）。"""
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle]) <= max_tokens:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip()


async def summarize_text(text: str, target_tokens: int, summarize: Summarizer | None) -> str:
    """优先用注入的摘要器；结果仍超目标或为空时用抽取式兜底收紧。"""
    if summarize is None:
        return extractive_summary(text, target_tokens)
    result = (await summarize(text, target_tokens) or "").strip()
    if not result:
        return extractive_summary(text, target_tokens)
    if estimate_tokens(result) > target_tokens:
        return extractive_summary(result, target_tokens)
    return result


def _summary_system_prompt(target_tokens: int) -> str:
    return (
        "你是对话记忆压缩器。把下面内容压缩成简明中文摘要，控制在约 "
        f"{target_tokens} tokens 以内。保留人物称呼、事实、偏好、时间、约定、"
        "未完成事项和重要情绪；如果原文有 [时间][来源][重要度] 标记请保留；"
        "不要编造，不要评论，只输出摘要正文。"
    )


def make_model_summarizer(provider: SummaryProvider) -> Summarizer:
    """超窗时用同一个模型做一次摘要调用（非流式收集，不进聊天区）。"""

    async def summarize(text: str, target_tokens: int) -> str:
        params: dict[str, object] = {"max_tokens": max(256, min(target_tokens, 8192))}
        prompt: list[dict[str, object]] = [
            {"role": "system", "content": _summary_system_prompt(target_tokens)},
            {"role": "user", "content": text},
        ]
        parts: list[str] = []
        async for chunk in provider.stream(prompt, tools=None, params=params):
            if chunk.text:
                parts.append(chunk.text)
        return "".join(parts).strip()

    return summarize
