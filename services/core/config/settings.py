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
SETTING_KEYS: tuple[str, ...] = (
    "base_url",
    "model",
    "api_key",
    "tools_enabled",
    "context_window_tokens",
    "recent_turns",
    "reply_debounce_ms",
    "proactive_enabled",
    "proactive_idle_minutes",
    "proactive_daily_limit",
    "proactive_min_gap_minutes",
    "proactive_quiet_start",
    "proactive_quiet_end",
    "debug_enabled",
)

#: 上下文窗口（token）可选档位；设置页另允许自定义。
CONTEXT_WINDOW_OPTIONS: tuple[int, ...] = (
    32_768,
    65_536,
    131_072,
    262_144,
    524_288,
    1_048_576,
)

#: 新库默认 256k（大多数 OpenAI 兼容端点支持 256k 以上；可按实际模型改写）。
DEFAULT_CONTEXT_WINDOW_TOKENS = 262_144

#: 与 session.open 的上下文窗口校验范围保持一致。
MIN_CONTEXT_WINDOW_TOKENS = 1_024
MAX_CONTEXT_WINDOW_TOKENS = 2_000_000

#: 历史只带最近的数轮（动态可配），避免“窗口装得下就全带”推高每轮 token 费用。
DEFAULT_RECENT_TURNS = 8
MIN_RECENT_TURNS = 0
MAX_RECENT_TURNS = 50

#: 用户连续发多条时，最后一条后静默多久合成一次生成（毫秒）。
DEFAULT_REPLY_DEBOUNCE_MS = 1200
MIN_REPLY_DEBOUNCE_MS = 0
MAX_REPLY_DEBOUNCE_MS = 10_000

#: 主动发起（沉默关心）的默认值；默认关闭，打开后仍受每日上限与安静时段硬约束。
DEFAULT_PROACTIVE_ENABLED = False
DEFAULT_PROACTIVE_IDLE_MINUTES = 180
DEFAULT_PROACTIVE_DAILY_LIMIT = 2
DEFAULT_PROACTIVE_MIN_GAP_MINUTES = 120
DEFAULT_PROACTIVE_QUIET_START = "23:00"
DEFAULT_PROACTIVE_QUIET_END = "08:00"

INT_SETTING_BOUNDS: dict[str, tuple[int, int]] = {
    "context_window_tokens": (MIN_CONTEXT_WINDOW_TOKENS, MAX_CONTEXT_WINDOW_TOKENS),
    "recent_turns": (MIN_RECENT_TURNS, MAX_RECENT_TURNS),
    "reply_debounce_ms": (MIN_REPLY_DEBOUNCE_MS, MAX_REPLY_DEBOUNCE_MS),
    "proactive_idle_minutes": (1, 10_080),
    "proactive_daily_limit": (0, 20),
    "proactive_min_gap_minutes": (0, 10_080),
}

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
    context_window_tokens: int
    recent_turns: int
    reply_debounce_ms: int
    proactive_enabled: bool
    proactive_idle_minutes: int
    proactive_daily_limit: int
    proactive_min_gap_minutes: int
    proactive_quiet_start: str
    proactive_quiet_end: str
    debug_enabled: bool

    def to_payload(self) -> dict[str, Any]:
        """转成 HTTP 响应体 / 调试输出用的 dict。"""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "tools_enabled": self.tools_enabled,
            "has_api_key": self.has_api_key,
            "context_window_tokens": self.context_window_tokens,
            "recent_turns": self.recent_turns,
            "reply_debounce_ms": self.reply_debounce_ms,
            "proactive_enabled": self.proactive_enabled,
            "proactive_idle_minutes": self.proactive_idle_minutes,
            "proactive_daily_limit": self.proactive_daily_limit,
            "proactive_min_gap_minutes": self.proactive_min_gap_minutes,
            "proactive_quiet_start": self.proactive_quiet_start,
            "proactive_quiet_end": self.proactive_quiet_end,
            "debug_enabled": self.debug_enabled,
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
            context_window_tokens=_parse_int(
                raw.get("context_window_tokens", ""),
                DEFAULT_CONTEXT_WINDOW_TOKENS,
                MIN_CONTEXT_WINDOW_TOKENS,
                MAX_CONTEXT_WINDOW_TOKENS,
            ),
            recent_turns=_parse_int(
                raw.get("recent_turns", ""),
                DEFAULT_RECENT_TURNS,
                MIN_RECENT_TURNS,
                MAX_RECENT_TURNS,
            ),
            reply_debounce_ms=_parse_int(
                raw.get("reply_debounce_ms", ""),
                DEFAULT_REPLY_DEBOUNCE_MS,
                MIN_REPLY_DEBOUNCE_MS,
                MAX_REPLY_DEBOUNCE_MS,
            ),
            proactive_enabled=_parse_bool(raw.get("proactive_enabled", "")),
            proactive_idle_minutes=_parse_int(
                raw.get("proactive_idle_minutes", ""), DEFAULT_PROACTIVE_IDLE_MINUTES, 1, 10_080
            ),
            proactive_daily_limit=_parse_int(
                raw.get("proactive_daily_limit", ""), DEFAULT_PROACTIVE_DAILY_LIMIT, 0, 20
            ),
            proactive_min_gap_minutes=_parse_int(
                raw.get("proactive_min_gap_minutes", ""),
                DEFAULT_PROACTIVE_MIN_GAP_MINUTES,
                0,
                10_080,
            ),
            proactive_quiet_start=_parse_hhmm(
                raw.get("proactive_quiet_start", ""), DEFAULT_PROACTIVE_QUIET_START
            ),
            proactive_quiet_end=_parse_hhmm(
                raw.get("proactive_quiet_end", ""), DEFAULT_PROACTIVE_QUIET_END
            ),
            debug_enabled=_parse_bool(raw.get("debug_enabled", "")),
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
        if key in INT_SETTING_BOUNDS:
            minimum, maximum = INT_SETTING_BOUNDS[key]
            return str(_normalize_int_setting(key, value, minimum, maximum))
        if key in ("tools_enabled", "proactive_enabled", "debug_enabled"):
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
            raise SettingsError(f"{key} 必须是布尔值")
        if key in ("proactive_quiet_start", "proactive_quiet_end"):
            return _normalize_hhmm(key, value)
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


def _parse_int(value: str, default: int, minimum: int, maximum: int) -> int:
    """读库里的整数值；缺失/损坏/越界时回落默认值（不因一条设置坏掉就起不来）。"""
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    if not minimum <= parsed <= maximum:
        return default
    return parsed


def _normalize_hhmm(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise SettingsError(f"{name} 必须是 HH:MM")
    parts = value.strip().split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise SettingsError(f"{name} 必须是 HH:MM")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise SettingsError(f"{name} 必须是 HH:MM（00:00–23:59）")
    return f"{hour:02d}:{minute:02d}"


def _parse_hhmm(value: str, default: str) -> str:
    try:
        return _normalize_hhmm("quiet", value)
    except SettingsError:
        return default


def _normalize_int_setting(name: str, value: Any, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise SettingsError(f"{name} 必须是整数")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and value.strip().lstrip("-").isdigit():
        parsed = int(value.strip())
    else:
        raise SettingsError(f"{name} 必须是整数")
    if not minimum <= parsed <= maximum:
        raise SettingsError(f"{name} 必须在 {minimum}–{maximum} 之间")
    return parsed
