"""SSE 的資源上限：不管有多少訪客，查 DB 的次數與連線數都有界。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from fastapi.responses import JSONResponse, StreamingResponse


class SharedCache:
    """同一個 key 的請求共用同一次載入。

    - 等待中的請求只是 await，不佔 thread。
    - 失敗也保留 ttl 秒，DB 有問題時不會每個訪客各重試一次。
    - 訪客中途離線不會取消其他人共用的載入。
    """

    def __init__(self, ttl: float, concurrency: int) -> None:
        self.ttl = ttl
        self._slots = asyncio.Semaphore(concurrency)
        self._tasks: dict[str, asyncio.Task] = {}
        self._done_at: dict[str, float] = {}

    async def get(self, key: str, loader: Callable[[], object]):
        task = self._tasks.get(key)
        if task is None or (task.done() and time.monotonic() - self._done_at.get(key, 0.0) >= self.ttl):
            task = self._tasks[key] = asyncio.create_task(self._load(key, loader))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # 沒人等也要取走例外
        return await asyncio.shield(task)

    async def _load(self, key: str, loader: Callable[[], object]):
        try:
            async with self._slots:
                return await asyncio.to_thread(loader)
        finally:
            self._done_at[key] = time.monotonic()


class StreamLimiter:
    """只在 event loop 上使用，不需要鎖。"""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.active = 0

    def acquire(self) -> bool:
        if self.active >= self.limit:
            return False
        self.active += 1
        return True

    def release(self) -> None:
        self.active -= 1


class LimitedSSE(StreamingResponse):
    """額度在送出回應時取得、結束時歸還；generator 還沒開始跑訪客就離線，額度也不會漏掉。"""

    def __init__(self, gen, limiter: StreamLimiter) -> None:
        super().__init__(gen, media_type="text/event-stream",
                         headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        self.limiter = limiter

    async def __call__(self, scope, receive, send) -> None:
        if not self.limiter.acquire():
            busy = JSONResponse({"detail": "too many streams"}, status_code=503, headers={"Retry-After": "10"})
            await busy(scope, receive, send)
            return
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.limiter.release()
