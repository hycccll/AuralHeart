"""L1 记忆检索黄金评测集 runner。

用法（在 services/core 下）::

    .venv\\Scripts\\python.exe -m evals.memory_retrieval.runner
    .venv\\Scripts\\python.exe -m evals.memory_retrieval.runner --semantic --json out.json

评测是只读的：数据集里的 memories 会插入临时 SQLite，不改生产库；也不会调用 mark_injected。
以后换成新记忆系统，只要把 ``evaluate_golden(data, retriever)`` 的 retriever 换成实现
``memory.retrieval_contract.MemoryRetrieverLike`` 的对象即可，题目与指标不用变。
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from memory.db import Database
from memory.retrieval import MemoryRetriever
from memory.retrieval_contract import Candidate, MemoryRetrieverLike
from memory.semantic import ChromaSemanticIndex
from memory.store import MemoryRecord, MemoryStore

DEFAULT_GOLDEN = Path(__file__).with_name("golden_v1.json")
REQUIRED_MEMORY_FIELDS = ("id", "session_id", "content", "type", "source_tag", "created_at")
REQUIRED_QUERY_FIELDS = ("id", "query", "category", "expected_ids", "related_ids")


@dataclass(frozen=True, slots=True)
class GoldenSet:
    name: str
    frozen_now: datetime
    memories: tuple[dict[str, Any], ...]
    queries: tuple[dict[str, Any], ...]


def load_golden(path: str | Path = DEFAULT_GOLDEN) -> GoldenSet:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_golden(data)


def validate_golden(data: dict[str, Any]) -> GoldenSet:
    """基本 schema/引用自检；抛 ValueError 带明确原因，避免坏题静默跑出假分。"""
    if not isinstance(data, dict):
        raise ValueError("golden dataset 必须是 JSON object")
    memories = data.get("memories")
    queries = data.get("queries")
    if not isinstance(memories, list) or not isinstance(queries, list):
        raise ValueError("需要 memories / queries 数组")
    if not memories or not queries:
        raise ValueError("memories / queries 不能为空")
    memory_ids: set[str] = set()
    for i, memory in enumerate(memories):
        if not isinstance(memory, dict):
            raise ValueError(f"memories[{i}] 必须是 object")
        missing = [field for field in REQUIRED_MEMORY_FIELDS if not memory.get(field)]
        if missing:
            raise ValueError(f"memories[{i}] 缺字段: {missing}")
        memory_id = str(memory["id"])
        if memory_id in memory_ids:
            raise ValueError(f"重复 memory id: {memory_id}")
        memory_ids.add(memory_id)

    query_ids: set[str] = set()
    for i, query in enumerate(queries):
        if not isinstance(query, dict):
            raise ValueError(f"queries[{i}] 必须是 object")
        missing = [field for field in REQUIRED_QUERY_FIELDS if field not in query]
        if missing:
            raise ValueError(f"queries[{i}] 缺字段: {missing}")
        qid = str(query["id"])
        if qid in query_ids:
            raise ValueError(f"重复 query id: {qid}")
        query_ids.add(qid)
        for field in ("expected_ids", "related_ids"):
            if not isinstance(query[field], list):
                raise ValueError(f"{qid}.{field} 必须是数组")
            unknown = sorted(set(map(str, query[field])) - memory_ids)
            if unknown:
                raise ValueError(f"{qid}.{field} 引用了不存在的 memory id: {unknown}")
        if set(query["expected_ids"]) & set(query["related_ids"]):
            raise ValueError(f"{qid}: expected_ids 与 related_ids 不应重叠")
        # 正例的 expected 必须属于 query 自己的 session。
        memories_by_id = {str(m["id"]): m for m in memories}
        for expected_id in query["expected_ids"]:
            expected_session = memories_by_id[str(expected_id)]["session_id"]
            if expected_session != query.get("session_id", "eval-main"):
                raise ValueError(f"{qid}: expected_id {expected_id} 不在 query 的 session 内")
    try:
        frozen_now = datetime.fromisoformat(str(data["frozen_now"]))
    except (KeyError, ValueError) as exc:
        raise ValueError("frozen_now 必须是 ISO datetime") from exc
    return GoldenSet(
        name=str(data.get("name", "memory-retrieval-golden")),
        frozen_now=frozen_now,
        memories=tuple(memories),
        queries=tuple(queries),
    )


@contextmanager
def evaluation_store(dataset: GoldenSet) -> Iterator[MemoryStore]:
    """临时 SQLite 中装入数据集语料（不改生产库）。"""
    with tempfile.TemporaryDirectory(prefix="auralheart-mem-eval-") as tempdir:
        store = MemoryStore(Database(Path(tempdir) / "eval.db"))
        for memory in dataset.memories:
            allowed = {
                "id",
                "session_id",
                "content",
                "type",
                "source_tag",
                "created_at",
                "importance",
                "reasoning",
                "feeling",
                "refs",
                "s",
                "d0",
                "e0",
                "c",
                "i",
                "f0",
                "last_recalled_at",
                "recall_count",
            }
            payload = {key: value for key, value in memory.items() if key in allowed}
            store.add(MemoryRecord(**payload))
        yield store


def _accepts_now(retriever: MemoryRetrieverLike) -> bool:
    """仅旧 MemoryRetriever 可能有历史 now 参数；没有就按实现自己的时钟走。"""
    import inspect

    try:
        return "now" in inspect.signature(retriever.retrieve).parameters
    except (TypeError, ValueError):
        return False


def _one_query(
    retriever: MemoryRetrieverLike,
    query: dict[str, Any],
    *,
    now: datetime | None,
) -> dict[str, Any]:
    k = int(query.get("k", 5))
    expected = [str(item) for item in query.get("expected_ids", [])]
    related = [str(item) for item in query.get("related_ids", [])]
    allowed = set(expected) | set(related)
    started = time.perf_counter()
    if now is not None and _accepts_now(retriever):
        call = cast(Callable[..., Sequence[Candidate]], retriever.retrieve)
        raw = call(str(query["query"]), str(query.get("session_id", "eval-main")), k=k, now=now)
    else:
        raw = retriever.retrieve(
            str(query["query"]), str(query.get("session_id", "eval-main")), k=k
        )
    latency_ms = (time.perf_counter() - started) * 1000.0
    candidates = list(raw)
    returned = [str(candidate.id) for candidate in candidates][:k]
    expected_set = set(expected)
    hits = [memory_id for memory_id in returned if memory_id in expected_set]
    first_rank = next(
        (rank for rank, memory_id in enumerate(returned, start=1) if memory_id in expected_set),
        None,
    )
    positive = bool(expected_set)
    return {
        "id": str(query["id"]),
        "category": str(query.get("category", "uncategorized")),
        "query": str(query["query"]),
        "k": k,
        "session_id": str(query.get("session_id", "eval-main")),
        "expected_ids": expected,
        "related_ids": related,
        "returned_ids": returned,
        "returned_contents": [
            {"id": str(c.id), "content": c.content, "score": round(float(c.score), 6)}
            for c in candidates[:k]
        ],
        "recall": (len(set(hits)) / len(expected_set)) if positive else None,
        "hit": (1.0 if hits else 0.0) if positive else None,
        "full_recall": (1.0 if expected_set <= set(returned) else 0.0) if positive else None,
        "mrr": (1.0 / first_rank) if first_rank is not None else (0.0 if positive else None),
        "expected_hits": hits,
        "false_positive_ids": [memory_id for memory_id in returned if memory_id not in allowed],
        "latency_ms": latency_ms,
    }


def _mean(values: list[float | None]) -> float:
    concrete = [float(value) for value in values if value is not None]
    return sum(concrete) / len(concrete) if concrete else 0.0


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * fraction) - 1))
    return ordered[index]


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    positives = [row for row in rows if row["expected_ids"]]
    negatives = [row for row in rows if not row["expected_ids"]]
    returned_total = sum(len(row["returned_ids"]) for row in rows)
    false_positive_total = sum(len(row["false_positive_ids"]) for row in rows)
    latencies = sorted(float(row["latency_ms"]) for row in rows)
    summary: dict[str, Any] = {
        "n_queries": len(rows),
        "n_positive": len(positives),
        "n_negative": len(negatives),
        "recall_at_k": round(_mean([row["recall"] for row in positives]), 4),
        "hit_at_k": round(_mean([row["hit"] for row in positives]), 4),
        "full_recall_at_k": round(_mean([row["full_recall"] for row in positives]), 4),
        "mrr_at_k": round(_mean([row["mrr"] for row in positives]), 4),
        "false_positive_ids_total": false_positive_total,
        "returned_ids_total": returned_total,
        "false_positive_rate": round(false_positive_total / returned_total, 4)
        if returned_total
        else 0.0,
        "negative_any_return_rate": round(
            sum(1 for row in negatives if row["returned_ids"]) / len(negatives), 4
        )
        if negatives
        else 0.0,
        "latency_ms_mean": round(statistics.fmean(latencies), 3) if latencies else 0.0,
        "latency_ms_p50": round(_percentile(latencies, 0.50), 3),
        "latency_ms_p95": round(_percentile(latencies, 0.95), 3),
    }
    by_category: dict[str, Any] = {}
    categories = sorted({str(row["category"]) for row in rows})
    for category in categories:
        group = [row for row in rows if row["category"] == category]
        pos = [row for row in group if row["expected_ids"]]
        group_returned = sum(len(row["returned_ids"]) for row in group)
        group_fp = sum(len(row["false_positive_ids"]) for row in group)
        by_category[category] = {
            "n": len(group),
            "recall_at_k": round(_mean([row["recall"] for row in pos]), 4),
            "mrr_at_k": round(_mean([row["mrr"] for row in pos]), 4),
            "false_positive_rate": round(group_fp / group_returned, 4) if group_returned else 0.0,
        }
    summary["by_category"] = by_category
    return summary


def evaluate_golden(
    dataset: GoldenSet,
    retriever: MemoryRetrieverLike,
    *,
    label: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """对给定 retriever 跑完整黄金集；返回可直接 json.dump 的 report。"""
    frozen_now = now if now is not None else dataset.frozen_now
    rows = [_one_query(retriever, query, now=frozen_now) for query in dataset.queries]
    return {
        "dataset": dataset.name,
        "label": label,
        "frozen_now": frozen_now.isoformat(),
        "summary": _aggregate(rows),
        "queries": rows,
    }


@contextmanager
def _retriever_for(store: MemoryStore, *, semantic: bool) -> Iterator[MemoryRetriever]:
    if not semantic:
        yield MemoryRetriever(store)
        return
    # Windows 上 Chroma 的 PersistentClient 会持有 sqlite/leveldb 句柄到进程结束，
    # 正常 cleanup 会 PermissionError；临时目录允许清理失败（保留下来由系统回收），
    # 不影响评测结果。
    with tempfile.TemporaryDirectory(
        prefix="auralheart-mem-eval-chroma-", ignore_cleanup_errors=True
    ) as chroma_dir:
        index = ChromaSemanticIndex(Path(chroma_dir) / "chroma")
        retriever = MemoryRetriever(store, semantic=index)
        # Sync 发生在第一次 retrieve；Chroma/模型失败会由 MemoryRetriever 记 warning 并退回
        # keyword，不抛出。目录必须活到整个评测结束。
        yield retriever


def _print_report(report: dict[str, Any], *, show_queries: bool = False) -> None:
    summary = report["summary"]
    print(f"== {report['dataset']} [{report.get('label') or 'baseline'}] ==")
    print(
        "queries={n_queries} (pos={n_positive}, neg={n_negative}) "
        "recall@k={recall_at_k:.3f} hit@k={hit_at_k:.3f} full={full_recall_at_k:.3f} "
        "mrr={mrr_at_k:.3f} fp_rate={false_positive_rate:.3f} "
        "neg_any={negative_any_return_rate:.3f} "
        "latency p50/p95={latency_ms_p50:.1f}/{latency_ms_p95:.1f}ms".format(**summary)
    )
    for category, row in summary["by_category"].items():
        print(
            f"  {category:12s} n={row['n']:2d} recall={row['recall_at_k']:.3f} "
            f"mrr={row['mrr_at_k']:.3f} fp={row['false_positive_rate']:.3f}"
        )
    if show_queries:
        for row in report["queries"]:
            print(
                f"- {row['id']} [{row['category']}] {row['query']!r} → {row['returned_ids']} "
                f"(expected {row['expected_ids']}, hit={row['hit']})"
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument(
        "--semantic",
        action="store_true",
        help="接真实 BGE-small-zh + Chroma 语义索引跑混合检索（缺模型时自动退回 keyword）",
    )
    parser.add_argument("--json", type=Path, default=None, help="把完整 report 写入 JSON 文件")
    parser.add_argument("--show-queries", action="store_true", help="打印每道题的返回 id")
    args = parser.parse_args(argv)
    dataset = load_golden(args.golden)
    with (
        evaluation_store(dataset) as store,
        _retriever_for(store, semantic=args.semantic) as retriever,
    ):
        label = "hybrid(BGE+Chroma)" if args.semantic else "keyword-only"
        report = evaluate_golden(dataset, retriever, label=label)
    _print_report(report, show_queries=args.show_queries)
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"report → {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
