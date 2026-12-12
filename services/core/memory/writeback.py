"""T4-7 记忆写回简化版：异步队列写入，不阻塞聊天回复。

范围（弱规范）：

- ``submit(record)`` **不做 I/O**，只入队并唤醒后台 worker，聊天路径不等待写库；
- 后台 worker 顺序调用 ``MemoryStore.add``；单条失败只记日志（只记 id/session/type
  与异常栈，**不记原文、不记密钥**），不重试、不中断后续条目（重试队列后置，
  见 docs/follow-ups.md）；
- ``type`` / ``source_tag`` 必须走白名单：由 :class:`memory.store.MemoryRecord`
  构造时按 ``MEMORY_TYPES`` / ``SOURCE_TAGS`` 校验，白名单外的值直接拒绝
  （``ValueError``），写回层不会收到非法值，也不在这里重复校验；
- ``drain()`` 供测试/退出时等待队列清空；``aclose()`` 停止 worker。

不做（后续任务）：候选记忆抽取与 importance 评估（T4-7 完整版）、去重、重试队列、
写回失败补偿。
"""

from __future__ import annotations

import asyncio
import logging

from memory.store import MemoryRecord, MemoryStore

logger = logging.getLogger(__name__)

#: 队列终止哨兵（只在本模块内部使用）。
_STOP = object()


class MemoryWriteback:
    """单一后台 worker 的写回队列（每个进程一个实例）。"""

    def __init__(self, store: MemoryStore) -> None:
        self._store = store
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._closed = False
        self._written = 0
        self._failed = 0

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    def submit(self, record: MemoryRecord) -> None:
        """入队一条记忆（同步、非阻塞；必须在事件循环内调用）。"""
        if self._closed:
            logger.warning("写回已关闭，丢弃候选记忆 id=%s", record.id)
            return
        self._queue.put_nowait(record)
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._run())

    async def drain(self) -> None:
        """等待当前队列全部处理完（测试/退出用）。"""
        await self._queue.join()

    async def aclose(self) -> None:
        """停止后台 worker；队列里已入队的条目会先写完。"""
        if self._closed:
            return
        self._closed = True
        if self._worker is None:
            return
        await self._queue.put(_STOP)
        await self._worker
        self._worker = None

    @property
    def pending(self) -> int:
        """尚未处理的条目数（调试/测试用）。"""
        return self._queue.qsize()

    @property
    def written(self) -> int:
        """成功写入的条数。"""
        return self._written

    @property
    def failed(self) -> int:
        """失败后丢弃的条数（不重试）。"""
        return self._failed

    # ------------------------------------------------------------------
    # 后台 worker
    # ------------------------------------------------------------------

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if item is _STOP:
                    return
                assert isinstance(item, MemoryRecord)
                await self._write(item)
            finally:
                self._queue.task_done()

    async def _write(self, record: MemoryRecord) -> None:
        try:
            # MemoryStore.add 是同步 SQLite 调用（毫秒级）；放到线程池避免卡事件循环。
            await asyncio.to_thread(self._store.add, record)
            self._written += 1
        except Exception:
            self._failed += 1
            # 只记标识与异常栈，绝不记原文/密钥。
            logger.exception(
                "记忆写回失败（已丢弃，不重试） id=%s sessionId=%s type=%s",
                record.id,
                record.session_id,
                record.type,
            )
