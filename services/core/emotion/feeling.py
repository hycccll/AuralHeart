"""T5-1 FeelingParser 简化版：流式截获并剥离 ``<!--feeling {...}-->``。

硬约束（§C-4）：feeling 块必须从聊天正文里剥离，默认不可见；只有
``debug.showRawFeeling`` 才把原文透出（通过 :attr:`FeelingsParser.raw_blocks`
交给调试面板，**不会**混进聊天文本）。

覆盖的流式坑（与前端 ``apps/desktop/src/chat/feelingFilter.ts`` 同一套语义）：

1. **标记被 chunk 切开**：缓冲区末尾若是 ``<!--feeling`` 的前缀（``<``、``<!-``
   等），先扣住不发，等下一片拼上再判断；
2. **块内容跨多帧**：开始标记已出现但 ``-->`` 还没到，中间内容一律吞掉；
3. **结束标记被切开**：同样扣住可能是 ``-->`` 前缀的尾巴。

兜底规则：

- 非法 JSON / 字段缺失 / 取值越界的块→整块丢弃、不报错、不进正文（只累加
  ``parse_failures``，日志只记长度与异常类型，不记 feeling 内容）；
- 到 ``finish()`` 仍未闭合的块→整块丢弃（宁可不显示，也不能泄漏）；
- ``finish()`` 返回本轮最后一个合法 ``Feeling``；被扣住的普通文本通过
  :meth:`FeelingsParser.flush` / :attr:`FeelingsParser.trailing_text` 交还，
  不丢正文。

接口（开发 v1 §5）::

    class FeelingsParser:
        def push(chunk: str) -> str      # 返回可显示文本
        def finish() -> Feeling | None   # 收尾，返回本轮 feeling

运行（在 services/core 下）::

    uv run pytest -q tests/test_feeling_parser.py
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import ValidationError

from protocol import Feeling

logger = logging.getLogger(__name__)

#: 开始/结束标记；匹配开始标记时大小写不敏感（与前端一致）。
OPEN_MARKER = "<!--feeling"
CLOSE_MARKER = "-->"
_OPEN_LOWER = OPEN_MARKER.lower()

#: 单块内容上限：异常长文本（模型忘了闭合）只丢弃、不无限缓冲。
MAX_BLOCK_CHARS = 4096

#: Feeling 的五个字段（emotion 为字符串，其余为 0–1 浮点）。
_FEELING_FIELDS: tuple[str, ...] = (
    "emotion",
    "trust",
    "attachment",
    "security",
    "connection",
)


def _hold_length(text: str, marker: str, *, case_insensitive: bool) -> int:
    """缓冲区末尾有多长是 ``marker`` 的前缀（用于扣住跨帧标记）。"""
    if not text:
        return 0
    haystack = text.lower() if case_insensitive else text
    needle = marker.lower() if case_insensitive else marker
    for length in range(min(len(haystack), len(needle) - 1), 0, -1):
        if haystack.endswith(needle[:length]):
            return length
    return 0


def _open_hold_length(text: str) -> int:
    return _hold_length(text, OPEN_MARKER, case_insensitive=True)


def _close_hold_length(text: str) -> int:
    return _hold_length(text, CLOSE_MARKER, case_insensitive=False)


def parse_feeling_json(text: str) -> Feeling | None:
    """把块内容解析成 :class:`protocol.Feeling`；失败返回 ``None``（不抛异常）。

    对模型输出宽容一点：允许 ```json 代码围栏、前后多余说明文字、以及协议外
    的额外字段；但 ``emotion`` 缺失或四分量缺失/越界仍判为失败（整块丢弃）。
    """
    payload = _extract_json_object(text)
    if payload is None:
        return None
    data = {key: payload[key] for key in _FEELING_FIELDS if key in payload}
    try:
        return Feeling.model_validate(data)
    except ValidationError:
        return None


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """从块内容里取出 JSON 对象；容忍代码围栏与前后杂字。"""
    stripped = text.strip()
    for candidate in (stripped, _braced_slice(stripped)):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _braced_slice(text: str) -> str:
    """取第一个 ``{`` 到最后一个 ``}`` 之间的内容（没有则返回空串）。"""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return ""
    return text[start : end + 1]


class FeelingsParser:
    """流式 feeling 块剥离器（每个回合用一个实例）。

    ``push`` 的返回值可直接作为 ``chat.delta`` 文本推给聊天区；feeling 原文只
    在 ``show_raw_feeling=True`` 时经 :attr:`raw_blocks` 暴露给调试面板。
    """

    def __init__(self, *, show_raw_feeling: bool = False) -> None:
        self.show_raw_feeling = show_raw_feeling
        self._buffer = ""
        self._in_block = False
        self._block_parts: list[str] = []
        self._block_length = 0
        self._block_overflow = False
        self._feeling: Feeling | None = None
        self._raw_blocks: list[str] = []
        self._parse_failures = 0
        self._trailing_text = ""

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    def push(self, chunk: str) -> str:
        """送入一段增量，返回可显示的正文（feeling 块已被剥离）。"""
        if not chunk:
            return ""
        self._buffer += chunk
        return self._drain()

    def finish(self) -> Feeling | None:
        """本轮结束：丢弃未闭合块、把扣住的正文交给 ``flush``，返回本轮 feeling。"""
        self.flush()
        return self._feeling

    def flush(self) -> str:
        """吐出仍被扣住的普通文本；未闭合的 feeling 块直接丢弃（幂等）。"""
        if self._in_block:
            if self._block_parts and not self._block_overflow:
                self._parse_failures += 1
                logger.debug(
                    "feeling 块未闭合，已丢弃 len=%d", sum(len(part) for part in self._block_parts)
                )
            self._reset_block()
        visible = self._buffer
        self._buffer = ""
        self._trailing_text += visible
        return visible

    def reset(self) -> None:
        """丢弃全部未输出状态（取消 / 断线时调用）。"""
        self._buffer = ""
        self._reset_block()
        self._trailing_text = ""

    # ------------------------------------------------------------------
    # 只读状态（调试 / 测试用）
    # ------------------------------------------------------------------

    @property
    def feeling(self) -> Feeling | None:
        """本轮最后一个合法 feeling；没有则为 ``None``。"""
        return self._feeling

    @property
    def parse_failures(self) -> int:
        """非法/未闭合而被丢弃的 feeling 块数量。"""
        return self._parse_failures

    @property
    def raw_blocks(self) -> tuple[str, ...]:
        """原始 feeling 块（含标记）；仅在 ``show_raw_feeling=True`` 时非空。"""
        return tuple(self._raw_blocks) if self.show_raw_feeling else ()

    @property
    def trailing_text(self) -> str:
        """``flush``/``finish`` 时吐出的、此前被扣住的可见文本。"""
        return self._trailing_text

    @property
    def has_pending(self) -> bool:
        """是否还有未输出内容（调试与断言用）。"""
        return self._in_block or bool(self._buffer)

    # ------------------------------------------------------------------
    # 内部：流式状态机
    # ------------------------------------------------------------------

    def _drain(self) -> str:
        visible: list[str] = []
        while True:
            if self._in_block:
                end = self._buffer.find(CLOSE_MARKER)
                if end < 0:
                    hold = _close_hold_length(self._buffer)
                    keep = self._buffer[len(self._buffer) - hold :] if hold else ""
                    self._append_block_text(self._buffer[: len(self._buffer) - hold])
                    self._buffer = keep
                    return "".join(visible)
                self._append_block_text(self._buffer[:end])
                self._buffer = self._buffer[end + len(CLOSE_MARKER) :]
                self._finish_block()
                continue

            start = self._buffer.lower().find(_OPEN_LOWER)
            if start >= 0:
                visible.append(self._buffer[:start])
                self._buffer = self._buffer[start + len(OPEN_MARKER) :]
                self._in_block = True
                self._block_parts = []
                self._block_overflow = False
                continue

            hold = _open_hold_length(self._buffer)
            visible.append(self._buffer[: len(self._buffer) - hold])
            self._buffer = self._buffer[len(self._buffer) - hold :] if hold else ""
            return "".join(visible)

    def _append_block_text(self, text: str) -> None:
        if not text or self._block_overflow:
            return
        if self._block_length + len(text) > MAX_BLOCK_CHARS:
            self._block_overflow = True
            self._block_parts.append(text[: max(0, MAX_BLOCK_CHARS - self._block_length)])
            self._block_length = MAX_BLOCK_CHARS
            logger.debug("feeling 块超过 %d 字符，剩余内容将丢弃", MAX_BLOCK_CHARS)
            return
        self._block_parts.append(text)
        self._block_length += len(text)

    def _finish_block(self) -> None:
        raw_inner = "".join(self._block_parts)
        self._raw_blocks.append(f"{OPEN_MARKER}{raw_inner}{CLOSE_MARKER}")
        if self._block_overflow:
            self._parse_failures += 1
            logger.debug("feeling 块过长，已丢弃 len=%d", len(raw_inner))
        else:
            feeling = parse_feeling_json(raw_inner)
            if feeling is None:
                self._parse_failures += 1
                # 只记长度，不记 feeling 内容，避免模型自评文本进日志。
                logger.debug("feeling 块解析失败，已丢弃 len=%d", len(raw_inner))
            else:
                self._feeling = feeling
        self._reset_block()

    def _reset_block(self) -> None:
        self._in_block = False
        self._block_parts = []
        self._block_length = 0
        self._block_overflow = False


#: 任务 spec 用 ``FeelingParser``，开发文档 §5 用 ``FeelingsParser``；同一实现。
FeelingParser = FeelingsParser


def strip_feeling_blocks(text: str) -> str:
    """一次性剥离整段文本里的 feeling 块（chat.done 兜底 / 测试用）。"""
    parser = FeelingsParser()
    return parser.push(text) + parser.flush()
