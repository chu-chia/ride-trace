"""回放快取（replay.cached_tracks）：行程結束後快取內容要等於用軌跡重算的結果。
進行中看過回放（快取 30 秒）、之後又有新點、再結束：不能拿到結束前的舊快取。"""
import asyncio
import time

from hypothesis import given, settings
from hypothesis import strategies as st

from app import ingest as ing
from app import replay, trips
from app.db import K
from tests.conftest import FAKE, reset

TID, USERS = "9", ["1", "2"]


async def live_trip():
    await FAKE.hset(K.trip(TID), mapping={"status": "live", "owner": "1", "name": "測試"})
    for u in USERS:
        await FAKE.hset(K.user(u), mapping={"username": f"u{u}"})
        await FAKE.sadd(K.members(TID), u)
        await FAKE.sadd(K.active(TID), u)
        await FAKE.set(K.active_trip(u), TID)


async def send(u, ts, k, kmh):
    await ing.ingest(u, ing.Fix(ts=ts, lat=25.04 + k * 0.0004, lon=121.56 + (0.0002 if u == "2" else 0),
                                speed=None if kmh is None else kmh / 3.6, acc=5))


steps = st.lists(st.tuples(st.sampled_from(USERS), st.integers(1_000, 20_000), st.one_of(st.none(), st.floats(0, 90))),
                 min_size=1, max_size=20)


@settings(max_examples=40, deadline=None)
@given(before=steps, after=steps, how=st.sampled_from(["finish", "each_end"]))
def test_結束後回放快取等於重算(before, after, how):
    reset()

    async def go():
        await live_trip()
        t = int(time.time() * 1000) - 3600_000
        k = 0
        for u, gap, kmh in before:
            t += gap; k += 1
            await send(u, t, k, kmh)
        await replay.cached_tracks(TID, USERS, False)       # 進行中有人開回放：快取 30 秒
        for u, gap, kmh in after:
            t += gap; k += 1
            await send(u, t, k, kmh)
        if how == "finish":
            await trips.end_whole_trip(TID, "測試", "1")
        else:
            for u in USERS:
                await trips.finish_record(TID, u)
        await asyncio.sleep(0)
        for task in [x for x in asyncio.all_tasks() if x is not asyncio.current_task()]:
            await task                                      # 背景的 replay.warm
        assert await FAKE.hget(K.trip(TID), "status") == "ended"
        cached = await replay.cached_tracks(TID, USERS, True)
        fresh = await replay._tracks(TID, USERS)
        assert cached == fresh
        # 統計（首頁、行程頁看的）和回放摘要一致
        for u in USERS:
            km, max_kmh = await FAKE.hmget(K.stats(TID, u), "km", "max_kmh")
            s = fresh[u]["summary"]
            if km is not None:
                assert float(km) == s["km"]
                assert float(max_kmh) == s["max_kmh"]
        ttl = await FAKE.ttl(f"cache:replay:{TID}")
        assert ttl > 30                                     # 換成 7 天的快取，不是進行中那份 30 秒的

    asyncio.run(go())
