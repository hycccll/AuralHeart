"""Layer 2 原文检索：FTS5 trigram 候选 + turn 覆盖率重排。

与 layer 1 的 ``memories`` 不同：这里不摘要、不抽取，返回整轮（turn）对话原文。
- 查询 ≥3 字：生成相邻 3-gram OR 的 FTS5 MATCH，先取 BM25 候选消息（≤200）；
- 候选按 ``turn_id`` 聚合后用 query_terms 的覆盖率打分；只对命中的前几轮回表取整轮原文；
- 查询 <3 字（trigram 无法匹配）：退回全量扫描（个人规模的短查询仍可召回）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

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
FTS_CANDIDATE_LIMIT = 200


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


def fts_match_expr(query: str) -> str | None:
    """≥3 字才可走 trigram；返回给 FTS5 MATCH 的 3-gram OR 表达式。"""
    normalized = _normalize(query)
    if len(normalized) < 3:
        return None
    grams = {normalized[index : index + 3] for index in range(len(normalized) - 2)}
    return " OR ".join('"' + gram.replace('"', '""') + '"' for gram in sorted(grams))


def _groups(rows: list[MessageRow]) -> dict[str, list[MessageRow]]:
    groups: dict[str, list[MessageRow]] = {}
    for row in rows:
        key = row.turn_id or f"message:{row.id}"
        groups.setdefault(key, []).append(row)
    return groups


def _score_groups(groups: dict[str, list[MessageRow]], terms: set[str]) -> list[TranscriptHit]:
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
    return hits


def search_transcript(
    conversations: ConversationStore,
    session_id: str,
    query: str,
    *,
    limit: int = 3,
    exclude_turn_id: str | None = None,
) -> list[TranscriptHit]:
    """在该 session 原文 turn 中召回；没有可匹配词或不足时返回空。"""
    terms = query_terms(query)
    if not terms:
        return []
    limit = max(1, limit)
    match_expr = fts_match_expr(query)
    if match_expr is None:
        rows = conversations.all_messages(session_id, exclude_turn_id=exclude_turn_id)
        return _score_groups(_groups(rows), terms)[:limit]

    conversations.ensure_transcript_index()
    candidate_ids = conversations.search_message_ids_fts(
        session_id,
        match_expr,
        exclude_turn_id=exclude_turn_id,
        limit=FTS_CANDIDATE_LIMIT,
    )
    candidates = conversations.messages_by_ids(candidate_ids)
    hits = _score_groups(_groups(candidates), terms)[:limit]
    if not hits:
        return []

    # 候选（FTS 命中的消息）只用于排序；对外返回整轮原文。
    turn_ids = [hit.turn_id for hit in hits if not hit.turn_id.startswith("message:")]
    full_rows = conversations.messages_for_turns(session_id, turn_ids)
    by_turn: dict[str, list[MessageRow]] = {}
    for row in full_rows:
        by_turn.setdefault(row.turn_id or "", []).append(row)
    return [
        replace(
            hit,
            messages=tuple(by_turn.get(hit.turn_id, list(hit.messages))[:MAX_MESSAGES_PER_HIT]),
        )
        for hit in hits
    ]
