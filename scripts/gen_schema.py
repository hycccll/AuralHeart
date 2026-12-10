"""仓库根入口：生成 protocol/schema.json。

用法::

    python scripts/gen_schema.py
    python scripts/gen_schema.py --check

脚本把 ``services/core`` 加入 ``sys.path`` 后复用 ``protocol.generate``，
因此也可以从 ``services/core`` 直接运行 ``uv run python -m protocol.generate``。
"""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    core_dir = repo_root / "services" / "core"
    sys.path.insert(0, str(core_dir))

    from protocol.generate import main as generate_main

    return generate_main()


if __name__ == "__main__":
    raise SystemExit(main())
