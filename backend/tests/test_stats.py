"""即時統計（worker 的 UPDATE_STATS_LUA）、geo.step、回放摘要 summarize 三邊一致（a0e150a、93b21fa、5335bd6）。"""
import asyncio

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import db, geo
from app.replay import summarize
from tests.conftest import FAKE
from tests.tracks import ride

KEY = "stats:t:u"


async def lua_feed(points):
    """照 worker.handle_stats 的方式呼叫 Lua（速度沒給是 -1、精度沒給是 -1）。"""
    await FAKE.delete(KEY)
    applied = []
    for ts, lat, lon, kmh, acc in points:
        applied.append(await db.update_stats(keys=[KEY], args=[ts, lat, lon, -1 if kmh is None else kmh,
                                                               -1 if acc is None else acc, *db.STATS_RULE_ARGS]))
    km, mv, mx, pts = await FAKE.hmget(KEY, "km", "moving_s", "max_kmh", "points")
    return applied, float(km or 0) * 1000, float(mv or 0), float(mx or 0), int(pts or 0)


def py_feed(points):
    anchor, km, mv = None, 0.0, 0.0
    for ts, lat, lon, _, acc in points:
        d, m, anchor = geo.step(anchor, (ts, lat, lon), acc)
        km, mv = km + d, mv + m
    return km, mv


@settings(max_examples=150, deadline=None)
@given(ride())
def test_即時統計Lua和geo_step算出同樣的里程與移動時間(pts):
    """精度好的點（ingest 不會把精度差的點寫進軌跡）依序送進來時，兩邊要一樣。"""
    _, lua_m, lua_mv, _, _ = asyncio.run(lua_feed(pts))
    py_m, py_mv = py_feed(pts)
    assert lua_m == pytest.approx(py_m, rel=1e-9, abs=1e-6)
    assert lua_mv == pytest.approx(py_mv, rel=1e-9, abs=1e-6)


@settings(max_examples=150, deadline=None)
@given(ride())
def test_回放摘要和geo_step算出同樣的里程與移動時間(pts):
    rows = [[ts, lat, lon, None, kmh, None, acc] for ts, lat, lon, kmh, acc in pts]
    s = summarize(rows)
    py_m, py_mv = py_feed(pts)
    assert s["km"] == round(py_m / 1000, 2)
    assert s["moving_ms"] == int(py_mv * 1000)


@settings(max_examples=150, deadline=None)
@given(ride())
def test_即時統計Lua和回放摘要的極速一樣(pts):
    """12-09 反例：Lua 有算第一個點和瞬移那一步的回報速度，回放摘要沒算，騎乘中和結束後的極速對不上。"""
    _, _, _, lua_max, _ = asyncio.run(lua_feed(pts))
    rows = [[ts, lat, lon, None, kmh, None, acc] for ts, lat, lon, kmh, acc in pts]
    s = summarize(rows)
    if any(kmh is not None for *_, kmh, _ in pts):
        assert s["max_kmh"] == round(lua_max, 1)


@settings(max_examples=100, deadline=None)
@given(ride(), st.randoms(use_true_random=False))
def test_即時統計_重送與亂序的舊點不會重複計算(pts, rnd):
    """a0a8ecc／327b858：Stream 重送、舊點晚到（Lua 用 lts 去重），結果要和只送一次一樣。"""
    _, km1, mv1, mx1, n1 = asyncio.run(lua_feed(pts))
    replay = []
    for i, p in enumerate(pts):
        replay.append(p)
        for _ in range(rnd.randrange(3)):          # 每送一點後，隨機補 0～2 個已經送過的點（重送或晚到）
            replay.append(pts[rnd.randrange(i + 1)])
    applied, km2, mv2, mx2, n2 = asyncio.run(lua_feed(replay))
    assert (km2, mv2, mx2, n2) == (km1, mv1, mx1, n1)
    assert sum(applied) == len(pts)


def test_即時統計_精度差的點只算點數不算里程():
    t = 1_700_000_000_000
    pts = [(t, 25.0, 121.5, 30.0, 10), (t + 5_000, 25.001, 121.5, 200.0, 80), (t + 10_000, 25.0005, 121.5, 30.0, 10)]
    applied, km, mv, mx, n = asyncio.run(lua_feed(pts))
    assert applied == [1, 1, 1]
    assert n == 3
    assert mx == 30.0                       # 精度差的點的 200 km/h 不進極速
    assert km == pytest.approx(geo.haversine_m(25.0, 121.5, 25.0005, 121.5), abs=1e-3)


def test_即時統計_極速不收250以上的速度():
    t = 1_700_000_000_000
    applied, _, _, mx, _ = asyncio.run(lua_feed([(t, 25.0, 121.5, 300.0, 5), (t + 5_000, 25.0, 121.5, 250.0, 5),
                                                 (t + 10_000, 25.0, 121.5, 88.0, 5)]))
    assert mx == 88.0


def test_回放摘要_平均速度不超過極速():
    """5335bd6：位置瞬移但手機回報速度很低時，平均速度不能比極速快。"""
    t = 1_700_000_000_000
    rows = [[t + i * 10_000, 25.0 + i * 0.006, 121.5, None, 20.0, None, 5] for i in range(10)]  # 10 秒 660 m＝238 km/h
    s = summarize(rows)
    assert s["max_kmh"] == 20.0
    assert s["avg_kmh"] == 20.0


@given(ride())
def test_回放摘要_各數值不為負且平均不超過極速(pts):
    rows = [[ts, lat, lon, None, kmh, None, acc] for ts, lat, lon, kmh, acc in pts]
    s = summarize(rows)
    assert s["km"] >= 0 and s["moving_ms"] >= 0 and s["climb_m"] >= 0 and s["stops"] >= 0
    if s["max_kmh"] > 0:
        assert s["avg_kmh"] <= s["max_kmh"] + 0.05     # 兩個都四捨五入到 0.1
    assert s["moving_ms"] <= s["duration_ms"]
