"""错误文案与映射：把上游 HTTP / 网络异常翻译成可直接给用户看的 :class:`ModelError`。

从 ``providers.model`` 拆出（T-S1）：文案常量、密钥脱敏、HTTP 状态映射、网络异常
映射都在这里；``ModelProvider`` 只负责调用，不重复判定文案。
"""

from __future__ import annotations

import logging

import httpx2

logger = logging.getLogger(__name__)

#: 错误响应体进日志时的最大字符数（先脱敏再截断）。
MAX_ERROR_BODY_CHARS = 500

#: 设置缺失时的可读提示（代码里不写死默认端点/模型，缺失就明确报给用户）。
MISSING_BASE_URL_MESSAGE = "请先在设置页填写 base_url（模型服务地址）"
MISSING_MODEL_MESSAGE = "请先在设置页填写 model（模型名）"

#: 三种错误场景的固定中文文案（报告/自测直接引用；不得包含密钥）。
CONNECT_FAILED_MESSAGE = "连不上模型服务，请检查 base_url 是否正确、服务是否已启动"
TIMEOUT_MESSAGE = "模型响应超时，请稍后重试或检查网络/服务"


class ModelError(RuntimeError):
    """可读的模型调用错误。

    ``message`` 面向用户/UI，不含密钥与上游响应原文；``retryable`` 供上层决定
    是否提示重试（本任务不做自动重试）；``status_code`` 仅便于日志定位。
    """

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        tools_unsupported: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        #: 上游是否明确表示「不支持工具调用」（用于自动降级纯文本）。
        self.tools_unsupported = tools_unsupported


def redact_secret(text: str, secret: str) -> str:
    """把 ``secret`` 从文本中抹掉（空密钥原样返回，避免误伤空串）。"""
    if not secret:
        return text
    return text.replace(secret, "***")


def map_http_error(status_code: int, body: str, *, model: str, api_key: str) -> ModelError:
    """把上游 HTTP 错误翻译成不含密钥的可读错误。"""
    safe_body = redact_secret(body, api_key)
    logger.debug(
        "模型上游错误 status=%s body=%s",
        status_code,
        safe_body[:MAX_ERROR_BODY_CHARS],
    )
    lowered = safe_body.lower()
    if status_code == 401 or status_code == 403:
        return ModelError("模型鉴权失败，请检查设置里的 api_key", status_code=status_code)
    # 先判定「上游拒绝工具」：有的端点用 404/400/422 报 tools 不支持，
    # 若先按 404（模型名不存在）归类，降级路径永远不会触发。
    if status_code in (400, 404, 422) and "tool" in lowered:
        return ModelError(
            "模型不支持工具调用，已降级为纯文本对话",
            status_code=status_code,
            tools_unsupported=True,
        )
    if status_code == 404:
        return ModelError(
            f"模型名 {model} 在服务端不存在，请检查设置",
            status_code=status_code,
        )
    if status_code == 429:
        return ModelError(
            "模型服务限流或额度不足，请稍后再试",
            retryable=True,
            status_code=status_code,
        )
    return ModelError(f"模型服务返回 HTTP {status_code}，请检查模型配置", status_code=status_code)


def transport_error_from(exc: Exception) -> ModelError | None:
    """把 httpx 的网络/超时异常映射成可读 ``ModelError``；非网络异常返回 None。"""
    if isinstance(exc, httpx2.ConnectTimeout):
        # 连接阶段超时通常意味着地址不可达/被防火墙丢弃，按「连不上」处理。
        return ModelError(CONNECT_FAILED_MESSAGE, retryable=True)
    if isinstance(exc, httpx2.TimeoutException):
        return ModelError(TIMEOUT_MESSAGE, retryable=True)
    if isinstance(exc, httpx2.ConnectError):
        return ModelError(CONNECT_FAILED_MESSAGE, retryable=True)
    if isinstance(exc, httpx2.HTTPError):
        return ModelError("模型请求失败（网络错误），请稍后重试", retryable=True)
    return None
