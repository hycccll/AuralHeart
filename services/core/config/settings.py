"""T7-2a settings 最小读写（Demo 口径：够设置页 → 聊天读到即可）。

为什么走 HTTP 辅助接口：``docs/协议消息说明.md`` §6-2 明确指出 §8 只定义了
C→S 的 ``settings.get`` / ``settings.patch``，**没有 S→C 成功响应**，WS 无法
完成「请求 → 拿到数据」闭环。本任务按该文档给出的备选方案实现 HTTP：

- ``GET /settings``：读取当前设置快照；
- ``PATCH /settings``：部分更新，立即生效（每次读都查 SQLite，不做缓存）。

字段（与设置页 F1 对齐，``tool_calling`` 作为 ``tools_enabled`` 的旧名别名）：
``base_url`` / ``model`` / ``api_key`` / ``tools_enabled``。

安全：``api_key`` 只落 SQLite、只在服务端使用；``GET /settings`` **不回传**
明文，只给 ``has_api_key: true/false``；日志只记 key 名，不记 value。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from memory.db import Database
from providers.errors import MISSING_BASE_URL_MESSAGE, MISSING_MODEL_MESSAGE
from providers.provider import ModelConfig

logger = logging.getLogger(__name__)

#: 对外可写的设置项（顺序即文档顺序）。
SETTING_KEYS: tuple[str, ...] = ("base_url", "model", "api_key", "tools_enabled")

#: 兼容设置页 F1 的字段名：``tool_calling`` 归一为 ``tools_enabled``。
FIELD_ALIASES: dict[str, str] = {"tool_calling": "tools_enabled"}


class SettingsError(ValueError):
    """设置值非法（映射为 ``invalid_settings``）。message 可直接给用户看。"""


@dataclass(frozen=True, slots=True)
class SettingsSnapshot:
    """可回传前端的设置快照（不含 api_key 明文）。"""

    base_url: str
    model: str
    tools_enabled: bool
    has_api_key: bool

    def to_payload(self) -> dict[str, Any]:
        """转成 HTTP 响应体 / 调试输出用的 dict。"""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "tools_enabled": self.tools_enabled,
            "has_api_key": self.has_api_key,
        }


class SettingsService:
    """设置读写 + 模型配置组装；T2-6 的 chat.send 通过 :meth:`model_config` 取值。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    def snapshot(self) -> SettingsSnapshot:
        """读取当前设置（不会创建默认值，未设置即空串/false）。"""
        raw = self._database.get_settings()
        return SettingsSnapshot(
            base_url=raw.get("base_url", ""),
            model=raw.get("model", ""),
            tools_enabled=_parse_bool(raw.get("tools_enabled", "")),
            has_api_key=bool(raw.get("api_key", "")),
        )

    def patch(self, values: Mapping[str, Any]) -> SettingsSnapshot:
        """部分更新并立即生效；非法字段/取值抛 :class:`SettingsError`。"""
        if not isinstance(values, Mapping):
            raise SettingsError("请求体必须是 JSON 对象")
        normalized = self._normalize(values)
        if normalized:
            self._database.put_settings(normalized)
            logger.info("设置已更新 keys=%s", sorted(normalized))
        return self.snapshot()

    def model_config(self) -> ModelConfig:
        """把当前设置组装成 ModelProvider 配置；缺 base_url/model 给可读提示。"""
        raw = self._database.get_settings()
        base_url = raw.get("base_url", "").strip()
        model = raw.get("model", "").strip()
        if not base_url:
            raise SettingsError(MISSING_BASE_URL_MESSAGE)
        if not model:
            raise SettingsError(MISSING_MODEL_MESSAGE)
        try:
            return ModelConfig.from_mapping(
                {
                    "base_url": base_url,
                    "model": model,
                    "api_key": raw.get("api_key", ""),
                    "tools_enabled": _parse_bool(raw.get("tools_enabled", "")),
                }
            )
        except ValueError as exc:
            raise SettingsError(str(exc)) from exc

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _normalize(self, values: Mapping[str, Any]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for raw_key, raw_value in values.items():
            key = FIELD_ALIASES.get(str(raw_key), str(raw_key))
            if key not in SETTING_KEYS:
                raise SettingsError(f"不支持的设置项 {raw_key!r}；只支持 {', '.join(SETTING_KEYS)}")
            normalized[key] = self._normalize_value(key, raw_value)
        return normalized

    def _normalize_value(self, key: str, value: Any) -> str:
        if key == "tools_enabled":
            if isinstance(value, bool):
                return "true" if value else "false"
            if isinstance(value, str) and value.strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
                "0",
                "false",
                "no",
                "off",
            }:
                return "true" if value.strip().lower() in {"1", "true", "yes", "on"} else "false"
            if isinstance(value, int) and value in (0, 1):
                return "true" if value == 1 else "false"
            raise SettingsError("tools_enabled 必须是布尔值")
        if not isinstance(value, str):
            raise SettingsError(f"{key} 必须是字符串")
        trimmed = value.strip()
        if (
            key == "base_url"
            and trimmed
            and not trimmed.lower().startswith(("http://", "https://"))
        ):
            raise SettingsError("base_url 必须以 http:// 或 https:// 开头，请检查设置")
        return trimmed


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}
