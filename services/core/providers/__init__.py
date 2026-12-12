"""providers 包：模型 / 检索 / 存储等外部能力适配层。

T2-1 起提供 OpenAI 兼容模型接入，T-S1 按职责拆分：``providers.provider``
（ModelProvider/ModelConfig 编排）、``providers.sse``（SSE 解析）、
``providers.errors``（错误文案与映射）、``providers.tools``（工具循环）。
检索（T4-4）与存储（T4-2）分别在 ``memory`` 包内实现，本包只承载模型侧。
"""

from providers.errors import (
    CONNECT_FAILED_MESSAGE,
    MISSING_BASE_URL_MESSAGE,
    MISSING_MODEL_MESSAGE,
    TIMEOUT_MESSAGE,
    ModelError,
    redact_secret,
)
from providers.provider import DEFAULT_MAX_TOKENS, ModelConfig, ModelProvider
from providers.sse import ModelChunk, ToolCall
from providers.tools import (
    MAX_TOOL_ROUNDS,
    ConversationResult,
    SupportsStream,
    ToolCallRecord,
    converse,
)

__all__ = [
    "CONNECT_FAILED_MESSAGE",
    "DEFAULT_MAX_TOKENS",
    "MAX_TOOL_ROUNDS",
    "MISSING_BASE_URL_MESSAGE",
    "MISSING_MODEL_MESSAGE",
    "TIMEOUT_MESSAGE",
    "ConversationResult",
    "ModelChunk",
    "ModelConfig",
    "ModelError",
    "ModelProvider",
    "SupportsStream",
    "ToolCall",
    "ToolCallRecord",
    "converse",
    "redact_secret",
]
