"""把 pydantic 协议模型导出为 ``protocol/schema.json``。

用法（仓库根）::

    python scripts/gen_schema.py            # 生成
    python scripts/gen_schema.py --check    # 只校验已提交文件是否最新

也可在 ``services/core`` 下::

    uv run python -m protocol.generate

输出稳定：同一份模型代码两次生成字节一致；文本固定 UTF-8 + LF，JSON 缩进 2。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from protocol.messages import (
    ALL_MESSAGE_TYPES,
    CLIENT_MESSAGE_TYPES,
    SERVER_MESSAGE_TYPES,
    Message,
)

# services/core/protocol/generate.py -> parents[3] = 仓库根
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT = REPO_ROOT / "protocol" / "schema.json"

PROTOCOL_VERSION = "1.0.0-p0"
SCHEMA_ID = "https://auralheart.local/protocol/schema.json"

_MESSAGE_ADAPTER: TypeAdapter[Message] = TypeAdapter(Message)


def build_schema() -> dict[str, Any]:
    """生成可 JSON 序列化的 JSON Schema（draft 2020-12）。"""
    generated = _MESSAGE_ADAPTER.json_schema(ref_template="#/$defs/{model}")

    one_of = generated.get("oneOf")
    discriminator = generated.get("discriminator")
    definitions = generated.get("$defs")
    if not isinstance(one_of, list) or not isinstance(discriminator, dict):
        raise RuntimeError("pydantic 未生成预期的判别联合 schema（oneOf/discriminator）")
    if not isinstance(definitions, dict):
        raise RuntimeError("pydantic 未生成预期的 $defs")

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "聆心通信协议 v1（P0）",
        "description": (
            "C→S / S→C WebSocket JSON 消息契约。消息清单唯一来源："
            "docs/聆心-设计-v1.md §8。生成器：scripts/gen_schema.py"
        ),
        "x-protocol-version": PROTOCOL_VERSION,
        "x-message-types": {
            "clientToServer": list(CLIENT_MESSAGE_TYPES),
            "serverToClient": list(SERVER_MESSAGE_TYPES),
            "all": list(ALL_MESSAGE_TYPES),
        },
        "oneOf": one_of,
        "discriminator": discriminator,
        "$defs": definitions,
    }


def render_schema() -> str:
    """渲染 schema 文本（末尾带换行，LF）。"""
    return json.dumps(build_schema(), ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def write_schema(output: Path = DEFAULT_OUTPUT) -> str:
    """写入 schema 文件并返回 sha256。"""
    text = render_schema()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def check_schema(output: Path = DEFAULT_OUTPUT) -> bool:
    """已提交文件与当前模型生成结果是否一致。

    比较前统一换行符：Windows 上 ``core.autocrlf=true`` 可能把 checkout 的
    LF 变成 CRLF，这不属于协议内容差异。
    """
    if not output.exists():
        return False
    with output.open("r", encoding="utf-8", newline="") as handle:
        current = handle.read()
    current = current.replace("\r\n", "\n").replace("\r", "\n")
    return current == render_schema()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="从 services/core/protocol 的 pydantic 模型生成 protocol/schema.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"输出路径（默认 {DEFAULT_OUTPUT}）",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="不写文件；若已提交 schema 与模型不一致则返回非 0",
    )
    args = parser.parse_args(argv)

    if args.check:
        if check_schema(args.output):
            print(f"schema 与模型一致: {args.output}")
            return 0
        print(f"schema 已过期或不存在，请重新生成: {args.output}")
        return 1

    digest = write_schema(args.output)
    print(f"已生成 {args.output}")
    print(f"sha256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
