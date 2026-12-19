"""`|||` 流式气泡分隔器：跨 chunk 的分隔符、尾巴保留、无分隔符时整段一个气泡。"""

from __future__ import annotations

from session.bubbles import BubbleSplitter


def _join(events: list[str | None]) -> str:
    return "".join(event for event in events if event is not None)


def test_delimiter_split_across_chunks() -> None:
    splitter = BubbleSplitter()
    events: list[str | None] = []
    for chunk in ("你好", "|", "|", "|", "还在", "吗？"):
        events.extend(splitter.push(chunk))
    events.extend(splitter.flush())

    assert [event for event in events if event is None] == [None]
    parts: list[str] = []
    for event in events:
        if event is None:
            parts.append("")
        elif parts:
            parts[-1] += event
        else:
            parts.append(event)
    assert parts == ["你好", "还在吗？"]


def test_no_delimiter_is_single_bubble_and_trailing_pipe_kept() -> None:
    splitter = BubbleSplitter()
    events = splitter.push("只有一条消息，结尾是")
    events += splitter.push("|")
    events += splitter.flush()
    assert _join(events) == "只有一条消息，结尾是|"
    assert all(event is not None for event in events)


def test_multiple_delimiters_emit_boundaries_in_order() -> None:
    splitter = BubbleSplitter()
    events = splitter.push("一|||二|||三")
    events += splitter.flush()
    assert _join(events) == "一二三"
    assert sum(1 for event in events if event is None) == 2
