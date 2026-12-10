# services/core — 聆心核心服务（Python sidecar）

FastAPI + WebSocket 的本地核心服务，对应《聆心-开发-v1.md》§3 的 `services/core/`。
脚手架阶段（T0-3）提供：`GET /healthz` 健康检查、`WS /ws` 最小心跳/回显。
完整协议分发见 T1-2；目录职责见各包 `__init__.py`。

## 环境要求

- [uv](https://docs.astral.sh/uv/)（本机验证版本 0.12.5）
- Python ≥ 3.11（`requires-python = ">=3.11"`，uv 会自动选择/下载解释器）

## 常用命令（均在 `services/core/` 下执行）

```sh
uv sync                 # 创建 .venv 并安装依赖（含 dev 组）
uv run pytest -q        # 运行测试
uv run uvicorn app.main:app --host 127.0.0.1 --port 8787   # 手动启动服务
```

开发期通常不需要手动起后端：Tauri 桌面壳会在窗口启动时用
`uv run uvicorn app.main:app --host 127.0.0.1 --port 8787` 拉起 sidecar，
轮询 `/healthz`，关窗时终止整棵进程树（见 `apps/desktop/README.md` T0-4 一节）。
端口固定在 `apps/desktop/src-tauri/sidecar.config.json`（默认 8787），
可用 `LIAOXIN_CORE_PORT` 覆盖。

## 验证

```sh
# 健康检查
curl http://127.0.0.1:8787/healthz
# → {"status":"ok","version":"<包版本>"}

# WebSocket：连接后收到 {"type":"hello",...}；发送 {"type":"ping"} 收到 pong；其余文本原样 echo
```

端口可用 `--port` 指定；测试使用 FastAPI TestClient（进程内，不绑定端口）。

## 说明

- 依赖与版本由 `pyproject.toml` + `uv.lock` 管理；包版本单一来源为 `app/__init__.py` 的 `__version__`。
- `.venv/`、`__pycache__/` 不入库（根 `.gitignore` 已覆盖）。
