"""T2-1 ModelProvider 流式解析测试：SSE 拼接、keep-alive、reasoning/content 分离、
``[DONE]``、用法帧、key 空/非空、base_url 拼接与设置映射。

运行（在 services/core 下）::

    uv run pytest -q tests/test_provider_sse.py
"""

from __future__ import annotations

import asyncio

import pytest

from providers.errors import MISSING_BASE_URL_MESSAGE, MISSING_MODEL_MESSAGE
from providers.provider import DEFAULT_MAX_TOKENS, ModelConfig, ModelProvider
from tests.support_provider import (
    TEST_KEY,
    Captured,
    collect,
    config,
    delta,
    fake_upstream,
    sse,
    transport,
)


def test_stream_concatenates_sse_deltas_without_leaking_key() -> None:
    captured = Captured()
    chunks = sse(
        [
            # 真实端点开头会先发 SSE 注释行（keep-alive），解析时必须跳过。
            ": keep-alive",
            delta(reasoning_content="（先思考）"),
            delta(content="你"),
            delta(content="好呀"),
            delta(reasoning_content="（思考中）"),
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
    )
    provider = ModelProvider(config(), transport=transport(fake_upstream(captured, chunks)))

    received = asyncio.run(collect(provider))

    # 正文只来自 content；reasoning 单独透传，不混进聊天文本。
    assert "".join(chunk.text for chunk in received) == "你好呀"
    assert [chunk.reasoning for chunk in received if chunk.reasoning] == [
        "（先思考）",
        "（思考中）",
    ]
    request_body = captured.bodies[0]
    assert request_body["model"] == "fake-model"
    assert request_body["stream"] is True
    assert request_body["messages"][0]["content"] == "你好"
    assert request_body["max_tokens"] == DEFAULT_MAX_TOKENS
    assert "tools" not in request_body
    assert captured.headers[0]["authorization"] == f"Bearer {TEST_KEY}"
    # 纯文本流的 finish_reason 也要下发（chat.done.finishReason 依赖它）。
    assert [chunk.finish_reason for chunk in received if chunk.finish_reason] == ["stop"]


def test_stream_omits_authorization_header_without_api_key() -> None:
    """空 key 是主验收路径：本地 http 地址 + 无 Authorization 头也能流式回复。"""
    captured = Captured()
    provider = ModelProvider(
        config(base_url="http://127.0.0.1:8080/v1", api_key=""),
        transport=transport(fake_upstream(captured, sse([delta(content="好")]))),
    )

    received = asyncio.run(collect(provider))

    assert "".join(chunk.text for chunk in received) == "好"
    assert "authorization" not in captured.headers[0]
    # 非空 key 路径由上一个用例断言；这里确认不打 Authorization 也不会报错。
    assert captured.bodies[0]["model"] == "fake-model"


def test_usage_only_chunk_is_tolerated() -> None:
    """开启 include_usage 后末尾会有只有 usage、没有 choices 的 chunk。"""
    captured = Captured()
    chunks = sse(
        [
            delta(content="好"),
            {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 1}},
        ]
    )
    provider = ModelProvider(
        config(include_usage=True),
        transport=transport(fake_upstream(captured, chunks)),
    )

    received = asyncio.run(collect(provider))

    assert "".join(chunk.text for chunk in received) == "好"
    assert captured.bodies[0]["stream_options"] == {"include_usage": True}


def test_base_url_join_handles_v1_and_full_suffix() -> None:
    assert (
        config(base_url="http://127.0.0.1:8080/v1").completions_url()
        == "http://127.0.0.1:8080/v1/chat/completions"
    )
    assert (
        config(base_url="http://127.0.0.1:8080").completions_url()
        == "http://127.0.0.1:8080/chat/completions"
    )
    full = "http://127.0.0.1:8080/v1/chat/completions"
    assert config(base_url=full).completions_url() == full


def test_config_from_mapping_reads_settings_and_allows_empty_key() -> None:
    model_config = ModelConfig.from_mapping(
        {
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
            "api_key": "",
            "tools_enabled": "on",
            "timeout_s": "12",
            "max_tokens": "768",
        }
    )

    assert model_config.base_url == "http://127.0.0.1:8080/v1"
    assert model_config.model == "local-model"
    assert model_config.api_key == ""
    assert model_config.tools_enabled is True
    assert model_config.timeout_s == 12.0
    assert model_config.max_tokens == 768


def test_config_from_mapping_missing_fields_has_readable_message() -> None:
    with pytest.raises(ValueError) as exc_info:
        ModelConfig.from_mapping({"model": "m"})
    assert str(exc_info.value) == MISSING_BASE_URL_MESSAGE

    with pytest.raises(ValueError) as exc_info:
        ModelConfig.from_mapping({"base_url": "http://127.0.0.1:1/v1"})
    assert str(exc_info.value) == MISSING_MODEL_MESSAGE


def test_max_tokens_can_be_omitted() -> None:
    captured = Captured()
    provider = ModelProvider(
        config(max_tokens=0),
        transport=transport(fake_upstream(captured, sse([delta(content="好")]))),
    )

    asyncio.run(collect(provider))

    assert "max_tokens" not in captured.bodies[0]
