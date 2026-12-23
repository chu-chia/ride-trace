"""競速模式：越線內插、分段、全場最快、偷跑、偏離、亂序與重送、名次與差距、設定 API、回放資料。"""
import asyncio

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app import events, race, race_api, replay, trips, worker
from app.auth import current_uid
from app.db import K
from app.events import event_from_stream
from tests.conftest import FAKE, reset

T = "7"
GO = 1_700_000_000_000
MARKS = [1.0, 3.0, 5.0]   # 起點線、S1、終點線


def run(coro):
    return asyncio.run(coro)


async def setup(mode="race", riders=("1", "2", "3"), go=GO, penalty=10, marks=MARKS):
    race.CFG.clear()
    race.LATER.clear()
    await FAKE.hset(K.trip(T), mapping={"name": "測試賽", "owner": "1", "status": "live", "race": mode, "route": "r1"})
    await FAKE.sadd(K.members(T), *riders)
    await FAKE.sadd(K.active(T), *riders)
    for u in riders:
        await FAKE.hset(K.user(u), mapping={"username": f"u{u}", "nickname": f"騎士{u}"})
    names = ["起點線", *[f"S{i}" for i in range(1, len(marks) - 1)], "終點線"]
    await race.save_cfg(T, {"mode": mode, "penalty_s": penalty, "rid": "r1",
                            "marks": [{"name": n, "km": k, "lat": 24, "lon": 121, "hd": 0} for n, k in zip(names, marks)]})
    if go and mode == "race":
        await FAKE.set(K.race_go(T), go)


async def ride(uid, pts, on=True):
    """pts：[(離 GO 幾秒, km)]"""
    for s, km in pts:
        await race.on_point(T, uid, km, on, GO + round(s * 1000))


async def table():
    return await race.standings(T, await race.load_cfg(T))


def rows(res):
    return {x["uid"]: x for x in res["rows"]}


async def types():
    return [f["type"] for _, f in await FAKE.xrange(K.events(T))]


@pytest.fixture(autouse=True)
def clean(fake_redis):
    yield


# ---- 越線與分段 ----

def test_越線時間依里程比例內插():
    async def go():
        await setup()
        await ride("1", [(-5, 0.99), (0, 0.99), (10, 1.09), (100, 2.9), (110, 3.1), (200, 4.95), (204, 5.05)])
        return rows(await table())["1"]
    x = run(go())
    assert x["state"] == "FIN"
    assert x["splits"] == [105_000, 97_000]      # S1 在 105 秒、終點在 202 秒
    assert x["total"] == 202_000 and x["pen"] == 0


def test_計時賽從自己通過起點線開始算():
    async def go():
        await setup("tt")
        await ride("1", [(0, 0.9), (10, 1.1), (110, 3.0), (210, 5.0)])
        await ride("2", [(500, 0.9), (510, 1.1), (600, 3.0), (690, 5.0)])
        return await table(), await types()
    res, ev = run(go())
    a, b = rows(res)["1"], rows(res)["2"]
    assert (a["total"], a["splits"]) == (205_000, [105_000, 100_000])
    assert (b["total"], b["splits"]) == (185_000, [95_000, 90_000])
    assert [x["uid"] for x in res["rows"]] == ["2", "1", "3"]
    assert (b["gap"], a["gap"]) == (None, 20_000)
    assert ev.count("race_start") == 2


def test_計時賽停在起點線上_GPS飄過線不會開始計時():
    async def go(speed):
        await FAKE.flushall()
        await setup("tt")
        pts = [(i, 1.0 + d) for i, d in enumerate([-0.004, 0.0, 0.006, 0.002, 0.009, 0.0, 0.012])]
        for s, km in pts:
            await race.on_point(T, "1", km, True, GO + s * 1000, speed)
        waiting = rows(await table())["1"]["state"]
        for s, km, v in [(60, 1.0, 0.0), (61, 1.005, 5.0), (62, 1.015, 10.0), (162, 3.0, 20.0), (262, 5.0, 20.0)]:
            await race.on_point(T, "1", km, True, GO + s * 1000, v)
        return waiting, rows(await table())["1"]
    waiting, x = run(go(0.3))
    assert waiting == "WAIT"
    assert x["splits"] == [101_998, 100_000]     # 60 秒那一點還停著，之後才出發（停在線前 1 cm，內插差 2 毫秒）


def test_計時賽騎回起點線後面_重新出發():
    async def go():
        await setup("tt")
        await ride("1", [(0, 0.9), (10, 1.1), (60, 1.5), (120, 0.9)])
        back = rows(await table())["1"]["state"]
        await ride("1", [(200, 0.95), (205, 1.05), (300, 3.0), (400, 5.0)])
        return back, rows(await table())["1"]
    back, x = run(go())
    assert back == "WAIT" and x["total"] == 197_500


def test_重送與亂序的點不會重複計時():
    pts = [(-1, 0.98), (5, 1.05), (50, 2.0), (100, 3.2), (150, 4.0), (200, 5.2)]

    async def go(seq):
        await FAKE.flushall()
        await setup()
        await ride("1", seq)
        return rows(await table())["1"], await FAKE.xlen(K.race_splits(T)), await FAKE.zcard(K.race_finish(T))
    once, n1, f1 = run(go(pts))
    twice, n2, f2 = run(go([p for p in pts for _ in range(2)] + pts[:3]))
    assert once == twice and (n1, f1) == (n2, f2) == (3, 1)


def test_燈滅前超過起點線算偷跑_加罰秒():
    async def go():
        await setup()
        await ride("1", [(-1, 0.98), (1, 1.10), (100, 3.0), (200, 5.0)])     # 燈滅那一刻在 1.04
        await ride("2", [(-1, 1.005), (1, 1.015), (100, 3.0), (201, 5.0)])   # 1.01：15 m 內是 GPS 誤差
        return rows(await table()), await types()
    x, ev = run(go())
    assert (x["1"]["pen"], x["1"]["total"]) == (10, 210_000)
    assert (x["2"]["pen"], x["2"]["total"]) == (0, 201_000)
    assert ev.count("race_jump") == 1


def test_燈滅前很久沒有新的點_不能證明偷跑就不罰():
    async def go():
        await setup()
        await ride("1", [(-12, 0.98), (1, 1.02), (100, 3.0), (200, 5.0)])    # 停著 12 秒沒送點，燈滅後才起步
        await ride("2", [(-12, 1.05), (1, 1.10), (100, 3.0), (201, 5.0)])    # 燈滅前那一點就已經超過起點線
        return rows(await table()), await types()
    x, ev = run(go())
    assert (x["1"]["pen"], x["1"]["total"]) == (0, 200_000)
    assert (x["2"]["pen"], x["2"]["total"]) == (10, 211_000)
    assert ev.count("race_jump") == 1


def test_計時賽起步前很久沒有新的點_用當下速度回推過線時間():
    async def go():
        await setup("tt")
        for s, km, v in [(0, 0.98, 0.0), (30, 1.02, 10.0), (128, 3.0, 20.0), (228, 5.0, 20.0)]:
            await race.on_point(T, "1", km, True, GO + s * 1000, v)
        return rows(await table())["1"]
    x = run(go())
    assert x["total"] == 200_000     # 過線 20 公尺、10 m/s → 28 秒出發，不是等速內插的 15 秒


def test_燈滅後才有第一個點_剛好在線上也算出發():
    async def go():
        await setup()
        await ride("1", [(2, 1.0), (100, 3.0), (200, 5.0)])
        return rows(await table())["1"]
    x = run(go())
    assert x["total"] == 200_000 and x["pen"] == 0


def test_燈滅時人在很遠的前面不算出發_回來重新過線才算():
    async def go():
        await setup()
        await ride("1", [(-1, 4.0), (5, 4.2), (60, 2.0), (100, 0.9), (110, 1.1), (200, 3.0)])
        return rows(await table())["1"]
    x = run(go())
    assert x["splits"] == [200_000, None] and x["pen"] == 0 and x["next"] == 3


def test_抄捷徑漏過計時點_回到路線才補記_不算全場最快():
    async def go():
        await setup()
        await ride("2", [(-1, 0.99), (100, 3.0)])
        await ride("1", [(-1, 0.99), (10, 1.2), (20, 1.5)])
        await ride("1", [(30, 1.6), (40, 4.0)], on=False)
        await ride("1", [(50, 4.5)])
        return rows(await table())["1"], await FAKE.hgetall(K.race_best(T)), await types()
    x, best, ev = run(go())
    assert x["splits"] == [50_000, None] and x["cut"] == [1]
    assert best == {"1": "100000", "u1": "2"}
    assert ev.count("race_cut") == 1


def test_一秒跳好幾公里當成投影跳段_不內插也不算最快():
    async def go():
        await setup()
        await ride("1", [(-1, 0.99), (10, 1.2), (11, 4.0)])
        return rows(await table())["1"], await FAKE.exists(K.race_best(T))
    x, best = run(go())
    assert x["splits"] == [11_000, None] and x["cut"] == [1] and not best


def test_全場最快只有真的比較快才換人():
    async def go():
        await setup()
        for uid, s in (("1", 100), ("2", 100), ("3", 90)):
            await ride(uid, [(-1, 0.99), (s, 3.0)])
        return await FAKE.hgetall(K.race_best(T)), await types()
    best, ev = run(go())
    assert best == {"1": "90000", "u1": "3"}
    assert ev.count("race_best") == 2     # 第一個人、真的更快的人；平手不換


@settings(max_examples=60, deadline=None)
@given(st.data())
def test_分段加起來等於總時間_不管點怎麼來(data):
    """性質：隨機的速度、間隔、停車、GPS 往回飄，完賽時各分段加總＋罰秒＝總時間，名次表里程不倒退。"""
    reset()
    mode = data.draw(st.sampled_from(["race", "tt"]))
    steps = data.draw(st.lists(st.tuples(st.integers(500, 6000), st.floats(-3, 25)), min_size=10, max_size=80))

    async def go():
        await setup(mode, riders=("1",))
        ts, km, far = -2000, 0.97, 0.0
        await race.on_point(T, "1", km, True, GO + ts)     # 先在線後定位；第一個點就在線前面的人本來就要退回去
        for ms, v in [*steps, *[(3000, 25.0)] * 70]:
            ts += ms
            km = max(0.0, km + v * ms / 1e6)
            await race.on_point(T, "1", km, True, GO + ts)
            x = rows(await table())["1"]
            assert x["next"] == 1 or x["km"] >= far
            far = x["km"] if x["next"] > 1 else 0.0
        return rows(await table())["1"]
    x = run(go())
    assert x["state"] == "FIN"
    assert all(s > 0 for s in x["splits"])
    assert sum(x["splits"]) + x["pen"] * 1000 == x["total"]


# ---- 名次與差距 ----

def test_同時出發的名次與差距():
    async def go():
        await setup()
        await ride("1", [(-1, 0.99), (60, 2.0), (120, 2.9)])
        await ride("2", [(-1, 0.98), (50, 2.0), (120, 3.4)])
        await ride("3", [(-1, 0.97), (80, 2.0), (120, 2.5)])
        return await table()
    res = run(go())
    assert res["phase"] == "run"
    assert [(x["uid"], x["pos"]) for x in res["rows"]] == [("2", 1), ("1", 2), ("3", 3)]
    x = rows(res)
    assert (x["2"]["int"], x["2"]["gap"]) == (None, None)
    assert x["1"]["int"] == x["1"]["gap"] == 25_000            # 2 號在 95 秒騎到 2.9
    assert x["3"]["int"] == round(120_000 - (60 + 60 * 0.5 / 0.9) * 1000)
    assert x["3"]["gap"] == 45_000                             # 2 號在 75 秒騎到 2.5


def test_回報時間不同步時_先對齊再比名次():
    """1 號比較前面，但 2 號的點晚 0.9 秒才送、看起來里程比較多：不能算超車"""
    async def go():
        await setup(riders=("1", "2"))
        await ride("1", [(-1, 0.99), (99, 2.480), (100, 2.500)])
        await ride("2", [(-1, 0.99), (99.9, 2.495), (100.9, 2.513)])
        await FAKE.zadd(K.race_rank(T), {"1": 2, "2": 1})
        return await table()
    res = run(go())
    assert [x["uid"] for x in res["rows"]] == ["1", "2"] and res["passed"] == []
    assert rows(res)["2"]["int"] == 0


def test_超過8公尺才換名次_並記下誰超過誰():
    async def go(km2):
        await FAKE.flushall()
        await setup(riders=("1", "2"))
        await ride("1", [(-1, 0.99), (100, 2.5)])
        await ride("2", [(-1, 0.99), (100, km2)])
        await FAKE.zadd(K.race_rank(T), {"1": 2, "2": 1})
        res = await table()
        return [x["uid"] for x in res["rows"]], res["passed"]
    assert run(go(2.507)) == (["1", "2"], [])
    assert run(go(2.509)) == (["2", "1"], [("2", "1")])


@settings(max_examples=60, deadline=None)
@given(mode=st.sampled_from(["race", "tt"]), data=st.data())
def test_名次表的不變量(mode, data):
    """性質：每個人剛好出現一次；完賽的在前（同時出發）、退賽的最後；差距往後只會變大。"""
    reset()
    users = ["1", "2", "3", "4", "5"]

    async def go():
        await setup(mode, riders=users)
        for u in users:
            await ride(u, [(-1, 0.9)])
        for u in users:
            v = data.draw(st.floats(8, 25))
            n = data.draw(st.integers(0, 60))
            at = data.draw(st.floats(0, 30))
            await ride(u, [(at + i * 10, 0.9 + v * i * 10 / 1000) for i in range(1, n)])
        for u in data.draw(st.sets(st.sampled_from(users), max_size=2)):
            await FAKE.sadd(K.race_dnf(T), u)
        await race.publish(T, commit=True)
        return await table(), await FAKE.zrevrange(K.race_rank(T), 0, -1)
    res, rank = run(go())
    got = [x["uid"] for x in res["rows"]]
    assert sorted(got) == users and got == rank
    states = [x["state"] for x in res["rows"]]
    group = {"FIN": 0, "RUN": 0 if mode == "tt" else 1, "WAIT": 2, "DNF": 3}
    assert [group[s] for s in states] == sorted(group[s] for s in states)
    front = [x for x in res["rows"] if x["state"] in ("FIN", "RUN")]
    for a, b in zip(front, front[1:]):
        assert b["gap"] is not None and b["int"] is not None
        if a["state"] == b["state"] or mode == "tt":
            assert b["gap"] >= (a["gap"] or 0)
            assert b["int"] >= 0
    fin = [x["total"] for x in res["rows"] if x["state"] == "FIN"]
    assert fin == sorted(fin)


def test_全部完賽或退賽_只宣布一次冠軍():
    async def go():
        await setup(riders=("1", "2"))
        await ride("1", [(-1, 0.99), (100, 3.0), (200, 5.0)])
        await ride("2", [(-1, 0.99), (100, 2.0)])
        await race.publish(T, commit=True)
        first = (await table())["phase"]
        await FAKE.sadd(K.race_dnf(T), "2")
        await race.publish(T, commit=True)
        await race.publish(T, commit=True)
        ev = [f for _, f in await FAKE.xrange(K.events(T)) if f["type"] == "race_done"]
        return first, (await table())["phase"], ev
    first, phase, ev = run(go())
    assert (first, phase) == ("run", "done")
    assert [e["text"] for e in ev] == ["比賽結束，冠軍 騎士1 3:20.0"]


def test_後援車和只看的人不參賽():
    async def go():
        await setup()
        await FAKE.hset(K.role(T), mapping={"2": "car", "3": "viewer"})
        await ride("2", [(-1, 0.99), (100, 3.0)])
        return [x["uid"] for x in (await table())["rows"]], await FAKE.exists(K.race_rider(T, "2"))
    assert run(go()) == (["1"], 0)


def test_時間格式先進位再拆():
    assert [race.clock(x) for x in (59_970, 59_940, 5_040, 3_599_960, 3_723_400)] == ["1:00.0", "0:59.9", "0:05.0", "1:00:00.0", "1:02:03.4"]


# ---- worker 串接 ----

def test_worker_把GPS點變成成績_競速不報落隊(monkeypatch):
    """直線路線 0～6 km，騎士 25 m/s 騎完；走真的 handle_alerts。"""
    n = 61
    coords = [[121.0, 24.0 + i * 0.1 / 111.195] for i in range(n)]
    cum = [round(i * 0.1, 3) for i in range(n)]

    async def fake_route(tid):
        return ("r1", coords, cum, 0)

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(worker, "load_route", fake_route)
    for f in ("load_navroute", "check_arrival", "check_speedcam", "check_hazard", "check_stuck", "check_roadevent", "check_weather"):
        monkeypatch.setattr(worker, f, nothing)
    lag = []

    async def spy(tid):
        lag.append(tid)
    monkeypatch.setattr(worker, "check_trip_lag", spy)
    worker.LAST_IDX.clear()

    async def go():
        await setup(riders=("1", "2"))
        for i in range(-3, 220):
            km = 0.98 + max(0, i) * 0.025
            await worker.handle_alerts([(f"{i}-0", {"trip": T, "uid": "1", "lat": str(24.0 + km / 111.195), "lon": "121.0", "acc": "5",
                                                    "speed": "25", "ts": str(GO + i * 1000)})])
        for t in list(race.LATER.values()):
            await t
        return rows(await table())["1"], await FAKE.zrevrange(K.race_rank(T), 0, -1)
    x, rank = run(go())
    assert x["state"] == "FIN" and not lag and rank[0] == "1"
    assert abs(x["total"] - 160_800) < 1500      # 0.98 → 5.0 km、每秒 25 m
    assert abs(x["splits"][0] - 80_800) < 1500


# ---- API ----

def api():
    app = FastAPI()
    app.include_router(race_api.router)
    app.include_router(trips.router)

    async def as_header(request: Request) -> str:
        return request.headers["x-uid"]
    app.dependency_overrides[current_uid] = as_header
    app.dependency_overrides[trips.reader] = lambda: "1"
    return TestClient(app)


@pytest.fixture
def line(monkeypatch):
    coords = [[121.0, 24.0 + i * 0.01] for i in range(11)]

    async def load(rid):
        return (coords, [i * 1.0 for i in range(11)]) if rid else None
    monkeypatch.setattr(race, "load_route_line", load)
    run(FAKE.hset(K.trip(T), mapping={"name": "測試", "owner": "1", "status": "planned", "route": "r1"}))
    run(FAKE.sadd(K.members(T), "1", "2"))
    race.CFG.clear()
    return api()


def put(c, uid="1", **body):
    return c.put(f"/api/trips/{T}/race", json=body, headers={"x-uid": uid})


def test_設定比賽_預設頭尾兩條線_名字與端點自動修正(line):
    d = put(line).json()
    assert d["race"]["mode"] == "race" and d["race"]["penalty_s"] == 10 and d["phase"] == "set"
    assert [(m["name"], m["km"]) for m in d["race"]["marks"]] == [("起點線", 0.2), ("終點線", 9.8)]
    d = put(line, mode="tt", penalty_s=5, marks=[{"km": 0}, {"name": "大彎", "km": 4.5}, {"name": "", "km": 6}, {"km": 10}]).json()
    assert [(m["name"], m["km"]) for m in d["race"]["marks"]] == [("起點線", 0.03), ("大彎", 4.5), ("S2", 6), ("終點線", 9.97)]
    assert d["race"]["marks"][1]["lat"] == 24.045
    assert run(FAKE.hget(K.trip(T), "race")) == "tt"


@pytest.mark.parametrize("marks", [[{"km": 1}], [{"km": 3}, {"km": 2}], [{"km": 1}, {"km": 1.02}], [{"km": i} for i in range(1, 9)]])
def test_計時點不合規則_拒絕(line, marks):
    assert put(line, marks=marks).status_code == 400


def test_只有建立者能設定和起跑_沒路線不能設定(line):
    assert put(line, uid="2").status_code == 403
    assert line.post(f"/api/trips/{T}/race/go", headers={"x-uid": "2"}).status_code == 403
    run(FAKE.hdel(K.trip(T), "route"))
    assert put(line).status_code == 409


def test_起跑_連按只算一次_開始後不能改設定_重新比賽後可以(line):
    put(line)
    go = lambda: line.post(f"/api/trips/{T}/race/go", headers={"x-uid": "1"})  # noqa: E731
    assert go().status_code == 409                      # 行程還沒開始
    run(FAKE.hset(K.trip(T), "status", "live"))
    a = go()
    assert a.status_code == 200 and 9_800 <= a.json()["go"] - a.json()["now"] <= 11_800
    assert go().status_code == 409
    assert run(FAKE.get(K.race_go(T))) == str(a.json()["go"])
    assert put(line).status_code == 409
    d = line.get(f"/api/trips/{T}/race").json()
    assert d["phase"] == "lights" and 5_800 <= d["go"] - d["lights"] <= 7_800
    assert line.post(f"/api/trips/{T}/race/reset", headers={"x-uid": "1"}).json()["phase"] == "grid"
    assert put(line, mode="tt").status_code == 200


def test_計時賽不用按起跑(line):
    put(line, mode="tt")
    run(FAKE.hset(K.trip(T), "status", "live"))
    assert line.post(f"/api/trips/{T}/race/go", headers={"x-uid": "1"}).status_code == 409


def new_trip(c, **body):
    return c.post("/api/trips", json=body, headers={"x-uid": "1"})


def test_首頁開競速_行程標成競速_取消競速後變回一般行程(line):
    run(FAKE.hset(K.user("1"), mapping={"username": "u1", "nickname": "騎士1", "color": "#0a84ff"}))
    t = new_trip(line, name="週日計時賽", kind="race").json()
    assert (t["name"], t["kind"], t.get("race")) == ("週日計時賽", "race", None)      # 還沒設起點線、終點線
    assert [(x["id"], x["kind"]) for x in line.get("/api/trips", headers={"x-uid": "1"}).json()] == [(t["id"], "race")]
    run(FAKE.hset(K.trip(t["id"]), "route", "r1"))
    url = f"/api/trips/{t['id']}/race"
    assert line.put(url, json={"mode": "tt"}, headers={"x-uid": "1"}).status_code == 200
    assert run(FAKE.hmget(K.trip(t["id"]), "kind", "race")) == ["race", "tt"]
    assert line.delete(url, headers={"x-uid": "1"}).json() == {"race": None}
    assert run(FAKE.hmget(K.trip(t["id"]), "kind", "race")) == [None, None]


def test_清掉路線還是競速行程_重新規劃後接著設定(line):
    put(line)
    run(FAKE.hset(K.trip(T), "kind", "race"))
    run(race.on_route_change(T, None))
    assert run(FAKE.hmget(K.trip(T), "kind", "race")) == ["race", None]


def test_名字留空_競速和一般行程用不同的預設名稱(line):
    run(FAKE.hset(K.user("1"), mapping={"username": "u1", "nickname": "騎士1", "color": "#0a84ff"}))
    race_name, trip = new_trip(line, name=" ", kind="race").json()["name"], new_trip(line, name="").json()
    assert race_name.endswith("）競速") and trip["name"].endswith("）臨時開團")
    assert "kind" not in trip
    assert new_trip(line, name="x", kind="other").status_code == 422


def test_退出比賽_之後的點不再計時_完賽後不能退(line):
    async def go():
        await setup(riders=("1", "2"))
        await ride("1", [(-1, 0.99), (100, 3.0)])
        await ride("2", [(-1, 0.99), (100, 3.0), (200, 5.0)])
    run(go())
    assert line.post(f"/api/trips/{T}/race/quit", headers={"x-uid": "1"}).status_code == 200
    assert line.post(f"/api/trips/{T}/race/quit", headers={"x-uid": "2"}).status_code == 409
    run(ride("1", [(200, 5.0)]))
    x = rows(run(table()))
    assert x["1"]["state"] == "DNF" and x["1"]["total"] is None and x["2"]["pos"] == 1


def test_換路線_計時點貼到新路線上_太遠就回到預設(line, monkeypatch):
    put(line, marks=[{"km": 2}, {"name": "大彎", "km": 5}, {"km": 8}])

    async def longer(rid):   # 前面多 3 公里的同一條路
        return [[121.0, 23.97 + i * 0.01] for i in range(14)], [i * 1.0 for i in range(14)]
    monkeypatch.setattr(race, "load_route_line", longer)
    run(race.on_route_change(T, "r2"))
    cfg = run(race.load_cfg(T))
    assert cfg["rid"] == "r2" and [(m["name"], m["km"]) for m in cfg["marks"]] == [("起點線", 5.0), ("大彎", 8.0), ("終點線", 11.0)]

    async def away(rid):
        return [[120.0, 23.0 + i * 0.01] for i in range(11)], [i * 1.0 for i in range(11)]
    monkeypatch.setattr(race, "load_route_line", away)
    run(race.on_route_change(T, "r3"))
    assert [m["km"] for m in run(race.load_cfg(T))["marks"]] == [0.2, 9.8]
    run(race.on_route_change(T, None))
    assert run(race.load_cfg(T)) is None and run(FAKE.hget(K.trip(T), "race")) is None


# ---- 回放的排名塔 ----

async def replay_of(tracks):
    """tracks：{uid: 最後一個軌跡點離 GO 幾秒}"""
    evs = [event_from_stream(i, f) for i, f in await FAKE.xrange(K.events(T))]
    members = [{"uid": u, "track": [] if s is None else [[GO + s * 1000, 24, 121]]} for u, s in tracks.items()]
    return await replay.race_replay(T, members, evs)


def test_回放資料_越線紀錄_曲線_離開比賽的時間():
    async def go():
        await setup()
        await ride("1", [(-5, 0.99), (0, 0.99), (10, 1.09), (100, 2.9), (110, 3.1), (200, 4.95), (204, 5.05)])
        await ride("2", [(0, 1.0), (60, 2.0)])
        await ride("3", [(0, 1.0), (30, 1.5)])
        await FAKE.sadd(K.race_dnf(T), "3")
        await events.emit(T, "race_dnf", "3", "退出比賽", ts=GO + 40_000)
        await FAKE.hset(K.trip(T), "status", "ended")
        return await replay_of({"1": 300, "2": 90, "3": 500})
    d = run(go())
    assert (d["mode"], d["start"], [m["km"] for m in d["marks"]]) == ("race", GO, MARKS)
    a, b, c = d["riders"]
    assert [x["uid"] for x in d["riders"]] == ["1", "2", "3"]
    assert (a["t0"], a["total"], a["pen"], a["out"]) == (GO, 202_000, 0, None)
    assert a["cross"] == [[1, GO + 105_000, 105_000, False], [2, GO + 202_000, 97_000, False]]
    assert a["curve"] == [[GO + 1000, 1.0], [GO + 10_000, 1.09], [GO + 100_000, 2.9], [GO + 105_000, 3.0], [GO + 110_000, 3.1],
                          [GO + 200_000, 4.95], [GO + 202_000, 5.0]]   # 燈滅時在線後 10 m，1 秒後才過起點線
    assert (b["cross"], b["total"], b["out"]) == ([], None, GO + 90_000)     # 沒按退出：最後一個軌跡點
    assert c["out"] == GO + 40_000                                          # 按了退出：那個時間
    assert "state" not in a


def test_回放資料_重新比賽前的退出不算():
    async def go():
        await setup(riders=("1", "2"))
        await events.emit(T, "race_dnf", "1", "退出比賽", ts=GO - 60_000)
        await events.emit(T, "race_reset", "1", "重新比賽", ts=GO - 50_000)
        await ride("1", [(0, 1.0), (60, 2.0)])
        await FAKE.hset(K.trip(T), "status", "ended")
        return await replay_of({"1": 70, "2": None})
    a, b = run(go())["riders"]
    assert a["out"] == GO + 70_000
    assert (b["t0"], b["curve"], b["out"]) == (None, [], GO)                 # 從頭到尾沒有資料：一開始就是退賽


def test_回放資料_不是競速或還沒開始比就沒有():
    async def go():
        none = await replay_of({"1": 10})
        await setup("tt")
        waiting = await replay_of({"1": 10})
        await ride("1", [(0, 0.9), (10, 1.1), (60, 1.5), (120, 0.9)])       # 過線又騎回起點線後面：重新等待出發
        return none, waiting, await replay_of({"1": 10})
    assert run(go()) == (None, None, None)
