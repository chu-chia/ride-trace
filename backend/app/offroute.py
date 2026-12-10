"""偏離路線判斷：全專案唯一的判斷點。

worker 每收到一個點呼叫 step()，結果（offr＝偏離中）寫進 state 與 progress 訊息，前端只看 offr，不自己比距離；
backend/tools/navsim.py 用真實 GPS 重播時也是呼叫這裡，模擬結果才會和線上一致。

判斷方式（12-03 改，原本固定 150 m＋前端再等 10 秒）：
- 距離：離路線超過 threshold(acc)＝ 2×GPS 精度，夾在 40～100 m（訊號好時 40 m 就抓得到，訊號差時才放寬）
- 方向：時速 10 以上、移動方向和路線方向差超過 60°、又離路線 30 m 以上，也算（Y 字岔路一騎進去就抓得到）
- 移動速度要到時速 10 以上才判斷（牽車、在停車場或巷子裡走路不算；已經偏離的人停紅燈仍維持偏離）
- 正在接近路線（比上一點近 5 m 以上）不算：剛出發從巷子騎出來、或自己繞回路線上
- 連續 CONFIRM 個點都像偏離才成立（單點飄移不算）；一次就離超過門檻 2 倍（例如 40 m 門檻偏了 100 m）直接成立
- 還沒騎上這條路線（剛出發、從停車場或巷子出來）之前，要離路線超過 PREJOIN_M 才算；離路線 JOIN_M 內一次之後才用上面的嚴格判斷
- 離路線終點 ARRIVE_M 內不判斷（快到了騎進巷子、停車場）；回到門檻一半以內才算回到路線（遲滯）
- 移動方向用前後點自己算：iPhone Safari 的 coords.heading 幾乎都是 null
"""
from .geo import bearing_deg, haversine_m

OFF_MIN_M = 40
OFF_MAX_M = 100
OFF_NOACC_M = 60      # 沒有精度資料（模擬器、舊裝置）
ACC_FACTOR = 2.0
HEAD_OFF_M = 30
HEAD_DIFF_DEG = 60
MOVE_MIN_MS = 2.8     # 10 km/h 以下不判斷（牽車、停車場；這種速度 GPS 方向也亂飄）
MOVE_MIN_M = 12       # 離上一個錨點至少 12 m 才更新移動方向
GAP_RESET_S = 30      # 中間斷訊超過 30 秒，移動方向作廢
CONFIRM = 2
BACK_RATIO = 0.5
APPROACH_M = 5
STRONG_RATIO = 2.0
ARRIVE_M = 150
PREJOIN_M = 200
JOIN_M = 30           # 離路線 30 m 內才算騎上路線（精度差時門檻會放寬到 65 m 以上，不能拿門檻判斷）


def threshold(acc) -> float:
    try:
        a = float(acc)
    except (TypeError, ValueError):
        return OFF_NOACC_M
    if a <= 0:
        return OFF_NOACC_M
    return max(OFF_MIN_M, min(OFF_MAX_M, ACC_FACTOR * a))


def back_on_team(nav_off: float, team_off: float, acc) -> bool:
    """走個人路線時，自己騎回全隊路線（離個人路線夠遠、又貼著全隊路線）就接回。"""
    lim = threshold(acc)
    return nav_off > lim and team_off < lim * BACK_RATIO


def route_bearing(coords, cum, i: int, ahead_km: float = 0.03) -> float:
    """路線在第 i 段附近的行進方向：往前看 30 m（單一短線段的方向在路口會亂跳）。"""
    j = i + 1
    while j < len(coords) - 1 and cum[j] - cum[i] < ahead_km:
        j += 1
    (lon1, lat1), (lon2, lat2) = coords[i][:2], coords[j][:2]
    return bearing_deg(lat1, lon1, lat2, lon2)


def angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return 360 - d if d > 180 else d


def step(prev: dict | None, *, lat: float, lon: float, ts: int, acc, off: float, route_hd: float, route_key: str,
         remain_m: float) -> dict:
    """吃一個點，回傳新狀態。prev／回傳值：
    alat/alon/ats＝算移動方向用的錨點，hd/spd＝移動方向與速度（m/s），n＝連續像偏離的點數，off＝0/1 偏離中，
    rk＝目前判斷的是哪條路線（換路線時連續計數歸零），why＝這次判定的原因（dist／head／空字串，模擬工具顯示用）。"""
    st = dict(prev or {})
    if st.get("rk") != route_key:
        st.update(rk=route_key, n=0, off=0, poff=None, joined=0)
    # 移動方向：和錨點距離夠遠才更新，太近（停紅燈、低速）沿用上一個
    hd, spd = st.get("hd"), st.get("spd", 0.0)
    if st.get("alat") is None or (ts - st.get("ats", ts)) / 1000 > GAP_RESET_S:
        st.update(alat=lat, alon=lon, ats=ts)
        hd, spd = None, 0.0
    else:
        d = haversine_m(st["alat"], st["alon"], lat, lon)
        if d >= MOVE_MIN_M:
            dt = max(0.5, (ts - st["ats"]) / 1000)
            hd, spd = bearing_deg(st["alat"], st["alon"], lat, lon), d / dt
            st.update(alat=lat, alon=lon, ats=ts)
    st.update(hd=None if hd is None else round(hd, 1), spd=round(spd, 2))

    lim = threshold(acc)
    if off <= JOIN_M:
        st["joined"] = 1
    joined = st.get("joined")
    moving = hd is not None and spd >= MOVE_MIN_MS
    head_wrong = moving and off > HEAD_OFF_M and angle_diff(hd, route_hd) > HEAD_DIFF_DEG
    approaching = st.get("poff") is not None and off < st["poff"] - APPROACH_M
    judge = moving and not approaching and remain_m > ARRIVE_M
    if not joined:
        why = "dist" if judge and off > PREJOIN_M else ""
    else:
        why = ("dist" if off > lim else "head" if head_wrong else "") if judge else ""
    if st["off"]:
        if off < lim * BACK_RATIO and not head_wrong:
            st.update(off=0, n=0)
    else:
        st["n"] = st.get("n", 0) + 1 if why else 0
        if st["n"] >= CONFIRM or (joined and why == "dist" and off >= lim * STRONG_RATIO):
            st["off"] = 1
    st.update(lim=round(lim), why=why, poff=round(off))
    return st
