"""把模型可见正文按 ``|||`` 拆成多条聊天气泡（流式，保留跨片状态）。

提示词要求模型用单独一行 ``|||`` 分隔短消息；没按格式输出时整段就是一个气泡。
这里只处理可见正文（已经过 FeelingsParser），不会碰到 feeling / reasoning。
"""

from __future__ import annotations

BUBBLE_DELIMITER = "|||"


class BubbleSplitter:
    """流式分隔器：``push`` 返回事件列表，``str`` 是正文片段，``None`` 是换气泡。"""

    def __init__(self) -> None:
        self._buffer = ""

    def push(self, chunk: str) -> list[str | None]:
        if chunk:
            self._buffer += chunk
        events: list[str | None] = []
        while True:
            index = self._buffer.find(BUBBLE_DELIMITER)
            if index < 0:
                break
            before = self._buffer[:index]
            if before:
                events.append(before)
            events.append(None)
            self._buffer = self._buffer[index + len(BUBBLE_DELIMITER) :]

        # 扣住可能是分隔符前缀的尾巴（"|" / "||"），等下一片再判断。
        keep = 0
        for length in range(min(len(self._buffer), len(BUBBLE_DELIMITER) - 1), 0, -1):
            if BUBBLE_DELIMITER.startswith(self._buffer[-length:]):
                keep = length
                break
        if len(self._buffer) > keep:
            events.append(self._buffer[: len(self._buffer) - keep])
            self._buffer = self._buffer[len(self._buffer) - keep :] if keep else ""
        return events

    def flush(self) -> list[str | None]:
        """流结束：把扣住的残余正文交还，不丢字。"""
        if not self._buffer:
            return []
        rest = self._buffer
        self._buffer = ""
        return [rest]
