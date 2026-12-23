"""iPhone App 在背景時和伺服器同步的唯一入口：拿通知、問行程還在不在、比賽要不要加快定位。

App 切到背景後，裡面的網頁會被 iOS 暫停，平常由網頁決定的事（行程結束要停、比賽要 1 秒一點）只能問伺服器。
"""
import re

from fastapi import APIRouter, Depends, HTTPException

from . import inbox, race
from .auth import current_uid
from .db import K, r

router = APIRouter(prefix="/api/app")
MAX_WAIT_S = 25          # 比反向代理、手機的逾時短
RACE_WAIT_S = 3          # 比賽中要很快知道燈亮了沒，等待縮短


async def trip_state(tid: str, uid: str) -> str:
    """對這個人來說：planned＝還沒開始、live＝記錄中、done＝結束了（整趟結束、自己結束、被移出、改成只看、行程刪掉）"""
    async with r.pipeline(transaction=False) as p:
        p.hget(K.trip(tid), "status")
        p.sismember(K.members(tid), uid)
        p.sismember(K.active(tid), uid)
        p.hget(K.role(tid), uid)
        status, member, active, role = await p.execute()
    if not member or role == "viewer":
        return "done"
    if status == "planned":
        return "planned"
    return "live" if status == "live" and active else "done"


@router.get("/sync")
async def sync(trip: str | None = None, after: str | None = None, wait: int = 0, uid: str = Depends(current_uid)):
    if after and not re.fullmatch(r"\d{1,16}-\d{1,16}", after):
        raise HTTPException(400, "after 格式不對")
    state = await trip_state(trip, uid) if trip else None
    racing = state == "live" and await race.unfinished(trip, uid)
    wait_s = max(0, min(wait, RACE_WAIT_S if racing else MAX_WAIT_S))
    if state == "done":
        wait_s = 0       # 已經結束：馬上告訴 App，讓它停掉定位
    last, items = await inbox.take(uid, after, wait_s * 1000)
    if wait_s:           # 等的這段時間行程可能結束了、燈可能亮了，重新看一次
        state = await trip_state(trip, uid) if trip else None
    fast = state == "live" and racing and await race.wants_fast(trip, uid)
    return {"last": last, "items": items, "trip": state, "fast": fast}
