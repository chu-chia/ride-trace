"""db.py 的 Lua：落隊（LAG）、全員到齊（ARRIVE）、結束紀錄（END_RECORD）、警示時間游標（ADVANCE）。
這些腳本的重點是「多個 worker 同時跑也只通知一次」，所以用隨機順序反覆呼叫檢查。"""
import asyncio
import statistics

from hypothesis import given, settings
from hypothesis import strategies as st

from app import db
from app.db import K
from tests.conftest import FAKE, reset

TID = "t1"


def run(coro):
    return asyncio.run(coro)


# ---- 落隊 ----

async def lag_round(uids, kms, speeds, thr_m):
    for u in uids:
        await FAKE.hset(K.state(TID, u), mapping={"status": "ok", "speed": speeds[u]})
        await FAKE.hset(K.progress(TID), u, kms[u])
        await FAKE.geoadd(K.geo(TID), [121.5, 25.0, u])
    keys = [K.geo(TID), K.lagflag(TID), K.progress(TID)]
    for u in uids:
        keys += [K.state(TID, u), K.stats(TID, u)]
    res = await db.check_lag(keys=keys, args=[thr_m, 1, *uids])
    return {res[i]: (int(res[i + 1]), int(res[i + 2])) for i in range(0, len(res), 3)}


@settings(max_examples=60, deadline=None)
@given(n=st.integers(2, 6), thr_km=st.floats(0.5, 5),
       rounds=st.lists(st.tuples(st.lists(st.floats(0, 50), min_size=6, max_size=6),
                                 st.lists(st.sampled_from([0, 1, 3, 15]), min_size=6, max_size=6)),
                       min_size=1, max_size=8))
def test_落隊_門檻內不會進警示_遲滯75趴內才解除_沒人在動不發新警示(n, thr_km, rounds):
    reset()
    uids = [str(i + 1) for i in range(n)]
    thr = int(thr_km * 1000)
    for km_list, sp_list in rounds:
        kms = {u: km_list[i] for i, u in enumerate(uids)}
        speeds = {u: sp_list[i] for i, u in enumerate(uids)}
        before = run(FAKE.hgetall(K.lagflag(TID)))
        res = run(lag_round(uids, kms, speeds, thr))
        after = run(FAKE.hgetall(K.lagflag(TID)))
        moving = any(s >= 2 for s in speeds.values())
        vals = sorted(kms.values())
        center = statistics.median(vals) if n > 2 else max(vals)
        for u in uids:
            signed, tr = res[u]
            dist = abs(kms[u] - center) * 1000
            assert abs(abs(signed) - dist) <= 1                  # 回傳的距離就是離中心多遠
            if u in before:
                assert (u in after) is (dist >= thr * 0.75)
                assert tr == (0 if u in after else 3)
            else:
                assert (u in after) is (moving and dist > thr)
                if u in after:
                    assert after[u] == ("ahead" if kms[u] > center else "behind")
                    assert tr == (2 if after[u] == "ahead" else 1)
                else:
                    assert tr == 0


def test_落隊_兩個人時以前面那位為中心():
    reset()
    res = run(lag_round(["1", "2"], {"1": 10.0, "2": 6.5}, {"1": 10, "2": 10}, 2000))
    assert res == {"1": (0, 0), "2": (-3500, 1)}


# ---- 全員到齊 ----

@settings(max_examples=80, deadline=None)
@given(st.lists(st.sampled_from(["rider", "car"]), min_size=1, max_size=6), st.data())
def test_全員到齊只通知一次_後援車不用等(roles, data):
    reset()
    uids = [str(i) for i in range(len(roles))]
    keys = [K.arrived(TID, "w"), K.active(TID), K.allin(TID, "w"), K.role(TID)]
    run(FAKE.sadd(K.active(TID), *uids))
    for u, role in zip(uids, roles):
        if role == "car":
            run(FAKE.hset(K.role(TID), u, "car"))
    order = data.draw(st.lists(st.sampled_from(uids), min_size=1, max_size=15))   # 可能重複抵達（多個 worker、重送）
    seen, alls = set(), []
    for u in order:
        new, all_ = run(db.arrive(keys=keys, args=[u]))
        assert new == (0 if u in seen else 1)
        seen.add(u)
        alls.append(all_)
    riders = {u for u, r_ in zip(uids, roles) if r_ == "rider"}
    expect_all = riders <= seen
    assert sum(alls) == (1 if expect_all else 0)
    if expect_all:
        first_done = next(i for i in range(len(order)) if riders <= set(order[: i + 1]))
        assert alls[first_done] == 1


# ---- 結束紀錄 ----

@settings(max_examples=60, deadline=None)
@given(st.integers(1, 6), st.data())
def test_最後一個人結束紀錄時行程才結束_而且只結束一次(n, data):
    reset()
    uids = [str(i) for i in range(n)]
    run(FAKE.sadd(K.active(TID), *uids))
    run(FAKE.hset(K.trip(TID), "status", "live"))
    order = data.draw(st.lists(st.sampled_from(uids), min_size=1, max_size=12))
    ended, gone = 0, set()
    for i, u in enumerate(order):
        run(FAKE.set(K.active_trip(u), TID))
        removed, left, end = run(db.end_record(keys=[K.active(TID), K.trip(TID), K.hb(TID, u), K.active_trip(u)],
                                               args=[u, TID, 1000 + i]))
        assert removed == (0 if u in gone else 1)
        gone.add(u)
        assert left == n - len(gone)
        ended += end
        assert run(FAKE.get(K.active_trip(u))) is None
    assert ended == (1 if gone == set(uids) else 0)
    assert run(FAKE.hget(K.trip(TID), "status")) == ("ended" if gone == set(uids) else "live")


def test_結束紀錄_不會刪掉已經換到別的行程的active_trip():
    reset()
    run(FAKE.sadd(K.active(TID), "1"))
    run(FAKE.set(K.active_trip("1"), "t2"))
    run(db.end_record(keys=[K.active(TID), K.trip(TID), K.hb(TID, "1"), K.active_trip("1")], args=["1", TID, 1]))
    assert run(FAKE.get(K.active_trip("1"))) == "t2"


# ---- 警示時間游標 ----

@given(st.lists(st.integers(1, 10_000), max_size=40))
def test_警示游標只被更新的點推進(tss):
    """327b858：舊點晚到不改寫沿路線里程與久停狀態。"""
    reset()
    hi = 0
    for ts in tss:
        ok = run(db.advance_alert_ts(keys=[K.state(TID, "1")], args=[ts]))
        assert ok == (1 if ts > hi else 0)
        hi = max(hi, ts)
    assert int(run(FAKE.hget(K.state(TID, "1"), "ats")) or 0) == hi
