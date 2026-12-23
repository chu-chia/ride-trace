"""iPhone App：通知收件匣（inbox.py）、背景同步（appsync.py）、App 的點和 Traccar 並存。"""
import asyncio
import json
import time

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app import appsync, inbox, ingest, push, race
from app.auth import current_uid
from app.db import K
from tests.conftest import FAKE
from tests.test_race import GO, T, setup

SOS = {"title": "SOS 求救・測試", "body": "阿華：求救", "url": "/trip?id=7", "tag": "7-sos-1", "renotify": True, "urgent": True}
LAG = {"title": "落隊・測試", "body": "阿華：落後 2 km", "url": "/trip?id=7", "tag": "7-behind", "renotify": True, "urgent": False}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean(fake_redis):
    yield


@pytest.fixture
def api():
    app = FastAPI()
    app.include_router(appsync.router)

    async def who(request: Request):
        return request.headers["x-uid"]
    app.dependency_overrides[current_uid] = who
    return TestClient(app)


def sync(api, uid="1", **q):
    res = api.get("/api/app/sync", params=q, headers={"x-uid": uid})
    assert res.status_code == 200, res.text
    return res.json()


# ---- 收件匣 ----

def test_沒在用App的人_不寫收件匣():
    assert run(inbox.put("1", SOS)) == (0, 0)
    assert run(FAKE.exists(inbox.inbox_key("1"))) == 0


def test_第一次來拿只給位置_之後的通知依序拿到_不重複(api):
    first = sync(api)
    assert first == {"last": "0-0", "items": [], "trip": None, "fast": False}
    assert run(inbox.put("1", LAG)) == (1, 1)
    assert run(inbox.put("1", SOS)) == (1, 1)
    got = sync(api, after=first["last"])
    assert [(x["title"], x["tag"], x["urgent"]) for x in got["items"]] == [
        ("落隊・測試", "7-behind", False), ("SOS 求救・測試", "7-sos-1", True)]
    assert got["last"] == got["items"][-1]["id"]
    assert sync(api, after=got["last"])["items"] == []


def test_重新打開App_不補跳以前的通知(api):
    sync(api)
    run(inbox.put("1", LAG))
    newest = run(FAKE.xrevrange(inbox.inbox_key("1"), count=1))[0][0]
    assert sync(api) == {"last": newest, "items": [], "trip": None, "fast": False}


def test_斷線太久_一般通知過十分鐘不跳_SOS留一小時(api):
    sync(api)
    now = int(time.time() * 1000)

    async def old():
        for mins, p in ((61, SOS), (50, SOS), (11, LAG), (9, LAG)):
            await FAKE.xadd(inbox.inbox_key("1"), {"d": json.dumps(p)}, id=f"{now - mins * 60_000}-0")
    run(old())
    got = sync(api, after="0-0")
    assert [(round((now - x["ts"]) / 60_000), x["tag"]) for x in got["items"]] == [(50, "7-sos-1"), (9, "7-behind")]
    assert got["last"] == f"{now - 9 * 60_000}-0"


def test_超過90秒沒來拿_照樣寫進去但不算送達():
    async def go():
        await FAKE.set(inbox.app_key("1"), int(time.time() * 1000) - 91_000)
        return await inbox.put("1", SOS), await FAKE.xlen(inbox.inbox_key("1"))
    assert run(go()) == ((0, 1), 1)


def test_收件匣最多留50則():
    async def go():
        await FAKE.set(inbox.app_key("1"), int(time.time() * 1000))
        for _ in range(60):
            await inbox.put("1", LAG)
        return await FAKE.xlen(inbox.inbox_key("1"))
    assert run(go()) == 50


def test_沒設WebPush金鑰_App照樣收得到_送達台數算進去(api, monkeypatch):
    monkeypatch.setattr(push, "PRIVATE_KEY", "")
    assert run(push.send_to_user("1", LAG)) == 0          # 沒 App、沒 Web Push
    assert run(FAKE.exists("user:1:push_last")) == 0
    monkeypatch.setattr(FAKE, "execute_command", _skip_ts(FAKE.execute_command))
    sync(api)
    assert run(push.send_to_user("1", LAG)) == 1
    last = run(FAKE.hgetall("user:1:push_last"))
    assert (last["ok"], last["total"]) == ("1", "1")


def _skip_ts(orig):
    """fakeredis 沒有 TimeSeries"""
    async def f(*a, **kw):
        return 1 if str(a[0]).startswith("TS.") else await orig(*a, **kw)
    return f


def test_after格式不對_拒絕(api):
    assert api.get("/api/app/sync", params={"after": "$"}, headers={"x-uid": "1"}).status_code == 400


# ---- 行程狀態：App 靠它決定要不要停 ----

async def trip(status="live", members=("1", "2"), active=("1", "2"), roles=None):
    await FAKE.hset(K.trip("9"), mapping={"status": status, "name": "測試"})
    if members:
        await FAKE.sadd(K.members("9"), *members)
    if active:
        await FAKE.sadd(K.active("9"), *active)
    if roles:
        await FAKE.hset(K.role("9"), mapping=roles)


@pytest.mark.parametrize("kw, want", [
    ({}, "live"),
    ({"status": "planned", "active": ()}, "planned"),
    ({"status": "ended", "active": ()}, "done"),
    ({"active": ("2",)}, "done"),                       # 自己先結束，別人還在騎
    ({"members": ("2",), "active": ("2",)}, "done"),    # 被移出
    ({"roles": {"1": "viewer"}}, "done"),               # 改成只看
    ({"roles": {"1": "car"}}, "live"),                  # 後援車照樣回報
])
def test_行程狀態(api, kw, want):
    run(trip(**kw))
    assert sync(api, trip="9")["trip"] == want


def test_行程不存在_當成結束(api):
    assert sync(api, trip="404")["trip"] == "done"


# ---- 比賽中加快定位：和 race-core.js 的 wantsFastGps 同一套規則 ----

def fast(api, uid="1"):
    race.CFG.clear()
    return sync(api, uid, trip=T)["fast"]


def test_同時出發_起跑後才加快_完賽或放棄就恢復(api):
    run(setup(go=None))
    assert fast(api) is False
    run(FAKE.set(K.race_go(T), GO))
    assert fast(api) is True
    run(FAKE.hset(K.race_rider(T, "1"), mapping={"t0": GO, "km": 2}))
    assert fast(api) is True
    run(FAKE.hset(K.race_rider(T, "1"), "total", 100_000))
    assert fast(api) is False
    run(FAKE.sadd(K.race_dnf(T), "2"))
    assert (fast(api, "2"), fast(api, "3")) == (False, True)


def test_計時賽_離起點線300公尺內才加快(api):
    run(setup("tt"))                                    # 起點線在 1.0 km
    for km, want in ((0.69, False), (0.71, True), (1.29, True), (1.31, False)):
        run(FAKE.hset(K.race_rider(T, "1"), "km", km))
        assert fast(api) is want, km
    run(FAKE.hset(K.race_rider(T, "1"), "t0", GO))      # 出發後不管在哪都加快
    assert fast(api) is True


def test_沒有比賽的行程_不加快(api):
    race.CFG.clear()
    run(trip())
    assert sync(api, trip="9")["fast"] is False


# ---- App 的點 ----

async def rider():
    await FAKE.set(K.active_trip("1"), "9")
    await trip()


def fix(src, ts, lat=25.04):
    return run(ingest.ingest("1", ingest.Fix(lat=lat, lon=121.56, acc=5, speed=8, ts=ts, src=src)))


def test_App的點寫進軌跡_來源記成app():
    run(rider())
    now = int(time.time() * 1000)
    assert fix("app", now)["trip"] == "9"
    [(_, row)] = run(FAKE.xrange(K.track("9", "1")))
    assert (row["src"], row["ts"]) == ("app", str(now))


def test_Traccar也在送_App的點讓給Traccar_停20秒後App接手():
    run(rider())
    now = int(time.time() * 1000)
    fix("traccar", now - 60_000)
    assert fix("app", now - 59_000).get("dup") is True
    assert fix("app", now - 30_000).get("dup") is None
    assert [f["src"] for _, f in run(FAKE.xrange(K.track("9", "1")))] == ["traccar", "app"]
