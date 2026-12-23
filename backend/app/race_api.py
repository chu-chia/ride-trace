"""競速模式的 API：設定比賽、起跑、重新比賽、退出。計算都在 race.py。"""
import random

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import events, race
from .auth import current_uid
from .db import K, r
from .trips import reader, require_member, trip_or_404

router = APIRouter(prefix="/api/trips")
LEAD_MS = 4000          # 按下起跑到第一顆燈亮：留給手機收到訊息
LIGHT_MS = 1000         # 每秒亮一顆，共五顆
HOLD_MS = (800, 2800)   # 五顆全亮後多久熄滅（隨機，跟 F1 一樣沒辦法預測）
MODE_NAME = {"race": "同時出發", "tt": "計時賽"}


class MarkIn(BaseModel):
    name: str = Field("", max_length=12)
    km: float = Field(ge=0, le=2000)


class RaceIn(BaseModel):
    mode: str = Field("race", pattern="^(race|tt)$")
    penalty_s: int = Field(10, ge=0, le=60)
    marks: list[MarkIn] | None = None     # 沒給＝用預設的頭尾兩條線


async def owned(tid: str, uid: str) -> dict:
    t = await trip_or_404(tid)
    if t.get("owner") != uid:
        raise HTTPException(403, "只有建立者可以設定比賽")
    return t


async def view(tid: str) -> dict:
    cfg = await race.load_cfg(tid)
    if not cfg:
        return {"race": None, "now": race.now_ms()}
    st = await race.standings(tid, cfg)
    st.pop("passed")
    return {"race": {**cfg, "started": await race.started(tid)}, **st}


@router.get("/{tid}/race")
async def get_race(tid: str, uid: str = Depends(reader)):  # 成員或觀看連結
    return await view(tid)


@router.put("/{tid}/race")
async def set_race(tid: str, body: RaceIn, uid: str = Depends(current_uid)):
    t = await owned(tid, uid)
    if t.get("status") == "ended":
        raise HTTPException(409, "行程已經結束")
    if await race.started(tid):
        raise HTTPException(409, "比賽已經開始，要先按「重新比賽」才能改設定")
    line = await race.load_route_line(t["route"]) if t.get("route") else None
    if not line:
        raise HTTPException(409, "要先規劃路線，才能設定起點線和終點線")
    coords, cum = line
    items = [(m.name, m.km) for m in body.marks] if body.marks else race.default_marks(cum[-1])
    new = not t.get("race")
    try:
        marks = race.build_marks(coords, cum, items)
    except race.BadMarks as e:
        raise HTTPException(400, str(e)) from None
    await race.save_cfg(tid, {"mode": body.mode, "penalty_s": body.penalty_s, "rid": t["route"], "marks": marks})
    if new:
        await events.emit(tid, "race_set", uid, f"這趟改成競速（{MODE_NAME[body.mode]}）")
    out = await view(tid)
    await events.publish(tid, {"kind": "race_cfg", "race": out["race"]})
    return out


@router.delete("/{tid}/race")
async def unset_race(tid: str, uid: str = Depends(current_uid)):
    await owned(tid, uid)
    if await race.started(tid):
        raise HTTPException(409, "比賽已經開始，要先按「重新比賽」才能取消")
    await race.drop(tid)
    await r.hdel(K.trip(tid), "kind")   # 使用者決定不比了：變回一般行程（清路線造成的 drop 不動 kind）
    return {"race": None}


@router.post("/{tid}/race/go")
async def go(tid: str, uid: str = Depends(current_uid)):
    """起跑：決定燈滅的時間（伺服器時間）推給所有人，各自倒數到同一刻。SET NX：連按兩次只算第一次。"""
    t = await owned(tid, uid)
    cfg = await race.load_cfg(tid)
    if not cfg or cfg["mode"] != "race":
        raise HTTPException(409, "只有「同時出發」要按起跑；計時賽通過起點線就開始計時")
    if t.get("status") != "live":
        raise HTTPException(409, "行程要先開始，才收得到大家的位置")
    lights = race.now_ms() + LEAD_MS   # 第一顆燈亮的時間，之後每秒一顆
    at = lights + 5 * LIGHT_MS + random.randint(*HOLD_MS)
    if not await r.set(K.race_go(tid), at, nx=True):
        raise HTTPException(409, "已經起跑了")
    await r.hset(K.race(tid), "lights", lights)
    await events.emit(tid, "race_go", uid, "起跑燈開始倒數")
    await race.publish(tid)
    return {"go": at, "now": race.now_ms()}


@router.post("/{tid}/race/reset")
async def reset(tid: str, uid: str = Depends(current_uid)):
    """重新比賽：清掉成績，設定（計時點、賽制）留著。行程的軌跡、足跡不受影響。"""
    await owned(tid, uid)
    if not await race.load_cfg(tid):
        raise HTTPException(409, "這趟不是競速")
    await race.clear_results(tid)
    await r.hdel(K.race(tid), "done", "lights")
    race.CFG.pop(tid, None)
    await events.emit(tid, "race_reset", uid, "重新比賽，成績已清除")
    await race.publish(tid)
    return await view(tid)


@router.post("/{tid}/race/quit")
async def quit_race(tid: str, uid: str = Depends(current_uid)):
    """退出比賽（DNF）：只停計時，位置照樣回報"""
    await trip_or_404(tid)
    await require_member(tid, uid)
    if not await race.load_cfg(tid) or uid not in await race.roster(tid):
        raise HTTPException(409, "你沒有參加比賽")
    if await r.zscore(K.race_finish(tid), uid) is not None:
        raise HTTPException(409, "你已經完賽了")
    if await r.sadd(K.race_dnf(tid), uid):
        await events.emit(tid, "race_dnf", uid, "退出比賽")
        await race.tick(tid, force=True)
    return {"ok": True}
