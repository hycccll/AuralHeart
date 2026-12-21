"""L3 记忆检索的稳定契约（供以后整块替换记忆系统）。

聊天与上下文装配只依赖 :class:`MemoryRetrieverLike.retrieve`：
- 返回 :class:`Candidate` 序列，至少含 id / content / type / 来源 / 时间 / score；
- 结果必须由实现方自己做 ``session_id`` 隔离与必要性判断（无命中返回空列表）。
- ``mark_injected``（记召回、触发压制）和 ``get_record``（重建时取原文）是可选能力，
  用下面的 helper 探测；新系统没有它们时聊天照常、记忆重建/压制自然跳过，不会报错。

本模块只定义形状，不包含任何检索实现（旧实现仍在 ``memory.retrieval``）。
"""

from __future__ import annotations

import contextlib
import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast, runtime_checkable

from memory.store import MemoryRecord


@dataclass(frozen=True, slots=True)
class Candidate:
    """一条检索候选（B7 上下文装配按 score/来源渲染）。"""

    id: str
    content: str
    type: str
    source_tag: str
    created_at: str
    importance: float
    score: float
    #: 读取时派生的细节可回忆度；低于重建阈值时在装配前尝试重建。
    detail: float = 1.0
    refs: tuple[str, ...] = ()


@runtime_checkable
class MemoryRetrieverLike(Protocol):
    """可替换的记忆检索器最小面（L3 注入 + memory.search 工具共用）。

    ``intent`` / ``k`` 是上层会传的可选关键字。实现可以自己再加 keyword-only 参数
    （例如 ``now`` / ``bypass_suppression``），但不要要求调用方必须传。
    """

    def retrieve(
        self,
        query: str,
        session_id: str,
        intent: str | None = None,
        k: int = 5,
    ) -> Sequence[Candidate]: ...


@runtime_checkable
class SupportsMarkInjected(Protocol):
    """可选能力：把这些候选真的注入上下文时调用（旧系统用它写压制）。"""

    def mark_injected(self, memory_ids: Sequence[str], now: datetime | None = None) -> None: ...


@runtime_checkable
class SupportsGetRecord(Protocol):
    """可选能力：按 id 取原文记录（重建需要）；新系统不实现时自动跳过重建。"""

    def get_record(self, memory_id: str) -> MemoryRecord | None: ...


def mark_injected(
    retriever: MemoryRetrieverLike,
    memory_ids: Sequence[str],
    now: datetime | None = None,
) -> None:
    """若检索器支持 ``mark_injected`` 就调用；不支持时静默跳过。"""
    if not isinstance(retriever, SupportsMarkInjected):
        return
    if now is None:
        retriever.mark_injected(memory_ids)
    else:
        retriever.mark_injected(memory_ids, now)


def get_record(retriever: MemoryRetrieverLike, memory_id: str) -> MemoryRecord | None:
    """若检索器支持 ``get_record`` 就取原记录；不支持时返回 None。"""
    if not isinstance(retriever, SupportsGetRecord):
        return None
    return retriever.get_record(memory_id)


def retrieve_for_tool(
    retriever: MemoryRetrieverLike,
    query: str,
    session_id: str,
    *,
    k: int,
    bypass_suppression: bool = True,
) -> list[Candidate]:
    """``memory.search`` 工具入口：可选 bypass 能力不支持时退化为普通 retrieve。

    显式工具检索在旧实现里不受「刚回忆压制」限制；新实现若没有这个 keyword 参数，
    仍然能用最小 retrieve 接口被工具调用。
    """
    fn = retriever.retrieve
    parameters: Mapping[str, inspect.Parameter] = {}
    with contextlib.suppress(TypeError, ValueError):
        parameters = inspect.signature(fn).parameters
    accepts_bypass = "bypass_suppression" in parameters or any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )
    if accepts_bypass and bypass_suppression:
        call = cast(Callable[..., Sequence[Candidate]], fn)
        return list(call(query, session_id, k=k, bypass_suppression=True))
    return list(fn(query, session_id, k=k))
