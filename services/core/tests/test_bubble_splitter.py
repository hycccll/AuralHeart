"""流式气泡分隔器：`|||` 优先 + 句末标点/换行兜底。"""

from __future__ import annotations

from session.bubbles import BubbleSplitter


def _join(events: list[str | None]) -> str:
    return "".join(event for event in events if event is not None)


def _parts(events: list[str | None]) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    for event in events:
        if event is None:
            if current:
                parts.append("".join(current))
                current = []
        else:
            current.append(event)
    if current:
        parts.append("".join(current))
    return parts


def _split_all(text: str, *, char_by_char: bool = False) -> list[str]:
    splitter = BubbleSplitter()
    events: list[str | None] = []
    if char_by_char:
        for char in text:
            events.extend(splitter.push(char))
    else:
        events.extend(splitter.push(text))
    events.extend(splitter.flush())
    return _parts(events)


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


def test_sentences_without_delimiter_become_single_sentence_bubbles() -> None:
    reply = (
        "这个我不会做的。拿我们聊过的事来损你，我下不去这个口。\n"
        "怎么了，突然想听人骂自己？是遇到什么烦心事了吗，想说说吗？"
    )
    expected = [
        "这个我不会做的。",
        "拿我们聊过的事来损你，我下不去这个口。",
        "怎么了，突然想听人骂自己？",
        "是遇到什么烦心事了吗，想说说吗？",
    ]
    assert _split_all(reply) == expected
    assert _split_all(reply, char_by_char=True) == expected


def test_ascii_sentences_and_decimals() -> None:
    reply = "I won't do that. It's 3.14, not a version. Why ask? Really!"
    assert _split_all(reply) == [
        "I won't do that.",
        "It's 3.14, not a version.",
        "Why ask?",
        "Really!",
    ]
    assert _split_all("Version 1.2.3 and example.com are one bubble.", char_by_char=True) == [
        "Version 1.2.3 and example.com are one bubble."
    ]


def test_closing_quotes_and_punctuation_runs_stay_with_their_sentence() -> None:
    reply = "她说：“我不会说的。”然后笑了。真的吗？！不会吧！"
    assert _split_all(reply, char_by_char=True) == [
        "她说：“我不会说的。”",
        "然后笑了。",
        "真的吗？！",
        "不会吧！",
    ]


def test_newline_splits_and_delimiter_still_wins() -> None:
    reply = "第一句\n第二句|||第三句。第四句"
    assert _split_all(reply, char_by_char=True) == ["第一句", "第二句", "第三句。", "第四句"]
