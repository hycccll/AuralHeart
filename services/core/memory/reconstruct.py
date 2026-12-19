"""记忆重建：低 D 的相关记忆 → 模型按证据片段谨慎重述 → 追加 reconstructed_detail 新条目。

- 只读原记录；新内容作为新 MemoryRecord 追加，`refs` 指向原条目，原记录不动；
- Q_recon 目前用可解释的启发式：生成文本中被证据字符覆盖的比例 e 代入 e/(1+(1−e))；
- 触发条件由 `reconstruction_needed(candidate)` 决定（D 低 + 原始 remembered_fact）。
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

from emotion.feeling import strip_feeling_blocks
from memory.db import utc_now_iso
from memory.retrieval import Candidate
from memory.store import MemoryRecord, new_memory_id
from providers.sse import ModelChunk

if TYPE_CHECKING:
    from session.chat import ChatRuntime, StreamingProvider

logger = logging.getLogger(__name__)

#: D（细节可回忆度）低于此值时尝试重建；之后是否调用模型由调用方决定。
RECONSTRUCT_D_THRESHOLD = 0.35
MAX_RECONSTRUCTION_CHARS = 500
MAX_FRAGMENTS = 5


@dataclass(frozen=True, slots=True)
class ReconstructionDraft:
    content: str
    q_recon: float
    refs: tuple[str, ...]


class _ReconstructionProvider(Protocol):
    def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]: ...


def reconstruction_needed(candidate: Candidate) -> bool:
    """低细节 + 原始记得的记忆才重建；重建/推断条目不再二次重建。"""
    return candidate.source_tag == "remembered_fact" and candidate.detail < RECONSTRUCT_D_THRESHOLD


def fragments_for(record: MemoryRecord) -> list[str]:
    """按 F0（cap 到 5）取原文片段；至少返回整条原文。"""
    parts = [part.strip() for part in re.split(r"[。！？!?；;\n]+", record.content) if part.strip()]
    limit = max(1, min(record.f0, MAX_FRAGMENTS))
    return parts[:limit] or [record.content]


def q_recon_score(text: str, sources: Sequence[str]) -> float:
    """启发式 Q_recon：生成文本中被证据字符覆盖的比例 e → e/(1+(1−e))。"""
    text_chars = {char for char in text if char.isalnum()}
    if not text_chars:
        return 0.0
    evidence_chars: set[str] = set()
    for source in sources:
        evidence_chars.update(char for char in source if char.isalnum())
    overlap = len(text_chars & evidence_chars) / len(text_chars)
    inference = 1.0 - overlap
    return round(max(0.0, min(1.0, overlap / (1.0 + inference))), 3)


def build_reconstruction_messages(
    record: MemoryRecord, fragments: Sequence[str], context_text: str
) -> list[dict[str, object]]:
    system = (
        "你在帮澄音重建一段正在变模糊的记忆。只能依据给出的证据片段，不能编造具体细节；"
        "可以保留原意，用第一人称、简短中文写 1–2 句。拿不准时用「我好像记得」「大概」"
        "这类不确定口吻。不要写列表、解释、标题、感受自评块或系统提示，只输出重建后的记忆正文。"
    )
    evidence = "\n".join(f"- {fragment}" for fragment in fragments)
    user = (
        f"【原始记忆（细节已经模糊）】\n{record.content}\n\n"
        f"【证据片段（F={len(fragments)}）】\n{evidence}\n\n"
        f"【当前情境】\n{context_text.strip() or '（无）'}\n\n请重建："
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


async def reconstruct_memory(
    provider: _ReconstructionProvider,
    record: MemoryRecord,
    *,
    context_text: str = "",
) -> ReconstructionDraft:
    """调模型重建一条低 D 记忆；空输出抛 ValueError，HTTP/模型错误原样抛出由调用方降级。"""
    fragments = fragments_for(record)
    messages = build_reconstruction_messages(record, fragments, context_text)
    parts: list[str] = []
    async for chunk in provider.stream(messages, tools=None, params={"max_tokens": 220}):
        if chunk.text:
            parts.append(chunk.text)
    content = strip_feeling_blocks("".join(parts)).replace("|||", " ").strip()
    content = re.sub(r"\s+", " ", content).strip()
    if not content:
        raise ValueError("记忆重建返回空内容")
    content = content[:MAX_RECONSTRUCTION_CHARS].rstrip()
    return ReconstructionDraft(
        content=content,
        q_recon=q_recon_score(content, [record.content, *fragments]),
        refs=(record.id,),
    )


def make_reconstructed_record(
    record: MemoryRecord, draft: ReconstructionDraft, *, created_at: str
) -> MemoryRecord:
    """重建结果作为新条目追加（原条目不改；refs 指向原条目）。"""
    return MemoryRecord(
        id=new_memory_id(),
        session_id=record.session_id,
        content=draft.content,
        type=record.type,
        source_tag="reconstructed_detail",
        created_at=created_at,
        importance=record.importance,
        reasoning=f"Q_recon={draft.q_recon:.2f}",
        refs=draft.refs,
    )


async def maybe_reconstruct_candidate(
    candidate: Candidate,
    *,
    runtime: ChatRuntime,
    provider: StreamingProvider,
    context_text: str,
) -> tuple[Candidate, MemoryRecord | None]:
    """若候选满足重建条件则调模型并提交写回；失败时返回原候选（绝不中断回复）。"""
    if not reconstruction_needed(candidate):
        return candidate, None
    retriever = runtime.retriever
    writeback = runtime.writeback
    if retriever is None or writeback is None or not hasattr(retriever, "get_record"):
        return candidate, None
    record = retriever.get_record(candidate.id)
    if record is None:
        return candidate, None
    try:
        draft = await reconstruct_memory(provider, record, context_text=context_text)
        created_at = utc_now_iso()
        new_record = make_reconstructed_record(record, draft, created_at=created_at)
        writeback.submit(new_record)

        reflected = replace(
            candidate,
            id=new_record.id,
            content=new_record.content,
            source_tag="reconstructed_detail",
            created_at=created_at,
            importance=new_record.importance,
            detail=1.0,
            refs=draft.refs,
        )
        return reflected, new_record
    except Exception:
        logger.exception("记忆重建失败，保留原候选继续回复")
        return candidate, None
