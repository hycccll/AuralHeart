"""T7-2a settings 最小读写测试：GET/PATCH、api_key 不回传、重启不丢、立即生效。

运行（在 services/core 下）::

    uv run pytest -q tests/test_settings_api.py
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from config.settings import SettingsError, SettingsService
from memory.db import Database

VALID_SETTINGS: dict[str, object] = {
    "base_url": "http://127.0.0.1:8080/v1",
    "model": "local-model",
}
TEST_API_KEY = "dummy-key"


def _service(tmp_path: Path) -> SettingsService:
    return SettingsService(Database(tmp_path / "auralheart.db"))


def _client(service: SettingsService) -> TestClient:
    return TestClient(create_app(settings_service=service))


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------


def test_get_settings_defaults_and_never_exposes_api_key(tmp_path: Path) -> None:
    with _client(_service(tmp_path)) as client:
        response = client.get("/settings")

    assert response.status_code == 200
    assert response.json() == {
        "base_url": "",
        "model": "",
        "tools_enabled": False,
        "has_api_key": False,
        "context_window_tokens": 262144,
        "recent_turns": 8,
        "reply_debounce_ms": 1200,
        "proactive_enabled": False,
        "proactive_idle_minutes": 180,
        "proactive_daily_limit": 2,
        "proactive_min_gap_minutes": 120,
        "proactive_quiet_start": "23:00",
        "proactive_quiet_end": "08:00",
        "debug_enabled": False,
    }
    assert "api_key" not in response.json()


# ---------------------------------------------------------------------------
# 写入 / 持久化 / 密钥脱敏
# ---------------------------------------------------------------------------


def test_patch_persists_across_restart_and_masks_key(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with _client(service) as client:
        response = client.patch(
            "/settings",
            json={**VALID_SETTINGS, "api_key": TEST_API_KEY, "tools_enabled": True},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["has_api_key"] is True
    assert body["tools_enabled"] is True
    # 响应里绝不能出现密钥明文。
    assert TEST_API_KEY not in response.text

    # 新 service + 新 client 模拟进程重启：数据仍在。
    restarted = _service(tmp_path)
    with _client(restarted) as client:
        reloaded = client.get("/settings").json()

    assert reloaded["base_url"] == VALID_SETTINGS["base_url"]
    assert reloaded["model"] == VALID_SETTINGS["model"]
    assert reloaded["has_api_key"] is True
    assert TEST_API_KEY not in str(reloaded)


def test_patch_tool_calling_alias_maps_to_tools_enabled(tmp_path: Path) -> None:
    with _client(_service(tmp_path)) as client:
        response = client.patch("/settings", json={"tool_calling": True})

    assert response.status_code == 200
    assert response.json()["tools_enabled"] is True


def test_patch_debug_enabled_persists(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with _client(service) as client:
        response = client.patch("/settings", json={"debug_enabled": True})

    assert response.status_code == 200
    assert response.json()["debug_enabled"] is True
    assert _service(tmp_path).snapshot().debug_enabled is True


def test_patch_empty_api_key_clears_flag(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.patch({"api_key": TEST_API_KEY})

    snapshot = service.patch({"api_key": ""})

    assert snapshot.has_api_key is False


def test_context_window_defaults_to_256k_and_persists(tmp_path: Path) -> None:
    service = _service(tmp_path)
    assert service.snapshot().context_window_tokens == 262144

    snapshot = service.patch({"context_window_tokens": 524288})
    assert snapshot.context_window_tokens == 524288
    with _client(service) as client:
        assert client.get("/settings").json()["context_window_tokens"] == 524288

    restarted = _service(tmp_path)
    assert restarted.snapshot().context_window_tokens == 524288


def test_context_window_accepts_numeric_string_and_rejects_invalid(tmp_path: Path) -> None:
    service = _service(tmp_path)
    assert service.patch({"context_window_tokens": "1048576"}).context_window_tokens == 1048576

    for invalid in (512, 2_000_001, "many", True, 1.5, None):
        with pytest.raises(SettingsError):
            service.patch({"context_window_tokens": invalid})
    assert service.snapshot().context_window_tokens == 1048576


def test_recent_turns_defaults_to_8_and_persists(tmp_path: Path) -> None:
    service = _service(tmp_path)
    assert service.snapshot().recent_turns == 8
    assert service.patch({"recent_turns": 4}).recent_turns == 4
    assert service.patch({"recent_turns": "12"}).recent_turns == 12
    with _client(service) as client:
        assert client.get("/settings").json()["recent_turns"] == 12
    assert _service(tmp_path).snapshot().recent_turns == 12

    for invalid in (-1, 51, "many", True, 1.5, None):
        with pytest.raises(SettingsError):
            service.patch({"recent_turns": invalid})
    assert service.snapshot().recent_turns == 12


def test_api_key_never_written_to_logs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with _client(_service(tmp_path)) as client:
        client.patch("/settings", json={"api_key": TEST_API_KEY})

    assert TEST_API_KEY not in caplog.text


# ---------------------------------------------------------------------------
# 校验错误
# ---------------------------------------------------------------------------


def test_patch_invalid_base_url_returns_invalid_settings(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with _client(service) as client:
        response = client.patch("/settings", json={"base_url": "ftp://example.test"})
        unchanged = client.get("/settings").json()

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_settings"
    assert "http" in body["message"]
    # 非法值不落库。
    assert unchanged["base_url"] == ""


def test_patch_unknown_field_is_rejected(tmp_path: Path) -> None:
    with _client(_service(tmp_path)) as client:
        response = client.patch("/settings", json={"nope": 1})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_settings"


def test_patch_empty_object_is_noop(tmp_path: Path) -> None:
    with _client(_service(tmp_path)) as client:
        response = client.patch("/settings", json={})

    assert response.status_code == 200
    assert response.json()["base_url"] == ""


# ---------------------------------------------------------------------------
# 立即生效（T2-6 的 chat.send 通过 model_config() 取最新配置）
# ---------------------------------------------------------------------------


def test_settings_take_effect_immediately_without_restart(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with pytest.raises(SettingsError) as exc_info:
        service.model_config()
    assert "base_url" in str(exc_info.value)

    with _client(service) as client:
        client.patch("/settings", json={**VALID_SETTINGS, "api_key": TEST_API_KEY})

    config = service.model_config()
    assert config.base_url == VALID_SETTINGS["base_url"]
    assert config.model == VALID_SETTINGS["model"]
    assert config.api_key == TEST_API_KEY
    assert config.completions_url() == "http://127.0.0.1:8080/v1/chat/completions"


# ---------------------------------------------------------------------------
# SQLite 层与 CORS
# ---------------------------------------------------------------------------


def test_database_settings_survive_new_instance(tmp_path: Path) -> None:
    path = tmp_path / "auralheart.db"
    Database(path).put_settings({"model": "m", "base_url": "http://127.0.0.1:1/v1"})

    assert Database(path).get_settings() == {
        "model": "m",
        "base_url": "http://127.0.0.1:1/v1",
    }


def test_cors_preflight_allows_patch_on_settings(tmp_path: Path) -> None:
    with _client(_service(tmp_path)) as client:
        response = client.options(
            "/settings",
            headers={
                "Origin": "http://127.0.0.1:1420",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )

    assert response.status_code == 200
    assert "PATCH" in response.headers["access-control-allow-methods"]
