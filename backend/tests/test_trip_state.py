"""行程狀態機：隨機打開團、加入、開始、結束、改身分、踢人的 API，每一步後檢查各 key 互相一致。
hypothesis 的 RuleBasedStateMachine 會自己縮小出最短的反例操作序列。"""
import asyncio

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from app import trips
from app.auth import current_uid
from app.db import K
from tests.conftest import FAKE, reset

USERS = ["1", "2", "3"]
ORDER = {"planned": 0, "live": 1, "ended": 2}


def make_client():
    app = FastAPI()
    app.include_router(trips.router)

    async def as_header(request: Request) -> str:
        return request.headers["x-uid"]

    app.dependency_overrides[current_uid] = as_header
    return TestClient(app, raise_server_exceptions=True)


def run(coro):
    return asyncio.run(coro)


users = st.sampled_from(USERS)
roles = st.sampled_from(["rider", "viewer", "car"])


class TripMachine(RuleBasedStateMachine):
    @initialize()
    def setup(self):
        reset()
        for u in USERS:
            run(FAKE.hset(K.user(u), mapping={"username": f"u{u}", "nickname": f"騎士{u}"}))
        self.c = make_client()
        self.trips: list[str] = []
        self.seen_status: dict[str, str] = {}

    def post(self, uid, path, body=None):
        return self.c.post(f"/api/trips{path}", json=body or {}, headers={"x-uid": uid})

    def code_of(self, tid):
        return run(FAKE.hget(K.trip(tid), "invite"))

    tids = st.integers(0, 2)

    def pick(self, i):
        return self.trips[i % len(self.trips)] if self.trips else None

    @rule(u=users)
    def create(self, u):
        if len(self.trips) < 3:
            res = self.post(u, "", {"name": "測試"})
            assert res.status_code == 200, res.text
            self.trips.append(res.json()["id"])

    @rule(u=users, i=tids, role=roles)
    def join(self, u, i, role):
        if (t := self.pick(i)):
            res = self.post(u, "/join", {"code": self.code_of(t), "role": role})
            assert res.status_code in (200, 409), res.text

    def owner(self, t):
        return run(FAKE.hget(K.trip(t), "owner"))

    # 開始、結束整趟、踢人只有建立者能做：多數時候用建立者打，才走得到成功的路徑（隨機的人幾乎都是 403）
    @rule(i=tids)
    def start(self, i):
        if (t := self.pick(i)):
            assert self.post(self.owner(t), f"/{t}/start").status_code in (200, 409)

    @rule(u=users, i=tids)
    def end_mine(self, u, i):
        if (t := self.pick(i)):
            assert self.post(u, f"/{t}/end").status_code in (200, 403)

    @rule(i=tids)
    def finish(self, i):
        if (t := self.pick(i)):
            assert self.post(self.owner(t), f"/{t}/finish").status_code in (200, 409)

    @rule(u=users, i=tids, role=roles)
    def set_role(self, u, i, role):
        if (t := self.pick(i)):
            assert self.post(u, f"/{t}/role", {"role": role}).status_code in (200, 403, 409)

    @rule(v=users, i=tids)
    def kick(self, v, i):
        if (t := self.pick(i)):
            assert self.post(self.owner(t), f"/{t}/kick", {"uid": v}).status_code in (200, 400)

    @rule(u=users, i=tids)
    def not_owner_cannot_manage(self, u, i):
        if (t := self.pick(i)) and u != self.owner(t):
            for path, body in (("start", None), ("finish", None), ("kick", {"uid": u})):
                assert self.post(u, f"/{t}/{path}", body).status_code == 403

    # ---- 不變量 ----

    @invariant()
    def consistent(self):
        if not hasattr(self, "trips"):
            return
        for t in self.trips:
            status = run(FAKE.hget(K.trip(t), "status"))
            old = self.seen_status.get(t, "planned")
            assert ORDER[status] >= ORDER[old], f"行程 {t} 狀態倒退：{old} → {status}"
            self.seen_status[t] = status
            active = run(FAKE.smembers(K.active(t)))
            members = run(FAKE.smembers(K.members(t)))
            roles_ = run(FAKE.hgetall(K.role(t)))
            if status != "live":
                assert not active, f"行程 {t} 是 {status} 但 active 還有 {active}"
            else:
                riders = {m for m in active if roles_.get(m) != "viewer"}
                assert riders, f"行程 {t} 進行中但沒有人在回報（永遠不會自動結束）"
            for m in active:
                assert m in members, f"{m} 在行程 {t} 的 active 但不是成員"
                assert roles_.get(m) != "viewer", f"只看的 {m} 在行程 {t} 的 active 裡"
                assert run(FAKE.get(K.active_trip(m))) == t, f"{m} 在行程 {t} 的 active，但 active_trip 指向 {run(FAKE.get(K.active_trip(m)))}"
        for u in USERS:
            t = run(FAKE.get(K.active_trip(u)))
            if t:
                assert run(FAKE.sismember(K.active(t), u)), f"{u} 的 active_trip 指向 {t}，但不在它的 active 裡"

    def teardown(self):
        if hasattr(self, "c"):
            self.c.close()


TripMachine.TestCase.settings = settings(max_examples=200, stateful_step_count=30, deadline=None,
                                         suppress_health_check=[HealthCheck.too_slow])
test_行程狀態機 = TripMachine.TestCase


def test_建立者結束自己的紀錄後踢掉最後一位騎士_行程自動結束():
    """反例：團主先按「結束自己的紀錄」，再把唯一還在騎的人移出，行程停在 live、active 是空的，
    END_RECORD_LUA 的「最後一人離開就結束」永遠不會觸發，首頁一直顯示進行中。"""
    m = TripMachine()
    m.setup()
    m.create(u="1")
    m.join(u="2", i=0, role="rider")
    m.start(i=0)
    m.end_mine(u="1", i=0)
    m.kick(v="2", i=0)
    assert run(FAKE.hget(K.trip("1"), "status")) == "ended"
    assert run(FAKE.hget(K.trip("1"), "ended_reason")) == "最後一位騎士被移出，行程自動結束"
    m.consistent()
    m.teardown()


def test_踢掉一位但還有人在騎_行程照常進行():
    m = TripMachine()
    m.setup()
    m.create(u="1")
    m.join(u="2", i=0, role="rider")
    m.join(u="3", i=0, role="car")
    m.start(i=0)
    m.end_mine(u="1", i=0)
    m.kick(v="2", i=0)
    assert run(FAKE.hget(K.trip("1"), "status")) == "live"
    assert run(FAKE.smembers(K.active("1"))) == {"3"}   # 後援車也算在回報
    m.consistent()
    m.teardown()
