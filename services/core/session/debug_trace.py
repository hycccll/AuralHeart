"""调试模式的内存追踪：最近 N 轮上下文 / 检索候选 / 模型思考（仅在 debug 开启时写入）。

不落库、不写日志正文；进程重启即清空。关闭 debug 时聊天路径不调用 record，
也不会累计 reasoning 原文。
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Any


class DebugTraceStore:
    def __init__(self, max_traces: int = 20) -> None:
        if max_traces < 1:
            raise ValueError("max_traces 必须 ≥ 1")
        self.max_traces = max_traces
        self._items: deque[dict[str, Any]] = deque(maxlen=max_traces)
        self._lock = threading.Lock()

    def record(self, trace: dict[str, Any]) -> None:
        with self._lock:
            self._items.append(trace)

    def recent(self, limit: int = 20, session_id: str | None = None) -> list[dict[str, Any]]:
        """最新在前；limit 夹在 1..max_traces。"""
        bounded = max(1, min(limit, self.max_traces))
        with self._lock:
            items = list(self._items)
        if session_id is not None:
            items = [item for item in items if item.get("sessionId") == session_id]
        return list(reversed(items[-bounded:]))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
