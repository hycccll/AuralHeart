"""Layer 2 原文检索：在 messages 的全部原话里做无索引的轻量召回。

与 layer 1 的 ``memories`` 不同：这里不摘要、不抽取，返回整轮（turn）对话原文。
召回用查询的中文 bigram / 英文词覆盖率，按「分数降序 → 新近降序」排序。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from memory.sessions import ConversationStore, MessageRow

_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-z0-9_]{2,}")
_STOP_TERMS = frozenset(
    {
        "什么",
        "怎么",
        "我们",
        "你们",
        "他们",
        "这个",
        "那个",
        "一个",
        "可以",
        "还是",
        "就是",
        "因为",
        "所以",
        "但是",
        "是不",
        "不是",
        "没有",
        "有没",
    }
)
MAX_MESSAGES_PER_HIT = 8


@dataclass(frozen=True, slots=True)
class TranscriptHit:
    turn_id: str
    created_at: str
    score: float
    messages: tuple[MessageRow, ...]


def _normalize(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def query_terms(query: str) -> set[str]:
    """把查询切成可匹配的中文 bigram / 英文数字词；过滤最常见的虚词 bigram。"""
    lowered = query.casefold()
    terms = set(_ASCII_WORD.findall(lowered))
    for run in _CJK_RUN.findall(lowered):
        if len(run) == 1:
            terms.add(run)
        else:
            terms.update(run[index : index + 2] for index in range(len(run) - 1))
    return terms - _STOP_TERMS


def search_transcript(
    conversations: ConversationStore,
    session_id: str,
    query: str,
    *,
    limit: int = 3,
    exclude_turn_id: str | None = None,
) -> list[TranscriptHit]:
    """在全部原文消息中召回整轮对话；没有可匹配词或不足时返回空。"""
    terms = query_terms(query)
    if not terms:
        return []
    rows = conversations.all_messages(session_id, exclude_turn_id=exclude_turn_id)
    groups: dict[str, list[MessageRow]] = {}
    for row in rows:
        key = row.turn_id or f"message:{row.id}"
        groups.setdefault(key, []).append(row)

    hits: list[TranscriptHit] = []
    for key, group in groups.items():
        joined = "\n".join(_normalize(message.content) for message in group)
        matched = sum(1 for term in terms if term in joined)
        if matched == 0:
            continue
        hits.append(
            TranscriptHit(
                turn_id=key,
                created_at=group[0].created_at,
                score=round(matched / len(terms), 4),
                messages=tuple(group[:MAX_MESSAGES_PER_HIT]),
            )
        )
    hits.sort(key=lambda hit: hit.created_at, reverse=True)
    hits.sort(key=lambda hit: hit.score, reverse=True)
    return hits[: max(1, limit)]
