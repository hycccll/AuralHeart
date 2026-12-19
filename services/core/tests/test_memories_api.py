"""记忆管理 HTTP API：按 session 列表、导出、用户主动删除。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from memory.db import Database
from memory.store import MemoryRecord, MemoryStore


def _store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(Database(tmp_path / "memories.db"))


def _record(
    memory_id: str, *, session_id: str = "s1", content: str = "她喜欢乌龙茶"
) -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        session_id=session_id,
        content=content,
        type="fact",
        source_tag="remembered_fact",
        created_at="2026-12-19T10:00:00+00:00",
        importance=0.8,
    )


def test_list_export_and_user_delete(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-1", content="她喜欢乌龙茶"))
    store.add(_record("mem-2", content="别的角色记忆", session_id="other"))
    app = create_app(memory_store=store)

    with TestClient(app) as client:
        listed = client.get("/memories", params={"session_id": "s1"})
        assert listed.status_code == 200
        body = listed.json()
        assert body["total"] == 1
        assert [item["id"] for item in body["memories"]] == ["mem-1"]
        assert body["memories"][0]["sourceTag"] == "remembered_fact"
        assert body["memories"][0]["content"] == "她喜欢乌龙茶"

        exported = client.get("/memories/export", params={"session_id": "s1"})
        assert exported.status_code == 200
        export_body = exported.json()
        assert export_body["sessionId"] == "s1"
        assert [item["id"] for item in export_body["memories"]] == ["mem-1"]

        deleted = client.delete("/memories/mem-1")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": "mem-1"}
        assert store.get("mem-1") is None
        assert client.delete("/memories/mem-1").status_code == 404
        # 没被删的其他 session 记忆仍在。
        assert store.get("mem-2") is not None
