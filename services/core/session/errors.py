"""WS 会话层错误：可预期失败直接映射到 §8 ``error.code``。"""

from __future__ import annotations

from protocol import ErrorCode


class SessionError(Exception):
    """可从 WS 层回给客户端的错误。

    ``message`` 必须是可读、可公开的说明，不能包含 traceback、文件路径或
    用户输入原文；内部异常一律由 WS 层转换为通用 ``internal_error``。
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
