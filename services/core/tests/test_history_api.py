"""聊天历史分页：按 turn 取最近 N 轮、稳定 rowid 游标、HTTP 接口。"""

from __future__ import annotations

from pathlib import Path

from memory.db import Database
from memory.sessions import ConversationStore
from session.chat import ChatRuntime
from tests import support_chat


def _seed(store: ConversationStore) -> None:
    for index in range(1, 6):
        store.add_message("char-001", "user", f"用户第{index}句", turn_id=f"turn-{index}")
        store.add_message("char-001", "assistant", f"回复第{index}句", turn_id=f"turn-{index}")
    store.add_message("char-001", "assistant", "回复第5句的第二条", turn_id="turn-5")
    store.add_message("char-002", "user", "别的会话", turn_id="turn-other")


def test_history_page_paginates_whole_turns_without_gaps(tmp_path: Path) -> None:
    store = ConversationStore(Database(tmp_path / "history.db"))
    _seed(store)

    first = store.history_page("char-001", limit_turns=2)
    assert [message.content for message in first.messages] == [
        "用户第4句",
        "回复第4句",
        "用户第5句",
        "回复第5句",
        "回复第5句的第二条",
    ]
    assert first.has_more is True and first.next_cursor is not None

    second = store.history_page("char-001", limit_turns=2, before_rowid=first.next_cursor)
    assert [message.content for message in second.messages] == [
        "用户第2句",
        "回复第2句",
        "用户第3句",
        "回复第3句",
    ]
    assert second.has_more is True and second.next_cursor is not None

    last = store.history_page("char-001", limit_turns=2, before_rowid=second.next_cursor)
    assert [message.content for message in last.messages] == ["用户第1句", "回复第1句"]
    assert last.has_more is False and last.next_cursor is None
    all_contents = [message.content for page in (first, second, last) for message in page.messages]
    assert len(all_contents) == len(set(all_contents))
    assert "别的会话" not in all_contents


def test_history_http_api_returns_cursor_page(tmp_path: Path) -> None:
    store = ConversationStore(Database(tmp_path / "history-api.db"))
    _seed(store)
    runtime = ChatRuntime(
        support_chat.make_settings(tmp_path),
        conversations=store,
    )

    with support_chat.app_for(runtime) as client:
        response = client.get("/history", params={"session_id": "char-001", "limit": 2})
        assert response.status_code == 200
        body = response.json()
        assert body["sessionId"] == "char-001"
        assert body["hasMore"] is True
        assert isinstance(body["nextCursor"], int)
        assert body["messages"][0]["role"] == "user"
        assert body["messages"][0]["content"] == "用户第4句"
        assert body["messages"][0]["turnId"] == "turn-4"
        assert body["messages"][0]["proactive"] is False

        earlier = client.get(
            "/history",
            params={
                "session_id": "char-001",
                "limit": 2,
                "before": body["nextCursor"],
            },
        ).json()
        assert earlier["messages"][-1]["content"] == "回复第3句"
        assert earlier["hasMore"] is True

        first_page_ids = {message["id"] for message in body["messages"]}
        earlier_ids = {message["id"] for message in earlier["messages"]}
        assert first_page_ids.isdisjoint(earlier_ids)
        assert client.get("/history", params={"session_id": "nobody"}).json()["messages"] == []
