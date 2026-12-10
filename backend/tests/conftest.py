"""測試共用設定：app.db 匯入前把 Redis 換成 fakeredis（含 Lua），不需要真的 Redis，也不碰 data/ 的真實軌跡。"""
import os

import fakeredis
import pytest
import redis.asyncio as aioredis

os.environ.setdefault("REDIS_URL", "redis://fake")
FAKE = fakeredis.FakeAsyncRedis(decode_responses=True)
aioredis.from_url = lambda *a, **kw: FAKE  # app.db 在匯入時呼叫 from_url，Lua script 也註冊在這個假連線上


@pytest.fixture
def fake_redis():
    """每個測試前清空；hypothesis 每個例子要自己呼叫 reset()。"""
    import asyncio

    asyncio.run(FAKE.flushall())
    return FAKE


def reset():
    import asyncio

    asyncio.run(FAKE.flushall())
