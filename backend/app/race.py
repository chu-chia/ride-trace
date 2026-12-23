"""競速模式：設定（賽制、起點線、計時點、終點線）、起跑燈、越線計時、排名與差距。

API 在 race_api.py。越線與分段在 db.RACE_STEP_LUA（原子、依時間去重），這裡負責設定、把結果變成事件、算名次。
名次每秒算一次（SET NX PX 當鎖），算完寫進 race:{tid}:rank（ZSET），讀的人 ZREVRANGE 就是排名塔。

- 同時出發（race）：建立者按起跑 → 所有人同步倒數五顆燈 → 燈滅開始計時；依沿路線里程排，差距＝晚幾秒騎到同一個地方
- 計時賽（tt）：各自通過起點線那一刻開始計時；跟同一個人的時間曲線比，誰的用時短誰在前面
"""
import asyncio
import json
import time

from . import events
from .db import K, r, race_step
from .geo import MAX_SPEED_KMH, bearing_deg, project_on_route

EDGE_KM = 0.03          # 起點線要離路線頭 30 m 以上（才有「還沒過線」的地方）、終點線離路線尾 30 m 以上（不用騎過頭才算到）
MARK_GAP_KM = 0.05      # 兩條線至少隔 50 m
MARKS_MIN, MARKS_MAX = 2, 7   # 起點＋終點＋最多 5 個計時點
JUMP_TOL_KM = 0.015     # 燈滅時超過起點線 15 m 以內當成 GPS 誤差，不算偷跑
JUMP_FAR_KM = 0.3       # 超過 300 m 代表人不在起點，不是偷跑：要回來重新通過起點線
START_MS = 1.5          # 計時賽：線附近慢於 1.5 m/s（約 5 km/h）算還在等，不開始計時
TICK_MS = 900           # 名次多久算一次
SAME_KM = 0.008         # 名次有 8 m 的遲滯，GPS 抖動不會一直超來超去
STALE_MS = 6000         # 對齊時間時，超過 6 秒沒有新點的人不拖累別人
QUIET_MS = 15_000       # 燈滅後 15 秒內大家還擠在一起，不報超車


def now_ms() -> int:
    return int(time.time() * 1000)


def clock(ms: int) -> str:
    """1:23.4；一小時以上 1:02:03.4。先四捨五入到 0.1 秒再拆，不會出現 0:60.0"""
    n = (ms + 50) // 100   # 剛好一半時進位，跟前端 fmtClock 一致（round() 會取偶數）
    m, s = divmod(n, 600)
    h, m = divmod(m, 60)
    return (f"{h}:{m:02d}" if h else f"{m}") + f":{s // 10:02d}.{s % 10}"


# ---------- 設定 ----------

async def load_route_line(rid: str) -> tuple[list, list] | None:
    res = await r.json().get(K.route(rid), "$.coords", "$.cum_km")
    return (res["$.coords"][0], res["$.cum_km"][0]) if res and res["$.coords"] else None


def point_at(coords: list, cum: list, km: float) -> dict:
    """路線上第 km 公里的座標與行進方向（畫垂直的起終點線用）"""
    i = next((j for j in range(1, len(cum)) if cum[j] >= km), len(cum) - 1)
    a, b, span = coords[i - 1], coords[i], (cum[i] - cum[i - 1]) or 1
    f = max(0.0, min(1.0, (km - cum[i - 1]) / span))
    return {"lon": round(a[0] + (b[0] - a[0]) * f, 6), "lat": round(a[1] + (b[1] - a[1]) * f, 6),
            "hd": round(bearing_deg(a[1], a[0], b[1], b[0]))}


class BadMarks(ValueError):
    """計時點不合規則（訊息直接給使用者看）"""


def build_marks(coords: list, cum: list, items: list[tuple[str, float]]) -> list[dict]:
    """檢查並補上座標，不合規則丟 BadMarks。items：(名字, 里程)。里程要遞增、間隔夠；頭尾太貼近路線端點就往內移。"""
    total = cum[-1]
    if not MARKS_MIN <= len(items) <= MARKS_MAX:
        raise BadMarks("要有起點線和終點線，計時點最多 5 個")
    kms = [min(max(float(k), EDGE_KM), total - EDGE_KM) for _, k in items]
    if any(b - a < MARK_GAP_KM for a, b in zip(kms, kms[1:])):
        raise BadMarks("計時點要依路線順序排，而且至少隔 50 公尺")
    out = []
    for i, ((name, _), km) in enumerate(zip(items, kms)):
        fixed = "起點線" if i == 0 else "終點線" if i == len(items) - 1 else (name or "").strip()[:12] or f"S{i}"
        out.append({"name": fixed, "km": round(km, 3), **point_at(coords, cum, km)})
    return out


def default_marks(total: float) -> list[tuple[str, float]]:
    edge = min(0.2, total * 0.1)
    return [("", edge), ("", total - edge)]


async def load_cfg(tid: str) -> dict | None:
    h = await r.hgetall(K.race(tid))
    if not h:
        return None
    return {"mode": h["mode"], "penalty_s": int(h["penalty_s"]), "rid": h["rid"], "marks": json.loads(h["marks"])}


async def save_cfg(tid: str, cfg: dict):
    async with r.pipeline(transaction=True) as p:
        p.hset(K.race(tid), mapping={**cfg, "marks": json.dumps(cfg["marks"], ensure_ascii=False)})
        p.hset(K.trip(tid), "race", cfg["mode"])
        await p.execute()
    CFG.pop(tid, None)


async def started(tid: str) -> bool:
    """比賽開始了沒：按過起跑，或計時賽已經有人過線。開始後設定和路線都不能改"""
    return bool(await r.exists(K.race_go(tid), K.race_splits(tid)))


async def on_route_change(tid: str, rid: str | None):
    """行程換了路線（routes.py 呼叫）：計時點依原本的座標貼到新路線上；貼不上就回到預設的頭尾兩條線。"""
    cfg = await load_cfg(tid)
    if not cfg:
        return
    line = await load_route_line(rid) if rid else None
    if not line:
        await drop(tid)
        return
    coords, cum = line
    items = []
    for m in cfg["marks"]:
        km, off, _ = project_on_route(coords, cum, m["lat"], m["lon"])
        if off > 100:
            items = []
            break
        items.append((m["name"], km))
    try:
        marks = build_marks(coords, cum, items)
    except BadMarks:
        marks = build_marks(coords, cum, default_marks(cum[-1]))
    await save_cfg(tid, {**cfg, "rid": rid, "marks": marks})
    await publish(tid)


async def clear_results(tid: str):
    keys = [K.race_splits(tid), K.race_best(tid), K.race_finish(tid), K.race_rank(tid), K.race_go(tid), K.race_dnf(tid), K.race_tick(tid)]
    for u in await r.smembers(K.members(tid)):
        keys += [K.race_rider(tid, u), K.race_pass(tid, u)]
    await r.delete(*keys)


async def drop(tid: str):
    await clear_results(tid)
    async with r.pipeline(transaction=True) as p:
        p.delete(K.race(tid))
        p.hdel(K.trip(tid), "race")
        await p.execute()
    CFG.pop(tid, None)
    await events.publish(tid, {"kind": "race_cfg", "race": None})


# ---------- 越線（worker 呼叫） ----------
CFG: dict[str, tuple] = {}  # tid → (讀取時間, 設定, 參賽的人)；每個點都要用，2 秒內不重讀
CFG_S = 2


async def roster(tid: str) -> list[str]:
    """參賽的人：騎士（只看的人、後援車不算），依加入順序"""
    roles = await r.hgetall(K.role(tid))
    return sorted((m for m in await r.smembers(K.members(tid)) if m not in roles), key=int)


async def cached_cfg(tid: str) -> tuple[dict | None, list[str]]:
    c = CFG.get(tid)
    if not c or time.monotonic() - c[0] > CFG_S:
        cfg = await load_cfg(tid)
        c = CFG[tid] = (time.monotonic(), cfg, await roster(tid) if cfg else [])
    return c[1], c[2]


async def unfinished(tid: str, uid: str) -> bool:
    """這趟有比賽，而且這個人是還沒完賽、沒放棄的選手"""
    cfg, riders = await cached_cfg(tid)
    if not cfg or uid not in riders:
        return False
    async with r.pipeline(transaction=False) as p:
        p.sismember(K.race_dnf(tid), uid)
        p.hexists(K.race_rider(tid, uid), "total")
        return not any(await p.execute())


async def wants_fast(tid: str, uid: str) -> bool:
    """比賽中定位要 1 秒一點。規則和 race-core.js 的 wantsFastGps 一樣，改其中一邊要改另一邊：
    網頁在畫面上時由網頁決定；iPhone App 在背景時網頁被暫停，改由 appsync.py 問這裡。"""
    if not await unfinished(tid, uid):
        return False
    cfg, _ = await cached_cfg(tid)
    async with r.pipeline(transaction=False) as p:
        p.hmget(K.race_rider(tid, uid), "t0", "km")
        p.exists(K.race_go(tid))
        (t0, km), go = await p.execute()
    if t0:
        return True
    if cfg["mode"] == "race":
        return bool(go)
    return abs(cfg["marks"][0]["km"] - float(km or 0)) < 0.3


async def on_point(tid: str, uid: str, km: float, on_route: bool, ts: int, speed: float | None = None) -> bool:
    """一個新的 GPS 點（已換算成沿路線里程）。回傳有沒有越線。"""
    cfg, riders = await cached_cfg(tid)
    if not cfg or uid not in riders or await r.sismember(K.race_dnf(tid), uid):
        return False
    res = await race_step(
        keys=[K.race_rider(tid, uid), K.race_pass(tid, uid), K.race_splits(tid), K.race_best(tid), K.race_finish(tid), K.race_go(tid)],
        args=[uid, ts, round(km, 5), int(on_route), cfg["mode"], cfg["penalty_s"] * 1000, JUMP_TOL_KM, JUMP_FAR_KM, MAX_SPEED_KMH,
              START_MS, -1 if speed is None else speed,
              *(m["km"] for m in cfg["marks"])])
    for i in range(0, len(res), 7):
        mark, tc, split, top, cut, total, place = (int(x) for x in res[i:i + 7])
        await announce(tid, uid, cfg, mark, tc, split, bool(top), bool(cut), total, place)
    return bool(res)


async def announce(tid, uid, cfg, mark, tc, split, top, cut, total, place):
    if mark == 0:
        pen = cfg["penalty_s"]
        await events.emit(tid, "race_jump", uid, f"偷跑，成績加 {pen} 秒" if pen else "偷跑（不罰秒）", ts=tc)
        return
    if mark == 1:
        if cfg["mode"] == "tt":
            await events.emit(tid, "race_start", uid, "通過起點線，開始計時", ts=tc)
        return
    name = cfg["marks"][mark - 1]["name"]
    if cut:
        await events.emit(tid, "race_cut", uid, f"沒有沿路線通過「{name}」，回到路線時補記", ts=tc)
    elif top:
        await events.emit(tid, "race_best", uid, f"第 {mark - 1} 段全場最快 {clock(split)}", ts=tc)
    if total >= 0:
        await events.emit(tid, "race_finish", uid, f"完賽 {clock(total)}，暫列第 {place}", ts=tc)


# ---------- 名次與差距 ----------

def km_at(rider: dict, t: int) -> float:
    """這個人在時間 t 的里程（最近幾點內插）。大家的手機不是同一刻回報，要對齊到同一個時間才能比誰在前面"""
    pts = rider["recent"]
    if not pts or t >= pts[-1][0]:
        return rider["km"]
    for (t1, k1), (t2, k2) in zip(reversed(pts[:-1]), reversed(pts[1:])):
        if t1 <= t:
            return k1 + (k2 - k1) * (t - t1) / max(1, t2 - t1)
    return pts[0][1]


def order_running(running: dict[str, dict], prev: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """騎乘中的人依里程排。從上次的名次開始，超過前一個人 8 m 以上才換位。回傳（新順序, [(超車的人, 被超的人)]）"""
    if not running:
        return [], []
    newest = max(x["ts"] for x in running.values())
    t = min(x["ts"] for x in running.values() if x["ts"] >= newest - STALE_MS)
    at = {u: km_at(x, t) for u, x in running.items()}
    order = [u for u in prev if u in running]
    order += sorted((u for u in running if u not in order), key=lambda u: -at[u])
    passed = []
    moved = True
    while moved:
        moved = False
        for i in range(1, len(order)):
            a, b = order[i - 1], order[i]
            if at[b] > at[a] + SAME_KM:
                order[i - 1], order[i] = b, a
                passed.append((b, a))
                moved = True
    return order, passed


async def times_at(tid: str, asks: list[tuple[str, float]]) -> list[float | None]:
    """每個 (誰, 里程) → 他騎到那裡的時間。ZSET 用里程找前後兩點再內插；還沒騎到就是 None。"""
    if not asks:
        return []
    async with r.pipeline(transaction=False) as p:
        for u, km in asks:
            p.zrevrangebyscore(K.race_pass(tid, u), km, "-inf", start=0, num=1, withscores=True)
            p.zrangebyscore(K.race_pass(tid, u), f"({km}", "+inf", start=0, num=1, withscores=True)
        res = await p.execute()
    out = []
    for (_, km), lo, hi in zip(asks, res[::2], res[1::2]):
        if lo and hi:
            (t1, k1), (t2, k2) = lo[0], hi[0]
            out.append(int(t1) + (int(t2) - int(t1)) * (km - k1) / (k2 - k1))
        elif lo and lo[0][1] >= km - 1e-6:
            out.append(int(lo[0][0]))
        else:
            out.append(int(hi[0][0]) if hi else None)
    return out


async def standings(tid: str, cfg: dict) -> dict:
    """排名塔的資料。只讀不寫（GET 和 worker 共用）；超車清單放在 passed，由 worker 決定要不要發事件。"""
    riders = await roster(tid)
    n = len(cfg["marks"])
    async with r.pipeline(transaction=False) as p:
        p.hget(K.trip(tid), "status")
        p.get(K.race_go(tid))
        p.hget(K.race(tid), "lights")
        p.smembers(K.race_dnf(tid))
        p.smembers(K.active(tid))
        p.hgetall(K.race_best(tid))
        p.zrevrange(K.race_rank(tid), 0, -1)
        for u in riders:
            p.hgetall(K.race_rider(tid, u))
            p.zrevrange(K.race_pass(tid, u), 0, 7, withscores=True)
            p.hget(K.state(tid, u), "speed")
        status, go, lights, quit_, active, best, prev, *rest = await p.execute()
    go = int(go) if go else None
    now = now_ms()
    info: dict[str, dict] = {}
    for u, h, recent, spd in zip(riders, rest[::3], rest[1::3], rest[2::3]):
        total = int(h["total"]) if "total" in h else None
        out = u in quit_ or status == "ended" or (status == "live" and u not in active)
        state = "FIN" if total is not None else "DNF" if out else "RUN" if "t0" in h else "WAIT"
        info[u] = {"uid": u, "state": state, "km": float(h.get("km") or 0), "ts": int(h.get("ts") or 0),
                   "next": int(h.get("next") or 1), "t0": int(h["t0"]) if "t0" in h else None, "total": total,
                   "pen": int(h.get("pen") or 0) // 1000, "spd": round(float(spd or 0) * 3.6),
                   "splits": [int(h[f"s{i}"]) if f"s{i}" in h else None for i in range(1, n)],
                   "cut": [i for i in range(1, n) if h.get(f"c{i}")],
                   "recent": sorted((int(t), k) for t, k in recent)}
    by = lambda s: [u for u in info if info[u]["state"] == s]  # noqa: E731
    fin = sorted(by("FIN"), key=lambda u: info[u]["total"])
    tail = by("WAIT") + sorted(by("DNF"), key=lambda u: -info[u]["km"])
    gaps: dict[str, int] = {}
    passed: list = []
    if cfg["mode"] == "race":
        run, passed = order_running({u: info[u] for u in by("RUN")}, prev)
        front = fin + run
        if front:
            lead = front[0]
            asks = [(w, info[u]["km"]) for i, u in enumerate(front) if i and u in run for w in (front[i - 1], lead)]
            ts = iter(await times_at(tid, asks))
            for i, u in enumerate(front):
                x = info[u]
                if i == 0:
                    continue
                if x["state"] == "FIN":
                    x["int"], x["gap"] = x["total"] - info[front[i - 1]]["total"], x["total"] - info[lead]["total"]
                    continue
                ta, tl = next(ts), next(ts)
                # 並排時前車可能還沒到我這裡（名次有 8 m 遲滯）：差距就是 0，不是沒有資料
                x["int"] = max(0, round(x["ts"] - ta)) if ta is not None else 0
                x["gap"] = max(0, round(x["ts"] - tl)) if tl is not None else 0
                if info[front[i - 1]]["state"] == "RUN":
                    x["gap"] = max(x["gap"], info[front[i - 1]].get("gap") or 0)
    else:
        front = fin + by("RUN")
        if front:
            # 大家都跟同一個人的時間曲線比：有人完賽用最快完賽的人，還沒有就用騎最遠的人
            ref = fin[0] if fin else max(front, key=lambda u: info[u]["km"])
            others = [u for u in front if u != ref and info[u]["state"] == "RUN"]
            ref_t = dict(zip(others, await times_at(tid, [(ref, info[u]["km"]) for u in others])))
            for u in front:
                x = info[u]
                if x["state"] == "FIN" and fin:
                    gaps[u] = x["total"] - info[ref]["total"]
                elif u == ref or ref_t.get(u) is None:
                    gaps[u] = 0
                else:
                    gaps[u] = round((x["ts"] - x["t0"]) - (ref_t[u] - info[ref]["t0"]))
            front.sort(key=lambda u: gaps[u])
            for i, u in enumerate(front[1:], 1):
                info[u]["gap"], info[u]["int"] = gaps[u] - gaps[front[0]], gaps[u] - gaps[front[i - 1]]
    rows = []
    for i, u in enumerate(front + tail):
        x = {k: v for k, v in info[u].items() if k != "recent"}
        rows.append({**x, "pos": i + 1, "int": x.get("int"), "gap": x.get("gap")})
    over = bool(fin) and all(x["state"] in ("FIN", "DNF") for x in rows)
    phase = ("done" if status == "ended" or over else "set" if status != "live"
             else "run" if cfg["mode"] == "tt" else "grid" if not go else "lights" if now < go else "run")
    return {"phase": phase, "go": go, "lights": int(lights) if go and lights else None, "now": now, "rows": rows, "passed": passed,
            "best": {k: {"ms": int(v), "uid": best.get(f"u{k}")} for k, v in best.items() if k.isdigit()}}


async def replay_data(tid: str) -> dict | None:
    """回放排名塔的原始資料。任何時間點的名次由前端 race-replay.js 算（拖時間軸不用一直問伺服器），規則跟 standings 一樣。
    越線從 Stream race:{tid}:splits 讀，里程對時間的曲線從 ZSET race:{tid}:pass:{uid} 讀。還沒有人開始計時就是 None。

    cross：[第幾段, 過線時間, 這段用時, 是不是補記]；curve：[時間, 里程]，都依時間排好"""
    cfg = await load_cfg(tid)
    if not cfg or not await started(tid):
        return None
    st = await standings(tid, cfg)
    t0s = [x["t0"] for x in st["rows"] if x["t0"] is not None]
    if not t0s:
        return None
    riders = {x["uid"]: {**{k: x[k] for k in ("uid", "state", "t0", "total", "pen")}, "cross": []}
              for x in sorted(st["rows"], key=lambda x: int(x["uid"]))}   # 依加入順序，不是最後名次
    async with r.pipeline(transaction=False) as p:
        p.xrange(K.race_splits(tid))
        for u in riders:
            p.zrange(K.race_pass(tid, u), 0, -1, withscores=True)
        splits, *curves = await p.execute()
    for _, f in splits:
        if f["uid"] in riders and f["mark"] != "1":   # 第 1 條是起點線，時間就是 t0
            riders[f["uid"]]["cross"].append([int(f["mark"]) - 1, int(f["ts"]), int(f["split"]), f["cut"] == "1"])
    for x, curve in zip(riders.values(), curves):
        x["curve"] = sorted([int(t), round(km, 4)] for t, km in curve)
    return {"mode": cfg["mode"], "marks": cfg["marks"], "start": min(t0s), "riders": list(riders.values())}


def rank_score(x: dict, mode: str) -> float:
    """排名塔 ZSET 的分數：越大越前面。完賽 > 騎乘中 > 還沒出發 > 退賽"""
    if x["state"] == "FIN":
        return 1e9 - x["total"] / 1000
    if x["state"] == "RUN":
        return 1e6 + x["km"] * 1000 if mode == "race" else 1e9 - 1e6 - (x["gap"] or 0) / 1000
    return 0 if x["state"] == "WAIT" else -1


async def publish(tid: str, commit: bool = False):
    """把名次推給所有人。commit：worker 每秒算的那次，會存名次、發超車與比賽結束的事件。"""
    cfg = await load_cfg(tid)
    if not cfg:
        return
    st = await standings(tid, cfg)
    passed = st.pop("passed")
    if commit and st["rows"]:
        # 名次照算好的順序存；同分（並排）時用極小的差距保住順序
        score, ranks = float("inf"), {}
        for x in st["rows"]:
            score = min(rank_score(x, cfg["mode"]), score - 0.001)
            ranks[x["uid"]] = score
        async with r.pipeline(transaction=True) as p:
            p.delete(K.race_rank(tid))
            p.zadd(K.race_rank(tid), ranks)
            await p.execute()
        if passed and st["go"] and st["now"] - st["go"] > QUIET_MS:
            names = {u: await r.hget(K.user(u), "nickname") or "" for pair in passed for u in pair}
            for a, b in passed:
                await events.emit(tid, "race_pass", a, f"超越 {names[b]}", over=b)
        if st["phase"] == "done" and await r.hsetnx(K.race(tid), "done", st["now"]):
            win = next((x for x in st["rows"] if x["state"] == "FIN"), None)
            if win:
                nick = await r.hget(K.user(win["uid"]), "nickname") or ""
                await events.emit(tid, "race_done", None, f"比賽結束，冠軍 {nick} {clock(win['total'])}")
    await events.publish(tid, {"kind": "race", **st})


LATER: dict[str, asyncio.Task] = {}


async def tick(tid: str, force: bool = False):
    """一秒最多算一次；force（有人越線）撞到節流時，等鎖過期再補算一次，最後一筆成績不會漏掉。"""
    if await r.set(K.race_tick(tid), 1, nx=True, px=TICK_MS):
        await publish(tid, commit=True)
    elif force and tid not in LATER:
        async def later():
            try:
                await asyncio.sleep(TICK_MS / 1000 + 0.05)
            finally:
                LATER.pop(tid, None)
            await tick(tid, True)
        LATER[tid] = asyncio.create_task(later())
