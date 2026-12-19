"""角色状态只读接口：左侧状态栏用的 PersonModel 六维真实数据。"""

from __future__ import annotations

import math
from pathlib import Path

from emotion.person import PersonStore
from memory.db import Database
from protocol import Feeling
from session.chat import ChatRuntime
from tests import support_chat


def test_character_state_api_returns_six_dimensions(tmp_path: Path) -> None:
    database = Database(tmp_path / "character.db")
    person = PersonStore(database)
    runtime = ChatRuntime(support_chat.make_settings(tmp_path), person_store=person)

    feeling = Feeling(emotion="开心", trust=0.8, attachment=0.7, security=0.6, connection=0.9)
    updated = person.apply("s1", feeling)

    with support_chat.app_for(runtime) as client:
        default_body = client.get("/character/state", params={"session_id": "nobody"}).json()
        body = client.get("/character/state", params={"session_id": "s1"}).json()

    assert default_body["state"]["trust"] == 0.3
    assert body["sessionId"] == "s1"
    state = body["state"]
    assert set(state) == {
        "trust",
        "attachment",
        "familiarity",
        "loss",
        "significance",
        "boundary_comfort",
    }
    for key in ("trust", "attachment", "familiarity", "significance", "boundary_comfort"):
        assert math.isclose(state[key], getattr(updated, key), abs_tol=1e-9)
    assert state["loss"] == updated.loss
