"""在线连接注册表：characterId → 当前 ClientSession（P0 单角色单连接）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from session.connection import ClientSession


class ConnectionHub:
    """session.open 时登记连接；连接关闭时摘除；主动消息用它找到在线会话。"""

    def __init__(self) -> None:
        self._connections: dict[str, ClientSession] = {}

    def attach(self, session: ClientSession) -> None:
        character_id = session.character_id
        if character_id:
            self._connections[character_id] = session

    def detach(self, session: ClientSession) -> None:
        character_id = session.character_id
        if character_id and self._connections.get(character_id) is session:
            del self._connections[character_id]

    def get(self, character_id: str) -> ClientSession | None:
        return self._connections.get(character_id)

    def characters(self) -> tuple[str, ...]:
        return tuple(self._connections)
