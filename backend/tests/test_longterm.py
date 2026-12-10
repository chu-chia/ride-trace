"""longterm.py：累計統計（/me/stats）。改成批次查格子鄉鎮後，結果要和逐格查一樣。"""
import asyncio

from app import longterm as lt
from app.db import K
from tests.conftest import FAKE


def test_最常去的地方_依鄉鎮加總熱門格子_取前8名(fake_redis):
    uid = "u1"

    async def go():
        # 10 個鄉鎮，每個鄉鎮 3 格；鄉鎮 i 的格子點數 = i+1，總和 3(i+1)
        for i in range(10):
            await FAKE.hset(f"town:T{i}", mapping={"name": f"鄉{i}", "county": "縣"})
            for j in range(3):
                cell = f"{i}:{j}"
                await FAKE.zadd(f"heat:{uid}", {cell: i + 1})
                await FAKE.hset("celltown", cell, f"T{i}")
        await FAKE.zadd(f"heat:{uid}", {"99:99": 100})        # 不在任何鄉鎮（快取記成 "-"）
        await FAKE.hset("celltown", "99:99", "-")
        await FAKE.hset(K.daykm(uid), mapping={"20261101": 10.5, "20261102": 4.5, "20261201": 1})
        return await lt.my_stats(uid=uid)

    s = asyncio.run(go())
    assert [p["id"] for p in s["places"]] == [f"T{i}" for i in range(9, 1, -1)]
    assert s["places"][0] == {"id": "T9", "name": "鄉9", "county": "縣", "points": 30}
    assert s["places"][-1] == {"id": "T2", "name": "鄉2", "county": "縣", "points": 9}
    assert s["total_km"] == 16.0
    assert s["days"] == 3
    assert s["months"] == [{"month": "202611", "km": 15.0}, {"month": "202612", "km": 1.0}]
