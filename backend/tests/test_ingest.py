"""ingest.py：位置回報寫入流程。用 fakeredis 跑真的 ingest()，不用 docker。"""
import asyncio
import time

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app import ingest as ing
from app.db import K
from tests.conftest import FAKE, reset

UID, TID = "u1", "t1"


async def live_trip():
    await FAKE.set(K.active_trip(UID), TID)
    await FAKE.hset(K.trip(TID), mapping={"status": "live"})
    await FAKE.sadd(K.active(TID), UID)
    await FAKE.sadd(K.members(TID), UID)


def now_ms():
    return int(time.time() * 1000)


def send(**kw):
    kw.setdefault("lat", 25.04)
    kw.setdefault("lon", 121.56)
    return asyncio.run(ing.ingest(UID, ing.Fix(**kw)))


def track_ts():
    rows = asyncio.run(FAKE.xrange(K.track(TID, UID)))
    return [int(f["ts"]) for _, f in rows]


@pytest.fixture
def trip(fake_redis):
    asyncio.run(live_trip())


# ---- 時間 ----

def test_手機時間超前5分鐘以上_改用伺服器時間(trip):
    """d9d4ad5：不然之後的正常點都會被當成舊點。"""
    before = now_ms()
    send(ts=before + 10 * 60_000)
    after = now_ms()
    [ts] = track_ts()
    assert before <= ts <= after


def test_手機時間超前5分鐘內_照用手機時間(trip):
    ts = now_ms() + 4 * 60_000
    send(ts=ts)
    assert track_ts() == [ts]


def test_超過一天前的點不收(trip):
    with pytest.raises(HTTPException) as e:
        send(ts=now_ms() - 25 * 3600_000)
    assert e.value.status_code == 400
    assert track_ts() == []


@pytest.mark.parametrize("lat,lon", [(91, 121), (-91, 121), (25, 181), (25, -181)])
def test_座標不合法不收(trip, lat, lon):
    with pytest.raises(HTTPException) as e:
        send(lat=lat, lon=lon)
    assert e.value.status_code == 400


# ---- 亂序 ----

@settings(max_examples=40, deadline=None)
@given(st.lists(st.integers(0, 3_000_000), min_size=1, max_size=25))
def test_亂序送來的點_軌跡只收比上一點新的而且照時間遞增(offsets):
    """a0a8ecc：行程中略過亂序的舊回報點；軌跡 Stream 裡的 ts 一定嚴格遞增。"""
    reset()
    asyncio.run(live_trip())
    base = now_ms() - 3_600_000
    newest, expect = None, []
    for off in offsets:
        res = send(ts=base + off, lat=25.04 + off * 1e-8)
        stale = newest is not None and base + off <= newest
        assert res["stale"] is stale
        if not stale:
            newest = base + off
            expect.append(newest)
    assert track_ts() == expect


# ---- 網頁＋Traccar 同時開 ----

def test_Traccar20秒內有點_網頁的點只當心跳不進軌跡(trip):
    """2567a29：兩邊交錯會讓軌跡鋸齒，以 Traccar 為準。"""
    t = now_ms() - 60_000
    send(ts=t, src="traccar")
    res = send(ts=t + 5_000, src="web", lat=25.05)
    assert res["dup"] is True
    assert track_ts() == [t]
    assert asyncio.run(FAKE.ttl(K.hb(TID, UID))) > 0


def test_Traccar超過20秒沒送_網頁接手(trip):
    t = now_ms() - 60_000
    send(ts=t, src="traccar")
    res = send(ts=t + 21_000, src="web", lat=25.05)
    assert "dup" not in res
    assert track_ts() == [t, t + 21_000]


# ---- 精度、速度、海拔 ----

def test_精度太差的點_只更新位置不進軌跡與足跡(trip):
    t = now_ms() - 10_000
    res = send(ts=t, acc=80)
    assert (res["rough"], res["footprint"]) == (True, False)
    assert track_ts() == []
    assert asyncio.run(FAKE.geopos(K.geo(TID), UID))[0] is not None


@pytest.mark.parametrize("speed,alt,keep_speed,keep_alt", [
    (70.0, 4000.0, False, True),      # 252 km/h 超過上限
    (-1.0, 4600.0, False, False),     # 負速度、海拔高過玉山太多
    (69.0, -100.0, True, True),
])
def test_不合理的速度與海拔當成沒回報_位置照收(trip, speed, alt, keep_speed, keep_alt):
    send(ts=now_ms() - 10_000, speed=speed, alt=alt)
    [(_, f)] = asyncio.run(FAKE.xrange(K.track(TID, UID)))
    assert ("speed" in f, "alt" in f) == (keep_speed, keep_alt)


# ---- 心跳 ----

@pytest.mark.parametrize("speed,expect", [(None, 90), (0.0, 600), (1.38, 600), (1.39, 90), (20.0, 90)])
def test_停著時失聯門檻放寬到10分鐘(speed, expect):
    """4421391：5 km/h 以下（1.389 m/s）算停著。"""
    assert ing.heartbeat_s(speed) == expect


# ---- 時間格式 ----

@pytest.mark.parametrize("raw,expect", [
    (None, None), ("", None), ("abc", None),
    ("1700000000", 1_700_000_000_000), (1700000000.5, 1_700_000_000_500), ("1700000000000", 1_700_000_000_000),
    ("2026-12-09T01:02:03Z", 1_796_778_123_000), ("2026-12-09T09:02:03+08:00", 1_796_778_123_000),
])
def test_時間戳各種格式(raw, expect):
    assert ing._ts(raw) == expect


# ---- Traccar／OsmAnd 端點 ----

@pytest.fixture
def client(trip):
    asyncio.run(FAKE.set(K.device("dev1"), UID))
    app = FastAPI()
    app.include_router(ing.router)
    return TestClient(app)


def test_Traccar_iOS用表單格式回報不會500(client):
    """4766175：iOS Traccar Client 用 x-www-form-urlencoded。速度單位是節。"""
    ts = now_ms() // 1000 - 30
    res = client.post("/osmand", content=f"id=dev1&lat=25.05&lon=121.55&speed=10&timestamp={ts}",
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert res.status_code == 200
    assert res.json()["trip"] == TID
    [(_, f)] = asyncio.run(FAKE.xrange(K.track(TID, UID)))
    assert (f["src"], f["ts"], f["speed"]) == ("traccar", str(ts * 1000), "5.14444")


def test_Traccar_JSON格式_電量0到1換成百分比(client):
    ts = now_ms() - 30_000
    body = {"device_id": "dev1", "location": {"timestamp": ts, "coords": {"latitude": 25.05, "longitude": 121.55},
                                              "battery": {"level": 0.42}}}
    assert client.post("/osmand", json=body).status_code == 200
    [(_, f)] = asyncio.run(FAKE.xrange(K.track(TID, UID)))
    assert f["batt"] == "42.0"   # Fix.batt 是 float


def test_Traccar_沒綁定的裝置403(client):
    assert client.get("/osmand", params={"id": "nobody", "lat": 25, "lon": 121}).status_code == 403


def test_Traccar_缺欄位400(client):
    assert client.get("/osmand", params={"id": "dev1"}).status_code == 400


@pytest.mark.parametrize("q,body,expect", [
    ({"alarm": "SOS"}, {}, "sos"),
    ({}, {"location": {"extras": {"alarm": " sos "}}}, "sos"),
    ({}, {"location": {"event": "sos"}}, "sos"),
    ({}, {"location": "壞掉的格式"}, ""),
    ({}, [], ""),
])
def test_SOS警報欄位各種位置(q, body, expect):
    assert ing._alarm(q, body) == expect


weird = st.one_of(st.none(), st.floats(allow_nan=True, allow_infinity=True))


@settings(max_examples=150, deadline=None)
@given(alt=weird, speed=weird, heading=weird, acc=weird, batt=weird)
def test_各欄位帶NaN或無限大_不會寫進軌跡與統計(alt, speed, heading, acc, batt):
    """OsmAnd 協定的 query string 用 float() 解析，"nan"、"inf" 都進得來。軌跡裡不能有 nan／inf，
    worker 的統計 Lua 也要照常（不會因為 acc 是 nan 而出錯）。"""
    import math

    from app import db

    reset()
    asyncio.run(live_trip())
    t = now_ms() - 60_000
    for k in range(2):
        send(ts=t + k * 5_000, lat=25.04 + k * 0.001, alt=alt, speed=speed, heading=heading, acc=acc, batt=batt)
    rows = asyncio.run(FAKE.xrange(K.track(TID, UID)))
    for _, f in rows:
        for key in ("alt", "speed", "heading", "acc", "batt"):
            if key in f:
                assert math.isfinite(float(f[key])), (key, f[key])
    # worker.handle_stats 的呼叫方式
    for _, f in rows:
        kmh = float(f["speed"]) * 3.6 if f.get("speed") else -1
        asyncio.run(db.update_stats(keys=[K.stats(TID, UID)], args=[f["ts"], f["lat"], f["lon"], kmh, f.get("acc") or -1,
                                                                    *db.STATS_RULE_ARGS]))
    km = asyncio.run(FAKE.hget(K.stats(TID, UID), "km"))
    assert km is None or math.isfinite(float(km))


@settings(max_examples=40, deadline=None)
@given(st.lists(st.tuples(st.integers(1_000, 7_200_000), st.floats(-0.01, 0.01), st.floats(-0.01, 0.01),
                          st.one_of(st.none(), st.floats(1, 120))), min_size=1, max_size=30))
def test_迷霧總表等於各日各時段格子的聯集(steps):
    """fog:{uid}:all 和 fog:{uid}:{日}:{時段} 要一致（足跡頁看總表，時段篩選看分表）；跨午夜、跨時段、精度差的點都一樣。"""
    reset()
    t, lat, lon = now_ms() - 20 * 3600_000, 25.04, 121.56
    for gap, dlat, dlon, acc in steps:
        t += gap
        lat, lon = lat + dlat, lon + dlon
        if t > now_ms():
            break
        send(ts=t, lat=lat, lon=lon, acc=acc)
    keys = [k for k in asyncio.run(FAKE.keys(f"fog:{UID}:*")) if not k.endswith(":all")]
    union = set().union(*[asyncio.run(FAKE.smembers(k)) for k in keys]) if keys else set()
    assert asyncio.run(FAKE.smembers(f"fog:{UID}:all")) == union
