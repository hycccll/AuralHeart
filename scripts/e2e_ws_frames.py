#!/usr/bin/env python3
"""T1-4 跨端夹具：用**真实服务端编码器**产出 S→C 帧，供前端解析链路验证。

输出 JSONL，每行 ``label<TAB>json``；json 由 ``session.protocol_io.encode_server_message``
生成，信封顶层带 ``traceId``（与真实 uvicorn 发出的帧同一编码路径）。前端用例
（``apps/desktop/e2e/chat.e2e.ts``）把这些原始字符串喂给 ``parseIncomingJson`` 与
``ChatWsClient`` 的帧处理，断言解析成功、业务分发正确、``error`` 不被误报成
``protocol_error``。

运行（仓库根）::

    uv run --project services/core python scripts/e2e_ws_frames.py .e2e-logs/encoder-frames.jsonl
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

CORE_DIR = Path(__file__).resolve().parents[1] / "services" / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from protocol import (  # noqa: E402
    ChatDelta,
    ChatDeltaPayload,
    ChatDone,
    ChatDonePayload,
    ErrorCode,
    ErrorMessage,
    ErrorPayload,
)
from session.protocol_io import encode_server_message  # noqa: E402

TRACE_DELTA = "trace-e2e-encoder-delta"
TRACE_DONE = "trace-e2e-encoder-done"
TRACE_ERROR = "trace-e2e-encoder-error"
TURN_ID = "turn-e2e-encoder"
DELTA_TEXT = "编码器帧"
MESSAGE_ID = "msg-e2e-encoder"


def build_frames() -> list[tuple[str, dict[str, Any]]]:
    """按真实 WS 服务的发送路径编码三条 S→C 帧（含顶层 traceId）。"""
    delta = ChatDelta(
        type="chat.delta",
        payload=ChatDeltaPayload(turnId=TURN_ID, text=DELTA_TEXT),
    )
    done = ChatDone(
        type="chat.done",
        payload=ChatDonePayload(turnId=TURN_ID, messageId=MESSAGE_ID, toolCalls=[]),
    )
    error = ErrorMessage(
        type="error",
        payload=ErrorPayload(
            code=ErrorCode.NOT_FOUND,
            message="编码器夹具：错误分支不应被误报为 protocol_error",
            retryable=False,
        ),
    )
    return [
        ("chat.delta", encode_server_message(delta, TRACE_DELTA)),
        ("chat.done", encode_server_message(done, TRACE_DONE)),
        ("error", encode_server_message(error, TRACE_ERROR)),
    ]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("用法：python scripts/e2e_ws_frames.py <输出.jsonl>", file=sys.stderr)
        return 2
    output = Path(argv[1])
    output.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        f"{label}\t{json.dumps(frame, ensure_ascii=False)}"
        for label, frame in build_frames()
    ]
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines)} encoder frames -> {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
