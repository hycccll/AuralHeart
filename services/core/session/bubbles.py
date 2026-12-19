"""把模型可见正文拆成多条聊天气泡（流式，保留跨片状态）。

- 首选模型输出里的 ``|||`` 分隔符；流式处理跨 chunk 的分隔符；
- 兜底：模型没写 ``|||`` 时，按句末标点（。！？ / 英文句号、叹号、问号）和换行自动拆成单句气泡；
  中文句末标点可直接断句；英文 ``. ! ?`` 只有在后面跟空白/结束/右引号时才断，避免把 3.14、
  example.com 当成两句；数字小数不拆。句末紧跟的右引号/括号跟着上一句；
- 流式：句末标点可能还在等下一片确认（例如后面是否还有引号），先输出标点前的正文占位，
  标点确认后连同气泡边界一起发出；不牺牲正常正文的流式显示；
- 只处理可见正文（已经过 FeelingsParser），不会碰到 feeling / reasoning。
"""

from __future__ import annotations

BUBBLE_DELIMITER = "|||"

_CN_ENDINGS = frozenset("。！？")
_ASCII_ENDINGS = frozenset("!?")
_CLOSERS = frozenset("”’\"'」』】）》〉)]}")
_WHITESPACE = frozenset(" \t\r\n")

#: 扫描结果：("pending", 句子起点, 0) 表示标点序列到缓冲区末尾，还等下一片确认；
#: ("sentence", 结束位置, 消费到) / ("newline", ...) / ("delimiter", ...)。
ScanResult = tuple[str, int, int]


def _scan_boundary(buffer: str) -> ScanResult | None:
    n = len(buffer)
    index = 0
    while index < n:
        if buffer.startswith(BUBBLE_DELIMITER, index):
            return ("delimiter", index, index + len(BUBBLE_DELIMITER))
        char = buffer[index]
        if char in "\r\n":
            return ("newline", index, index + 1)
        if char in _CN_ENDINGS or char in _ASCII_ENDINGS:
            is_cn = char in _CN_ENDINGS
            end = index + 1
            # 连续标点（？！ / ！！！）与紧跟的右引号归入同一句。
            while end < n and (buffer[end] in _CN_ENDINGS or buffer[end] in _ASCII_ENDINGS):
                end += 1
            while end < n and buffer[end] in _CLOSERS:
                end += 1
            if end >= n:
                return ("pending", index, 0)
            # 英文 !/? 后必须跟空白、右引号或结束；URL 查询串里的 ? 不拆。
            if not is_cn and buffer[end] not in _WHITESPACE and buffer[end] not in _CLOSERS:
                index = end
                continue
            return ("sentence", end, end)
        if char == ".":
            end = index
            while end < n and buffer[end] == ".":
                end += 1
            previous_is_digit = index > 0 and buffer[index - 1].isdigit()
            next_is_digit = end < n and buffer[end].isdigit()
            if previous_is_digit and next_is_digit:
                index = end  # 3.14 这类小数不拆
                continue
            while end < n and buffer[end] in _CLOSERS:
                end += 1
            if end >= n:
                return ("pending", index, 0)
            if buffer[end] in _WHITESPACE or buffer[end] in _CLOSERS:
                return ("sentence", end, end)
            index = end
            continue
        index += 1
    return None


class BubbleSplitter:
    """流式分隔器：``push`` 返回事件列表，``str`` 是正文片段，``None`` 是换气泡。"""

    def __init__(self, *, sentence_split: bool = True) -> None:
        self._buffer = ""
        self._sentence_split = sentence_split

    def _find_boundary(self) -> ScanResult | None:
        if not self._sentence_split:
            index = self._buffer.find(BUBBLE_DELIMITER)
            return None if index < 0 else ("delimiter", index, index + len(BUBBLE_DELIMITER))
        return _scan_boundary(self._buffer)

    def push(self, chunk: str) -> list[str | None]:
        if chunk:
            self._buffer += chunk
        events: list[str | None] = []
        while self._buffer:
            boundary = self._find_boundary()
            if boundary is None:
                # 没有可确认的边界：把正文尽量早推出去，只扣住可能是 ||| 前缀的尾巴。
                keep = 0
                for length in range(min(len(self._buffer), len(BUBBLE_DELIMITER) - 1), 0, -1):
                    if BUBBLE_DELIMITER.startswith(self._buffer[-length:]):
                        keep = length
                        break
                if len(self._buffer) > keep:
                    events.append(self._buffer[: len(self._buffer) - keep])
                    self._buffer = self._buffer[len(self._buffer) - keep :] if keep else ""
                break
            kind, end, consume = boundary
            if kind == "pending":
                # 先流式输出标点前的正文；标点本身等下一片确认（可能还有右引号/连续感叹号）。
                if end > 0:
                    events.append(self._buffer[:end])
                    self._buffer = self._buffer[end:]
                break
            if end > 0:
                events.append(self._buffer[:end])
            events.append(None)
            self._buffer = self._buffer[consume:].lstrip()
        return events

    def flush(self) -> list[str | None]:
        """流结束：把扣住的残余正文交还，不丢字。"""
        if not self._buffer:
            return []
        rest = self._buffer
        self._buffer = ""
        return [rest]
