"""本地模型端点不应被系统代理接管（trust_env）。"""

from __future__ import annotations

import pytest

from providers.provider import should_use_env_proxy


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("http://127.0.0.1:11434/v1", False),
        ("http://localhost:8000/v1", False),
        ("http://[::1]:11434/v1", False),
        ("https://api.example.com/v1", True),
        ("https://example.com:8443/v1", True),
    ],
)
def test_loopback_models_bypass_system_proxy(base_url: str, expected: bool) -> None:
    assert should_use_env_proxy(base_url) is expected
