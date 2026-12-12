"""WS 应用层心跳（T-S2 拆分）：服务端周期 ping、静默超时主动关闭。

心跳帧 ``ping``/``pong`` 是 §8 之外的传输帧；WebSocket 协议级 ping/pong 由
uvicorn 处理，这里对齐前端可观测的应用层心跳。
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from session.protocol_io import TRANSPORT_PING, new_trace_id

if TYPE_CHECKING:
    from session.connection import ClientSession

logger = logging.getLogger(__name__)


async def heartbeat_loop(session: ClientSession) -> None:
    """服务端保活：周期性发 ping；发送失败说明连接已坏，主动关闭。"""
    try:
        while not session.closed:
            await asyncio.sleep(session.config.heartbeat_interval_s)
            if session.closed:
                return
            await session.send_transport(TRANSPORT_PING, new_trace_id())
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.info("WS 心跳发送失败，主动关闭 connectionId=%s", session.connection_id)
        await session.close_quietly(1011, "heartbeat send failed")


async def close_for_silence(session: ClientSession) -> None:
    """超过 ``heartbeat_timeout_s`` 无入站帧：按配置 close code 静默断开。"""
    logger.info(
        "WS 静默超时（%.1fs 无入站帧），主动断开 connectionId=%s",
        session.config.heartbeat_timeout_s,
        session.connection_id,
    )
    await session.close_quietly(
        session.config.silence_close_code,
        "heartbeat timeout",
    )
