"""大量 SSE 訪客不能放大成大量 DB 查詢，也不能拖垮健康檢查。"""

import asyncio
import inspect
import threading
import time

import pytest

from hvac_mvp import api
from hvac_mvp.sse import LimitedSSE, SharedCache, StreamLimiter

SITE_STREAM = "/api/sites/taipei-hotel/stream"


async def request(app, path="/", until_body=None):
    """最小 ASGI client：收到 until_body 則 body 後離線，回傳 (status, bodies)。"""
    gone, bodies, status = asyncio.Event(), [], []
    sent_request = False

    async def receive():
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.start":
            status.append(msg["status"])
        elif msg.get("body"):
            bodies.append(msg["body"])
            if until_body and len(bodies) >= until_body:
                gone.set()

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
             "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(), "root_path": "",
             "query_string": b"", "headers": [], "client": ("test", 1), "server": ("test", 80)}
    await asyncio.wait_for(app(scope, receive, send), 10)
    return status[0], bodies


def test_concurrent_gets_share_one_load_and_expire():
    calls = []

    def load():
        calls.append(1)
        time.sleep(0.05)
        return len(calls)

    async def go():
        c = SharedCache(ttl=0.1, concurrency=4)
        assert set(await asyncio.gather(*(c.get("k", load) for _ in range(100)))) == {1}
        assert await c.get("k", load) == 1
        await asyncio.sleep(0.15)
        assert await c.get("k", load) == 2
    asyncio.run(go())


def test_failure_is_shared_then_retried():
    calls = []

    def load():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db")
        return "ok"

    async def go():
        c = SharedCache(ttl=0.1, concurrency=4)
        r = await asyncio.gather(*(c.get("k", load) for _ in range(20)), return_exceptions=True)
        assert all(isinstance(x, RuntimeError) for x in r) and len(calls) == 1
        await asyncio.sleep(0.15)
        assert await c.get("k", load) == "ok"
    asyncio.run(go())


def test_loads_for_different_keys_are_bounded():
    lock, now, peak = threading.Lock(), 0, 0

    def load():
        nonlocal now, peak
        with lock:
            now += 1
            peak = max(peak, now)
        time.sleep(0.02)
        with lock:
            now -= 1

    async def go():
        c = SharedCache(ttl=1, concurrency=3)
        await asyncio.gather(*(c.get(str(i), load) for i in range(30)))
    asyncio.run(go())
    assert peak <= 3


def test_one_visitor_leaving_does_not_cancel_the_shared_load():
    async def go():
        c = SharedCache(ttl=1, concurrency=1)
        a = asyncio.create_task(c.get("k", lambda: time.sleep(0.1) or "ok"))
        await asyncio.sleep(0.02)
        b = asyncio.create_task(c.get("k", lambda: "second load"))
        await asyncio.sleep(0)
        a.cancel()
        assert await b == "ok"
    asyncio.run(go())


def test_limit_returns_503_and_slot_is_released_on_disconnect():
    async def forever():
        while True:
            yield "data: x\n\n"
            await asyncio.sleep(0.01)

    async def go():
        lim = StreamLimiter(1)
        assert lim.acquire()
        assert (await request(LimitedSSE(forever(), lim)))[0] == 503
        assert lim.active == 1
        lim.release()
        assert (await request(LimitedSSE(forever(), lim), until_body=2))[0] == 200
        assert lim.active == 0
    asyncio.run(go())


def test_slot_is_released_when_send_fails_before_generator_starts():
    async def never():
        yield "x"

    async def go():
        lim = StreamLimiter(1)

        async def receive():
            await asyncio.Event().wait()

        async def send(_):
            raise OSError

        with pytest.raises(BaseException):
            await LimitedSSE(never(), lim)({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)
        assert lim.active == 0
    asyncio.run(go())


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(api, "cache", SharedCache(ttl=1.5, concurrency=4))
    monkeypatch.setattr(api, "streams", StreamLimiter(60))
    return monkeypatch


def test_50_streams_of_one_site_run_one_query(fresh):
    calls = []
    fresh.setattr(api, "_site_live", lambda site: calls.append(site) or {"site": site})

    async def go():
        return await asyncio.gather(*(request(api.app, SITE_STREAM, until_body=1) for _ in range(50)))
    assert all(s == 200 and b[0].startswith(b"data: ") for s, b in asyncio.run(go()))
    assert calls == ["taipei-hotel"]
    assert api.streams.active == 0


@pytest.mark.parametrize("path", ["/api/stream", SITE_STREAM])
def test_stream_endpoints_enforce_limit(fresh, path):
    fresh.setattr(api, "streams", StreamLimiter(0))
    assert asyncio.run(request(api.app, path))[0] == 503


def test_stream_survives_a_failed_load(fresh):
    def down(_):
        raise RuntimeError("db")
    fresh.setattr(api, "_site_live", down)
    status, bodies = asyncio.run(request(api.app, SITE_STREAM, until_body=1))
    assert status == 200 and bodies == [b": unavailable\n\n"]


def test_health_does_not_use_threadpool():
    assert inspect.iscoroutinefunction(api.health)
    assert inspect.iscoroutinefunction(api.snapshot)


def test_collector_does_not_share_the_public_pool():
    assert api.collector_pool is not api.pool
    assert "collector_pool.connection()" in inspect.getsource(api.Live)
    assert "with pool.connection()" not in inspect.getsource(api.Live)
