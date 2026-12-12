"""config 包：配置与设置读写（T7-2a 起提供 settings 最小接口）。"""

from config.settings import (
    FIELD_ALIASES,
    SETTING_KEYS,
    SettingsError,
    SettingsService,
    SettingsSnapshot,
)

__all__ = [
    "FIELD_ALIASES",
    "SETTING_KEYS",
    "SettingsError",
    "SettingsService",
    "SettingsSnapshot",
]
