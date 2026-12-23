"""iPhone App 的通知收件匣：騎乘中 App 在背景跑，自己來拿通知、自己跳手機通知，不經過 Web Push。

為什麼用 Stream，不用 Pub/Sub：進隧道、山區沒訊號時連線會斷，Pub/Sub 斷線那段就漏掉了；
Stream 記得 App 上次讀到哪一則（ID），恢復連線後從那裡接著讀，SOS 不會不見。
XREAD BLOCK 讓連線停在伺服器等，有新通知立刻回，不用每秒來問。

Redis：
- user:{uid}:inbox   Stream（MAXLEN 50、一天過期）：要在手機上跳的通知
- user:{uid}:app     String：App 最後一次來拿的時間（一天過期）。沒有這個 key＝沒在用 App，就不寫收件匣
"""
import json
import time

from .db import r

KEEP = 50
DAY_S = 86400
BLOCK_MS = 3_000          # XREAD 一次最多停這麼久。redis-py 5 秒沒回應就當逾時，要等更久就分幾次等
ONLINE_MS = 90_000       # 這段時間內來拿過才算「有送到」
TTL_S = {True: 3600, False: 600}   # 和 Web Push 一樣：緊急的留一小時，其他過十分鐘就不用再跳了


def inbox_key(uid: str) -> str:
    return f"user:{uid}:inbox"


def app_key(uid: str) -> str:
    return f"user:{uid}:app"


async def put(uid: str, payload: dict) -> tuple[int, int]:
    """放一則進收件匣。回傳（App 正在線上幾台，有在用 App 的幾台），跟 Web Push 的「送達 1／2 台」同一種算法。"""
    seen = await r.get(app_key(uid))
    if not seen:
        return 0, 0
    async with r.pipeline(transaction=False) as p:
        p.xadd(inbox_key(uid), {"d": json.dumps(payload, ensure_ascii=False)}, maxlen=KEEP, approximate=False)
        p.expire(inbox_key(uid), DAY_S)
        await p.execute()
    return int(time.time() * 1000 - int(seen) < ONLINE_MS), 1


async def take(uid: str, after: str | None, wait_ms: int = 0) -> tuple[str, list[dict]]:
    """拿 after 之後的通知；沒有新的就最多等 wait_ms。after 是空的＝剛開始回報，只給目前位置，不補以前的。"""
    now = int(time.time() * 1000)
    await r.set(app_key(uid), now, ex=DAY_S)
    if not after:
        newest = await r.xrevrange(inbox_key(uid), count=1)
        return (newest[0][0] if newest else "0-0"), []
    end = time.monotonic() + wait_ms / 1000
    while True:
        left = int((end - time.monotonic()) * 1000)
        got = await r.xread({inbox_key(uid): after}, count=KEEP, block=min(left, BLOCK_MS) if left > 0 else None)
        rows = got[0][1] if got else []
        if rows or left <= 0:
            break
    now = int(time.time() * 1000)
    out = []
    for i, f in rows:
        d = json.loads(f["d"])
        ts = int(i.split("-")[0])
        if now - ts <= TTL_S[bool(d.get("urgent"))] * 1000:
            out.append({"id": i, "ts": ts, **d})
    return (rows[-1][0] if rows else after), out
