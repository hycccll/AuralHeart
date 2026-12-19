"""真实 Chroma 冒烟：本机模型缓存存在时才跑；没有模型的环境自动 skip。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory.semantic import ChromaSemanticIndex
from memory.store import MemoryRecord

MODEL_DIR = Path.home() / ".cache" / "chroma" / "onnx_models" / "all-MiniLM-L6-v2" / "onnx"


def test_chroma_semantic_index_roundtrip(tmp_path: Path) -> None:
    if not (MODEL_DIR / "model.onnx").exists():
        pytest.skip("本机没有 Chroma ONNX embedding 模型缓存")
    pytest.importorskip("chromadb")
    created = datetime(2026, 12, 19, 10, 0, tzinfo=UTC).isoformat()
    records = [
        MemoryRecord(
            id="mem-1",
            session_id="s1",
            content="她说下周三要去面试",
            type="fact",
            source_tag="remembered_fact",
            created_at=created,
        ),
        MemoryRecord(
            id="mem-2",
            session_id="s1",
            content="晚上一起吃了火锅",
            type="event",
            source_tag="remembered_fact",
            created_at=created,
        ),
        MemoryRecord(
            id="mem-other",
            session_id="other",
            content="别人的秘密",
            type="fact",
            source_tag="remembered_fact",
            created_at=created,
        ),
    ]
    index = ChromaSemanticIndex(tmp_path / "chroma")
    index.sync(records)
    scores = index.query("找工作的事情", "s1", n_results=5)

    assert "mem-1" in scores
    assert "mem-other" not in scores
    assert max(scores, key=lambda key: scores[key]) == "mem-1"
