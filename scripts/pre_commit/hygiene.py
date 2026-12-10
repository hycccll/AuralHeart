#!/usr/bin/env python3
"""仓库级 pre-commit 基础 hook（离线可运行，不依赖 GitHub 上的 hook 仓库）。

用法（由 .pre-commit-config.yaml 调用）：
    python scripts/pre_commit/hygiene.py <mode> [--maxkb N] <file>...

模式：
    trailing-whitespace    删除行尾空格/制表符（自动修复）
    end-of-file-fixer      保证文件以恰好一个换行结尾（自动修复）
    check-merge-conflict   检测未解决的合并冲突标记
    check-added-large-files 拒绝超过 --maxkb 的文件
    check-yaml             校验 YAML 能被解析

退出码：0 全部通过；1 有文件被修改或校验失败。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

TRAILING_WHITESPACE = re.compile(r"[ \t]+(?=\r?\n|\Z)")
MERGE_CONFLICT = re.compile(r"^(?:<<<<<<< |>>>>>>> )", re.MULTILINE)


def _read_text(path: Path) -> str | None:
    """读 UTF-8 文本；二进制/非 UTF-8 文件返回 None（跳过）。"""
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _write_text(path: Path, text: str) -> None:
    # newline="" 原样写回，避免 Windows 下把换行二次转换
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _preferred_newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def fix_trailing_whitespace(path: Path) -> bool:
    text = _read_text(path)
    if text is None:
        return False
    fixed = TRAILING_WHITESPACE.sub("", text)
    if fixed == text:
        return False
    _write_text(path, fixed)
    return True


def fix_end_of_file(path: Path) -> bool:
    text = _read_text(path)
    if text is None or text == "":
        return False
    newline = _preferred_newline(text)
    body = text.rstrip("\r\n")
    fixed = "" if body == "" else body + newline
    if fixed == text:
        return False
    _write_text(path, fixed)
    return True


def check_merge_conflict(path: Path) -> str | None:
    text = _read_text(path)
    if text is None:
        return None
    if MERGE_CONFLICT.search(text):
        return "存在未解决的合并冲突标记"
    return None


def check_large_file(path: Path, max_kb: int) -> str | None:
    size_kb = path.stat().st_size / 1024
    if size_kb > max_kb:
        return f"文件过大：{size_kb:.1f} KB > {max_kb} KB"
    return None


def check_yaml(path: Path) -> str | None:
    text = _read_text(path)
    if text is None:
        return None
    try:
        yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return f"YAML 解析失败：{exc}"
    return None


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=[
            "trailing-whitespace",
            "end-of-file-fixer",
            "check-merge-conflict",
            "check-added-large-files",
            "check-yaml",
        ],
    )
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--maxkb", type=int, default=1024)
    # pre-commit 会把文件名追加在 --maxkb 之后，需用 intermixed 解析
    args = parser.parse_intermixed_args(argv)

    paths = [Path(p) for p in args.paths if Path(p).is_file()]
    changed: list[Path] = []
    failed: list[tuple[Path, str]] = []

    for path in paths:
        if args.mode == "trailing-whitespace":
            if fix_trailing_whitespace(path):
                changed.append(path)
        elif args.mode == "end-of-file-fixer":
            if fix_end_of_file(path):
                changed.append(path)
        elif args.mode == "check-merge-conflict":
            problem = check_merge_conflict(path)
            if problem:
                failed.append((path, problem))
        elif args.mode == "check-added-large-files":
            problem = check_large_file(path, args.maxkb)
            if problem:
                failed.append((path, problem))
        elif args.mode == "check-yaml":
            problem = check_yaml(path)
            if problem:
                failed.append((path, problem))

    for path in changed:
        print(f"已修复：{path}")
    for path, problem in failed:
        print(f"失败：{path}：{problem}")

    if changed or failed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
