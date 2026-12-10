"""地理計算：距離、迷霧格子、時段分類。匯入工具和即時回報共用。"""
import math
from datetime import datetime, timedelta, timezone

TPE = timezone(timedelta(hours=8))
CELL = 0.0015            # 迷霧格子大小（度），約 150～170 公尺
INTERP_STEP_M = 80       # 兩點之間每 80 公尺補一個格子，避免沿路出現斷點
MAX_INTERP_GAP_S = 180   # 兩點相隔超過 3 分鐘就不補（可能是斷訊或搭車）
MAX_INTERP_DIST_M = 3000
MAX_SPEED_KMH = 250      # 超過視為飛機或資料跳點
ALT_MIN_M, ALT_MAX_M = -100, 4500   # 台灣最高 3952 m；超出這個範圍的海拔當成 GPS 雜訊

# 里程／移動時間的共用規則（即時足跡 ingest、行程統計 Lua、回放摘要都用這一份）
MIN_MOVE_M = 3           # 離上一個「錨點」不到 max(3 m, 這點的精度) 不算里程：停車時 GPS 漂移不灌里程
MAX_ACC_M = 50           # 精度差於 50 公尺的點：只更新目前位置，不算里程、不畫軌跡
MAX_GAP_S = 3600         # 斷訊超過 1 小時後換地方，不算里程
MOVING_KMH = 5           # 這段平均速度 ≥ 5 km/h 才算「移動時間」
MOVING_MAX_DT_S = 60     # 兩點相隔超過 60 秒就不算移動時間（可能是休息）

BUCKETS = ("dawn", "day", "dusk", "night")
BUCKET_NAME = {"dawn": "清晨 4–8 點", "day": "白天 8–17 點", "dusk": "傍晚 17–20 點", "night": "夜間 20–4 點"}


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def approx_m(lat1, lon1, lat2, lon2):
    """短距離（幾公里內）用平面近似：誤差遠小於 GPS 精度，比 haversine 快幾倍。只給畫線切段這類門檻判斷用；
    里程、統計一律用 haversine_m。"""
    k = 6371000.0 * math.pi / 180          # 和 haversine_m 同一個地球半徑，兩者才對得上
    return k * math.hypot((lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2)), lat2 - lat1)


def bearing_deg(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def is_rough(acc) -> bool:
    """精度太差（例如室內、隧道剛出來）的點。acc 沒給（舊資料、模擬器）視為可用。"""
    try:
        return acc is not None and acc != "" and float(acc) > MAX_ACC_M
    except (TypeError, ValueError):
        return False


def min_move_m(acc) -> float:
    """位移小於定位誤差半徑就分不出是移動還是漂移。"""
    try:
        a = float(acc) if acc not in (None, "") else 0.0
    except (TypeError, ValueError):
        a = 0.0
    return max(MIN_MOVE_M, min(a, MAX_ACC_M))


def step(anchor, cur, acc=None):
    """里程累計的一步。anchor／cur 是 (ts_ms, lat, lon)；anchor 是上一個「算進里程」的點，acc 是 cur 的精度（公尺）。
    回傳 (這步算進里程的公尺, 算進移動時間的秒數, 新的 anchor)。
    位移不到 min_move_m(acc) 時 anchor 不動，等真的移動了再一起算，慢速前進也不會被吃掉。
    db.py 的 UPDATE_STATS_LUA 是同一套規則的 Lua 版，門檻由這裡的常數傳進去。"""
    if anchor is None:
        return 0.0, 0.0, cur
    dt = (cur[0] - anchor[0]) / 1000
    if dt <= 0:
        return 0.0, 0.0, anchor
    d = haversine_m(anchor[1], anchor[2], cur[1], cur[2])
    if dt > MAX_GAP_S or d / dt * 3.6 > MAX_SPEED_KMH:
        return 0.0, 0.0, cur       # 跳點或斷訊太久：不算，從這裡重新起算
    if d < min_move_m(acc):
        return 0.0, 0.0, anchor
    moving = dt if dt <= MOVING_MAX_DT_S and d / dt * 3.6 >= MOVING_KMH else 0.0
    return d, moving, cur


def cell_of(lat, lon):
    return f"{math.floor(lat / CELL)}:{math.floor(lon / CELL)}"


def local_dt(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, TPE)


def day_key(ts_ms):
    return local_dt(ts_ms).strftime("%Y%m%d")


# 台北時間的小時 → 時段（4–8 清晨、8–17 白天、17–20 傍晚、其餘夜間）
_BUCKET_OF_HOUR = tuple("dawn" if 4 <= h < 8 else "day" if 8 <= h < 17 else "dusk" if 17 <= h < 20 else "night" for h in range(24))


def local_hour(ts_ms):
    """台北時間的小時。台灣固定 +8、沒有日光節約，直接用整數算（足跡線一次要算十幾萬點，datetime 太慢）。"""
    return (int(ts_ms) // 3_600_000 + 8) % 24


def bucket_of(ts_ms):
    return _BUCKET_OF_HOUR[local_hour(ts_ms)]


def segment_cells(prev, cur):
    """回傳從 prev 到 cur 經過的格子（含 cur）。prev/cur 是 (ts_ms, lat, lon)。
    里程不在這裡算，見 step()。"""
    ts, lat, lon = cur
    if prev is None:
        return {cell_of(lat, lon)}
    pts, plat, plon = prev
    dist = haversine_m(plat, plon, lat, lon)
    dt_s = max(0.001, (ts - pts) / 1000)
    cells = {cell_of(lat, lon)}
    if dist / dt_s * 3.6 > MAX_SPEED_KMH:
        return cells
    if dt_s <= MAX_INTERP_GAP_S and dist <= MAX_INTERP_DIST_M:
        n = int(dist // INTERP_STEP_M)
        for i in range(1, n + 1):
            f = i / (n + 1)
            cells.add(cell_of(plat + (lat - plat) * f, plon + (lon - plon) * f))
    return cells


NEAR_TIE_M = 30   # 離路線距離差在 30 m 內的線段當成「一樣近」（同一條路來回、平行的彎道），再用其他規則挑
BACK_KM = 0.03    # 比到過最遠的里程退後 30 m 以內都還算「沒有往回騎」（停車時 GPS 前後飄、折返點剛掉頭）


def project_on_route(coords, cum, lat, lon, hint=None, reached_km=None):
    """把點投影到路線（折線）上，回傳 (沿路線 km, 離路線 m, 線段 index)。先在上次位置附近找，找不到才全段掃。
    hint：上一點投影到的線段 index；reached_km：這條路線到目前為止到過的最遠里程（呼叫端自己記）。
    路線在同一處來回時，一樣近的線段裡取「不比 reached_km 退後 BACK_KM 以上」的最前面一段（都退後了就取最前面的），
    進度才不會被 GPS 飄移帶到去程／回程另一邊、差好幾公里。折返點剛掉頭時還貼著去程，進度會先退最多 BACK_KM 才接上回程。
    （用「上一點」當基準不行：每步只退幾公尺，會一路沿著去程往回爬。）
    離路線的距離一律是到整條路線（掃描範圍內）最近的距離，不受挑哪一段影響。"""
    kx, ky = 111320 * math.cos(math.radians(lat)), 110540

    def km_of(c):
        return cum[c[1]] + (cum[c[1] + 1] - cum[c[1]]) * c[2]

    def scan(lo, hi, earliest=False):
        best = (float("inf"), 0, 0.0)
        cands = []
        follow = reached_km is not None and not earliest
        for i in range(max(0, lo), min(len(coords) - 1, hi)):
            ax, ay = (coords[i][0] - lon) * kx, (coords[i][1] - lat) * ky
            bx, by = (coords[i + 1][0] - lon) * kx, (coords[i + 1][1] - lat) * ky
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
            px, py = ax + t * dx, ay + t * dy
            d = px * px + py * py
            if earliest or follow:
                cands.append((d, i, t))
            if d < best[0]:
                best = (d, i, t)
        if earliest and cands:
            # 路線在同一處來回（先到關渡宮再折回北投）時，全域最近點會落在不同段，同一點的人進度差好幾公里：
            # 沒有上一次位置可參考時，在「最近距離 +30 m」以內的線段裡取路線上最前面的一段
            lim = (math.sqrt(best[0]) + NEAR_TIE_M) ** 2
            return min((c for c in cands if c[0] <= lim), key=lambda c: c[1]), best[0]
        if follow and cands:
            lim = (math.sqrt(best[0]) + NEAR_TIE_M) ** 2
            near = [c for c in cands if c[0] <= lim]
            ahead = [c for c in near if km_of(c) >= reached_km - BACK_KM]
            return (min(ahead, key=km_of) if ahead else max(near, key=km_of)), best[0]
        return best, best[0]

    best, d2 = scan(hint - 150, hint + 400) if hint is not None else ((float("inf"), 0, 0.0), float("inf"))
    if d2 > 300 ** 2:
        best, d2 = scan(0, len(coords), earliest=True)
    i = best[1]
    return km_of(best), math.sqrt(d2), i
