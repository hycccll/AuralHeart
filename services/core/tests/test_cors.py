"""T1-5 CORS 测试：允许来源回显 ACAO、未允许来源不回、preflight 与环境变量覆盖。

TestClient 进程内调用（不绑定端口）；真实 uvicorn + curl 的联调实录见任务报告。
运行（在 services/core 下）::

    uv run pytest -q tests/test_cors.py
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.cors import CORS_ORIGINS_ENV, DEFAULT_CORS_ORIGINS, allowed_cors_origins
from app.main import create_app

#: 一个明确不在默认列表里的来源。
DISALLOWED_ORIGIN = "http://evil.example"


def _client() -> TestClient:
    return TestClient(create_app())


@pytest.mark.parametrize("origin", DEFAULT_CORS_ORIGINS)
def test_healthz_echoes_allowed_origin(origin: str) -> None:
    """默认允许的每个来源（vite dev 与 Tauri 2 生产壳）都回显 ACAO。"""
    with _client() as client:
        resp = client.get("/healthz", headers={"Origin": origin})
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == origin


def test_disallowed_origin_gets_no_acao() -> None:
    """未允许来源：正常返回 200 但不带 ACAO，浏览器层会拦（这是预期行为）。"""
    with _client() as client:
        resp = client.get("/healthz", headers={"Origin": DISALLOWED_ORIGIN})
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers


def test_request_without_origin_has_no_acao() -> None:
    """无 Origin 头（如 curl 直连、Rust 侧探测）不受影响，也不加 ACAO。"""
    with _client() as client:
        resp = client.get("/healthz")
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers


def test_preflight_allowed_origin() -> None:
    """预检（OPTIONS）对允许来源回 ACAO 与最小方法/头清单。"""
    with _client() as client:
        resp = client.options(
            "/healthz",
            headers={
                "Origin": "http://localhost:1420",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "http://localhost:1420"
    assert "POST" in resp.headers["access-control-allow-methods"]
    assert "content-type" in resp.headers["access-control-allow-headers"].lower()


def test_preflight_disallowed_origin_no_acao() -> None:
    """预检对未允许来源不回 ACAO（浏览器会因此拦掉后续真实请求）。"""
    with _client() as client:
        resp = client.options(
            "/healthz",
            headers={
                "Origin": DISALLOWED_ORIGIN,
                "Access-Control-Request-Method": "GET",
            },
        )
    assert resp.status_code == 400
    assert "access-control-allow-origin" not in resp.headers


def test_env_override_replaces_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """LIAOXIN_CORS_ORIGINS 逗号分隔覆盖默认列表：新来源放行、旧默认不再放行。"""
    monkeypatch.setenv(CORS_ORIGINS_ENV, " http://127.0.0.1:9999 , http://example.test ")
    with _client() as client:
        resp = client.get("/healthz", headers={"Origin": "http://127.0.0.1:9999"})
        assert resp.headers["access-control-allow-origin"] == "http://127.0.0.1:9999"
        resp = client.get("/healthz", headers={"Origin": "http://example.test"})
        assert resp.headers["access-control-allow-origin"] == "http://example.test"
        resp = client.get("/healthz", headers={"Origin": "http://127.0.0.1:1420"})
    assert "access-control-allow-origin" not in resp.headers


def test_empty_env_falls_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """环境变量存在但全是空白/逗号：视为未配置，回落默认列表。"""
    monkeypatch.setenv(CORS_ORIGINS_ENV, " , ")
    with _client() as client:
        resp = client.get("/healthz", headers={"Origin": DEFAULT_CORS_ORIGINS[0]})
    assert resp.headers["access-control-allow-origin"] == DEFAULT_CORS_ORIGINS[0]


def test_wildcard_env_origin_raises_on_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """``LIAOXIN_CORS_ORIGINS="*"``：启动即抛错，不静默放行通配来源。"""
    monkeypatch.setenv(CORS_ORIGINS_ENV, "*")
    with pytest.raises(ValueError, match="通配"):
        _client()


def test_wildcard_mixed_with_normal_origin_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """``"http://a, *"``：只要有通配项就抛错，正常项也不能掩盖它。"""
    monkeypatch.setenv(CORS_ORIGINS_ENV, "http://127.0.0.1:1420, *")
    with pytest.raises(ValueError, match="通配"):
        _client()


def test_wildcard_with_surrounding_whitespace_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """空白变体（``"  *  "``、``" * , * "``）同样被拒绝，不做静默 trim 放行。"""
    monkeypatch.setenv(CORS_ORIGINS_ENV, "  *  ")
    with pytest.raises(ValueError, match="通配"):
        allowed_cors_origins()
    monkeypatch.setenv(CORS_ORIGINS_ENV, " * , * ")
    with pytest.raises(ValueError, match="通配"):
        allowed_cors_origins()


def test_normal_env_origins_still_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    """正常来源列表（含空白）仍然解析通过，守卫不误伤。"""
    monkeypatch.setenv(CORS_ORIGINS_ENV, " http://127.0.0.1:9999 , http://example.test ")
    assert allowed_cors_origins() == ["http://127.0.0.1:9999", "http://example.test"]
    with _client() as client:
        resp = client.get("/healthz", headers={"Origin": "http://example.test"})
    assert resp.headers["access-control-allow-origin"] == "http://example.test"
