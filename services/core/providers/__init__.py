"""providers 包：model / retriever / store 等外部能力适配层。

T2-1 起提供 OpenAI 兼容的 :class:`providers.model.ModelProvider`；检索（T4-4）
与存储（T4-2）分别在 ``memory`` 包内实现，本包只承载模型侧。
"""

from providers.model import (
    CONNECT_FAILED_MESSAGE,
    DEFAULT_MAX_TOKENS,
    MAX_TOOL_ROUNDS,
    MISSING_BASE_URL_MESSAGE,
    MISSING_MODEL_MESSAGE,
    TIMEOUT_MESSAGE,
    ConversationResult,
    ModelChunk,
    ModelConfig,
    ModelError,
    ModelProvider,
    SupportsStream,
    ToolCall,
    ToolCallRecord,
    converse,
    redact_secret,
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
