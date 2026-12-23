"""Redis 連線與 Lua script。所有 key 的命名都集中在 K。"""
import os

import redis.asyncio as aioredis

from app import geo
from app.redis_url import default_redis_url

REDIS_URL = default_redis_url()

r: aioredis.Redis = aioredis.from_url(REDIS_URL, decode_responses=True)


class K:
    """Key 命名規則（對應規格 7.1）。"""
    user = staticmethod(lambda uid: f"user:{uid}")
    username = staticmethod(lambda name: f"username:{name}")
    session = staticmethod(lambda tok: f"session:{tok}")
    device = staticmethod(lambda tok: f"device:{tok}")
    user_device = staticmethod(lambda uid: f"user:{uid}:device")
    user_trips = staticmethod(lambda uid: f"user:{uid}:trips")
    active_trip = staticmethod(lambda uid: f"user:{uid}:active_trip")
    last = staticmethod(lambda uid: f"user:{uid}:last")

    trip = staticmethod(lambda tid: f"trip:{tid}")
    invite = staticmethod(lambda code: f"invite:{code}")
    watch = staticmethod(lambda tok: f"watch:{tok}")             # 觀看連結（免登入看戰情室）→ tid；行程結束就失效
    members = staticmethod(lambda tid: f"trip:{tid}:members")
    role = staticmethod(lambda tid: f"trip:{tid}:role")          # Hash：uid → viewer（只看）／car（後援車）；沒有＝騎士
    kicked = staticmethod(lambda tid: f"trip:{tid}:kicked")      # Set：被建立者移出的人（錯誤畫面分辨「被移出」和「不是成員」）
    active = staticmethod(lambda tid: f"trip:{tid}:active")
    geo = staticmethod(lambda tid: f"trip:{tid}:geo")
    state = staticmethod(lambda tid, uid: f"trip:{tid}:state:{uid}")
    hb = staticmethod(lambda tid, uid: f"hb:{tid}:{uid}")
    track = staticmethod(lambda tid, uid: f"track:{tid}:{uid}")
    events = staticmethod(lambda tid: f"trip:{tid}:events")
    live = staticmethod(lambda tid: f"trip:{tid}:live")
    ts_speed = staticmethod(lambda tid, uid: f"ts:{tid}:{uid}:speed")
    ts_alt = staticmethod(lambda tid, uid: f"ts:{tid}:{uid}:alt")
    stats = staticmethod(lambda tid, uid: f"trip:{tid}:stats:{uid}")
    lagflag = staticmethod(lambda tid: f"trip:{tid}:lagflag")     # Hash uid → behind／ahead（目前在警示中）
    gap = staticmethod(lambda tid: f"trip:{tid}:gap")             # Hash uid → 與全隊中心的距離（km，負＝落後）
    waypoints = staticmethod(lambda tid: f"trip:{tid}:waypoints")   # GEO：集合點／休息點
    wp = staticmethod(lambda tid, wid: f"trip:{tid}:wp:{wid}")
    arrived = staticmethod(lambda tid, wid: f"trip:{tid}:arrived:{wid}")
    allin = staticmethod(lambda tid, wid: f"trip:{tid}:allin:{wid}")
    marks = staticmethod(lambda tid: f"trip:{tid}:marks")           # GEO：地圖標註
    mark = staticmethod(lambda tid, mid: f"trip:{tid}:mark:{mid}")
    sos = staticmethod(lambda tid: f"trip:{tid}:sos")               # Hash：uid → 還沒解除的 SOS 事件 ID
    route = staticmethod(lambda rid: f"route:{rid}")                # RedisJSON：路線
    progress = staticmethod(lambda tid: f"trip:{tid}:progress")     # Hash：uid → 沿路線里程（km）
    offroute = staticmethod(lambda tid: f"trip:{tid}:offroute")     # Hash：uid → 偏離路線中（只通知一次）
    navroute = staticmethod(lambda tid, uid: f"trip:{tid}:navroute:{uid}")  # RedisJSON：偏離後幫這個人重算的個人路線（接回車隊前用）
    routes = staticmethod(lambda tid: f"trip:{tid}:routes")         # Stream：騎乘中每次換路線一筆（rid、誰改的、km），回放畫舊路線用
    stuck = staticmethod(lambda tid: f"trip:{tid}:stuck")           # Hash：異常久停中的人（只通知一次）
    lagchk = staticmethod(lambda tid: f"trip:{tid}:lagchk")       # 節流鎖：一個行程 2 秒判斷一次
    # 競速模式（app/race.py）
    race = staticmethod(lambda tid: f"race:{tid}")                # Hash：賽制、罰秒、計時點、對應的路線
    race_rider = staticmethod(lambda tid, uid: f"race:{tid}:r:{uid}")    # Hash：這個人的計時狀態（上一點、下一個計時點、各分段、總時間）
    race_pass = staticmethod(lambda tid, uid: f"race:{tid}:pass:{uid}")  # ZSET：score＝里程、member＝時間 → 查「他在第 X 公里是幾點幾分」
    race_splits = staticmethod(lambda tid: f"race:{tid}:splits")  # Stream：每次越線一筆
    race_best = staticmethod(lambda tid: f"race:{tid}:best")      # Hash：每個分段全場最快（毫秒、誰）
    race_finish = staticmethod(lambda tid: f"race:{tid}:finish")  # ZSET：score＝總時間（毫秒），ZADD NX 每人只記一次
    race_rank = staticmethod(lambda tid: f"race:{tid}:rank")      # ZSET：排名塔，ZREVRANGE 直接是名次
    race_go = staticmethod(lambda tid: f"race:{tid}:go")          # String：同時出發的燈滅時間（伺服器毫秒）
    race_dnf = staticmethod(lambda tid: f"race:{tid}:dnf")        # Set：按了放棄的人
    race_tick = staticmethod(lambda tid: f"race:{tid}:tick")      # 節流鎖：一秒算一次名次，多個 worker 只有一個在算
    ingest = "stream:ingest"
    ts_writes = "ts:sys:writes"

    footprint = staticmethod(lambda uid: f"footprint:{uid}")
    fp_ver = staticmethod(lambda uid: f"fp:ver:{uid}")
    fp_geo = staticmethod(lambda uid: f"footprint:{uid}:geo")     # GEO：每個足跡點（成員＝Stream ID），熱力圖放大時 GEOSEARCH BYBOX
    fp_warm = staticmethod(lambda uid: f"fp:warm:{uid}")
    daykm = staticmethod(lambda uid: f"footprint:{uid}:daykm")
    fog = staticmethod(lambda uid, day, bucket: f"fog:{uid}:{day}:{bucket}")
    fog_all = staticmethod(lambda uid: f"fog:{uid}:all")
    cache_lines = staticmethod(lambda uid, ver, q: f"cache:lines:{uid}:{ver}:{q}")
    cache_cells = staticmethod(lambda uid, ver: f"cache:cells:{uid}:{ver}")
    cache_summary = staticmethod(lambda uid, ver: f"cache:summary:{uid}:{ver}")


# 結束自己的紀錄：移出 active，最後一個人離開時把行程標成 ended。
# 用 Lua 確保「移除＋檢查是否為空＋改狀態」是原子操作，兩人同時按也不會漏掉。
END_RECORD_LUA = """
local removed = redis.call('SREM', KEYS[1], ARGV[1])
redis.call('DEL', KEYS[3])
if redis.call('GET', KEYS[4]) == ARGV[2] then redis.call('DEL', KEYS[4]) end
local left = redis.call('SCARD', KEYS[1])
if left == 0 and redis.call('HGET', KEYS[2], 'status') == 'live' then
  redis.call('HSET', KEYS[2], 'status', 'ended', 'ended_at', ARGV[3])
  return {removed, left, 1}
end
return {removed, left, 0}
"""
end_record = r.register_script(END_RECORD_LUA)


# Worker（stats group）：更新一個人的里程／極速／移動時間。
# 依 ts 去重：比上次處理過的還舊（重送或亂序）就直接略過，所以 at-least-once 重送不會重算里程。
# ARGV: ts(ms) lat lon kmh（沒有速度傳 -1） acc（沒有傳 -1） 然後是 STATS_RULE_ARGS 六個門檻
UPDATE_STATS_LUA = """
-- 與 geo.step() 同一套規則，門檻由 Python 傳入（ARGV[6..10]）。
-- ts/lat/lon 是「錨點」（上一個算進里程的點），lts 是最後處理過的時間戳（去重用）。
local ts, lat, lon, kmh, acc = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3]), tonumber(ARGV[4]), tonumber(ARGV[5])
local MIN_MOVE, MAX_ACC, MAX_KMH, MAX_GAP, MOVING_KMH, MOVING_DT =
  tonumber(ARGV[6]), tonumber(ARGV[7]), tonumber(ARGV[8]), tonumber(ARGV[9]), tonumber(ARGV[10]), tonumber(ARGV[11])
local prev = redis.call('HMGET', KEYS[1], 'ts', 'lat', 'lon', 'lts')
local seen = tonumber(prev[4] or prev[1] or '0')
if prev[1] and seen >= ts then return 0 end
redis.call('HSET', KEYS[1], 'lts', ARGV[1])
redis.call('HINCRBY', KEYS[1], 'points', 1)
-- 精度太差：不算里程、不當錨點、不更新極速
if acc >= 0 and acc > MAX_ACC then return 1 end
local move_anchor = true
if prev[1] then
  local dt = (ts - tonumber(prev[1])) / 1000
  local rad = math.pi / 180
  local p1, p2 = tonumber(prev[2]) * rad, lat * rad
  local dp, dl = p2 - p1, (lon - tonumber(prev[3])) * rad
  local a = math.sin(dp / 2) ^ 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ^ 2
  local d = 2 * 6371000 * math.asin(math.sqrt(math.min(1, a)))
  if dt > 0 and dt <= MAX_GAP and d / dt * 3.6 <= MAX_KMH then
    if d < math.max(MIN_MOVE, math.min(acc, MAX_ACC)) then
      move_anchor = false   -- 停車漂移：錨點不動，等真的移動再一起算
    else
      redis.call('HINCRBYFLOAT', KEYS[1], 'km', d / 1000)
      if dt <= MOVING_DT and d / dt * 3.6 >= MOVING_KMH then redis.call('HINCRBYFLOAT', KEYS[1], 'moving_s', dt) end
    end
  end
end
if kmh >= 0 and kmh < MAX_KMH and kmh > tonumber(redis.call('HGET', KEYS[1], 'max_kmh') or '0') then
  redis.call('HSET', KEYS[1], 'max_kmh', kmh)
end
if move_anchor then redis.call('HSET', KEYS[1], 'ts', ARGV[1], 'lat', ARGV[2], 'lon', ARGV[3]) end
return 1
"""
update_stats = r.register_script(UPDATE_STATS_LUA)
STATS_RULE_ARGS = [geo.MIN_MOVE_M, geo.MAX_ACC_M, geo.MAX_SPEED_KMH, geo.MAX_GAP_S, geo.MOVING_KMH, geo.MOVING_MAX_DT_S]


# Worker（alerts group）：落隊判斷（規格 7.4）。
# 有路線（ARGV[2]=1）：用「沿路線里程」（worker 把每個人投影到路線上算出來的），中位數當中心，差多少就是落後多少。
#   山路彎道多時直線距離會失真，沿路線才準。
# 沒路線：與全隊中心的直線距離，中心＝在線隊友座標的「中位數」（不用平均：落很後面的人會把平均拉過去）；
#   前後用「已騎里程」（stats group 算的）判斷，大家從同一個地方出發時就近似沿路線的進度。
# 只有兩個人時沒有中位數可言，以比較前面的那位當中心。全隊都停著不判斷（休息站裡走動不該警示）。
# 進入警示要超過門檻，解除要回到門檻 75% 以內（遲滯），避免在門檻附近一直跳。
# 「判斷＋改旗標」在同一個 Lua 裡完成，多個 worker 同時判斷同一個行程也只會發一次警示。
# KEYS: geo, lagflag, progress, 然後每人兩個：state, stats    ARGV: 門檻(公尺), 是否用路線(1/0), uid1…uidN
# 回傳：{uid, 帶正負號的距離(公尺，負＝落後), 轉換(0 無／1 落隊／2 衝太前面／3 跟上)} 攤平成一維
LAG_LUA = """
local thr = tonumber(ARGV[1])
local useRoute = ARGV[2] == '1'
local R, moving = {}, false
for n = 3, #ARGV do
  local uid = ARGV[n]
  local k = 2 * (n - 3) + 4
  local st = redis.call('HMGET', KEYS[k], 'status', 'speed')
  if st[1] == 'ok' then
    local pos = redis.call('GEOPOS', KEYS[1], uid)[1]
    local rk = useRoute and tonumber(redis.call('HGET', KEYS[3], uid)) or nil
    if pos and (rk or not useRoute) then
      local km = tonumber(redis.call('HGET', KEYS[k + 1], 'km') or '0')
      table.insert(R, {uid = uid, lon = tonumber(pos[1]), lat = tonumber(pos[2]), km = useRoute and rk or km})
      if (tonumber(st[2]) or 0) >= 2 then moving = true end
    end
  end
end
if #R < 2 then return {} end

local function median(field)
  local a = {}
  for _, r in ipairs(R) do table.insert(a, r[field]) end
  table.sort(a)
  local n = #a
  if n % 2 == 1 then return a[(n + 1) / 2] end
  return (a[n / 2] + a[n / 2 + 1]) / 2
end
local clat, clon, ckm = median('lat'), median('lon'), median('km')
if #R == 2 then
  local lead = R[1].km >= R[2].km and R[1] or R[2]
  clat, clon, ckm = lead.lat, lead.lon, lead.km
end
local kx, ky = 111320 * math.cos(math.rad(clat)), 110540

local out = {}
for _, r in ipairs(R) do
  local dist
  if useRoute then
    dist = math.abs(r.km - ckm) * 1000
  else
    local dx, dy = (r.lon - clon) * kx, (r.lat - clat) * ky
    dist = math.sqrt(dx * dx + dy * dy)
  end
  local ahead = r.km > ckm
  local flag = redis.call('HGET', KEYS[2], r.uid)
  local tr = 0
  if flag and dist < thr * 0.75 then
    redis.call('HDEL', KEYS[2], r.uid); tr = 3
  elseif not flag and moving and dist > thr then
    if ahead then redis.call('HSET', KEYS[2], r.uid, 'ahead'); tr = 2
    else redis.call('HSET', KEYS[2], r.uid, 'behind'); tr = 1 end
  end
  table.insert(out, r.uid); table.insert(out, math.floor((ahead and dist or -dist) + 0.5)); table.insert(out, tr)
end
return out
"""
check_lag = r.register_script(LAG_LUA)


# Worker（alerts group）：某人進入集合點半徑。
# SADD 回傳 1 才是「第一次抵達」；再檢查 active 的人是不是都在 arrived 裡（SDIFF 為空），
# 是的話用 SET NX 搶「全員到齊」旗標。全部在一個 script 裡，兩個 worker 同時處理最後兩個人也只會發一次。
# 後援車（身分 Hash 裡是 car）不用等：SDIFF 剩下的人如果都是後援車也算到齊。
# KEYS: arrived, active, allin, role    ARGV: uid
# 回傳：{是否第一次抵達, 是否剛好全員到齊}
ARRIVE_LUA = """
local new = redis.call('SADD', KEYS[1], ARGV[1])
local all = 0
if redis.call('SCARD', KEYS[2]) > 0 then
  local left = 0
  for _, u in ipairs(redis.call('SDIFF', KEYS[2], KEYS[1])) do
    if redis.call('HGET', KEYS[4], u) ~= 'car' then left = left + 1 end
  end
  if left == 0 and redis.call('SET', KEYS[3], '1', 'NX') then all = 1 end
end
return {new, all}
"""
arrive = r.register_script(ARRIVE_LUA)

# Worker（alerts group）：這個人的「警示時間游標」。點的 ts 比上一個處理過的新才回 1 並推進游標。
# 斷網補傳、Traccar 重送、多個 worker 搶著處理時，舊點會晚到；沿路線里程（progress）與久停起點（stop_since）
# 都只該被「更新的點」改寫，否則舊點會把里程拉回去造成落隊誤報、或把 stop_since 改成很久以前造成久停誤報。
# 放在 state hash 的 ats 欄位，行程重置時跟著 state 一起刪。
# KEYS: state    ARGV: ts（毫秒）
ADVANCE_LUA = """
local last = tonumber(redis.call('HGET', KEYS[1], 'ats') or '0')
local ts = tonumber(ARGV[1])
if ts > last then
  redis.call('HSET', KEYS[1], 'ats', ARGV[1])
  return 1
end
return 0
"""
advance_alert_ts = r.register_script(ADVANCE_LUA)


# Worker（alerts group）：競速的一個點。越線判定、分段、全場最快、完賽在同一個 script 裡做完：
# 同一筆重送（ts 不比上一點新）直接略過，兩個 worker 同時處理也不會有兩個人都拿到「全場最快」。
# 越線看沿路線里程：上一點 < 線 <= 這一點；越線時間用兩點的時間依里程比例內插。
# 偏離路線（on=0）的點不推進；回到路線那一點一次補過線，時間用回來的時間、標 cut，不算全場最快。
# 計時賽：停在起點線上（線後 tol 內、慢於 vmin）算還沒出發，GPS 飄過線不會開始跑錶；騎回線後面就重新出發。
# 同時出發：燈滅前的點只記位置；燈滅那一刻人已經超過起點線 tol 以上＝偷跑加罰秒。
# 前後兩點隔超過 GAP（停車時手機很久才送一次）不能當成等速前進：同時出發看燈滅前最後一點在哪，
# 計時賽用當下速度回推過線時間。沒有證據就不罰。
# KEYS: rider, pass, splits, best, finish, go
# ARGV: uid, ts, km, on(1/0), mode(race/tt), 罰秒(ms), 偷跑容許(km), 偷跑最遠(km), 時速上限(km/h),
#       起步速度(m/s), 手機回報的速度(m/s，沒有＝-1), 計時點里程…
# 回傳：每次越線 7 個值攤平：計時點序號(1＝起點線，0＝偷跑), 越線時間, 分段(ms), 是否全場最快, 是否漏線補記, 總時間(ms，-1＝還沒完賽), 名次
RACE_STEP_LUA = """
local function str(n) return string.format('%.0f', n) end
local uid, ts, km = ARGV[1], tonumber(ARGV[2]), tonumber(ARGV[3])
local mode, pen = ARGV[5], tonumber(ARGV[6])
local tol, far, vmax = tonumber(ARGV[7]), tonumber(ARGV[8]), tonumber(ARGV[9])
local vmin, spd = tonumber(ARGV[10]), tonumber(ARGV[11])
local GAP = 3000
local M = {}
for i = 12, #ARGV do M[#M + 1] = tonumber(ARGV[i]) end
local h = redis.call('HMGET', KEYS[1], 'ts', 'km', 'next', 't0', 'off', 'total', 'last', 'pen')
local pts, pkm = tonumber(h[1] or ''), tonumber(h[2] or '')
local nxt, t0, last = tonumber(h[3] or '1'), tonumber(h[4] or ''), tonumber(h[7] or '')
local own = tonumber(h[8] or '0')
if h[6] or (pts and ts <= pts) then return {} end
if ARGV[4] ~= '1' then redis.call('HSET', KEYS[1], 'off', '1'); return {} end
local back = h[5] == '1'
local go = tonumber(redis.call('GET', KEYS[6]) or '')
if mode == 'race' and (not go or ts < go) then
  redis.call('HSET', KEYS[1], 'ts', ARGV[2], 'km', ARGV[3], 'off', '0')
  return {}
end
local out = {}
local function push(...) for _, v in ipairs({...}) do out[#out + 1] = v end end

if mode == 'race' and not t0 then
  t0 = go
  local kgo
  if pts and go - pts < 120000 then
    kgo = pkm
    if ts - pts <= GAP then kgo = pkm + (km - pkm) * (go - pts) / (ts - pts) end
  elseif km >= M[1] and km <= M[1] + far then kgo = M[1] end
  if kgo and kgo >= M[1] and kgo <= M[1] + far then
    nxt, last = 2, go
    redis.call('ZADD', KEYS[2], ARGV[12], str(go))
    if kgo > M[1] + tol then
      own = pen
      push('0', str(go), '0', '0', '0', '-1', '0')
    end
  end
end

if mode == 'tt' and nxt == 2 and km < M[1] - tol then
  redis.call('DEL', KEYS[2])
  redis.call('HDEL', KEYS[1], 't0', 'last')
  nxt, t0, last = 1, nil, nil
end
if mode == 'tt' and nxt == 1 and km >= M[1] and km <= M[1] + tol then
  local v = pts and (km - pkm) * 1000000 / (ts - pts) or 0
  if v < vmin or (spd >= 0 and spd < vmin) then km = M[1] - 0.00001 end
end

if pkm then
  if nxt > 1 and km < pkm then km = pkm end
  local skip = back or (ts - pts > 0 and (km - pkm) / (ts - pts) * 3600000 > vmax)
  while nxt <= #M and pkm < M[nxt] and km >= M[nxt] do
    local tc = ts
    if not skip then tc = math.floor(pts + (M[nxt] - pkm) / (km - pkm) * (ts - pts) + 0.5) end
    if mode == 'race' and tc < go then tc = go end
    if mode == 'tt' and nxt == 1 and not skip and ts - pts > GAP and spd >= vmin then
      tc = math.max(tc, math.floor(ts - (km - M[1]) * 1000000 / spd + 0.5))
    end
    local split, top, total, place = 0, 0, -1, 0
    if nxt == 1 then
      if mode == 'tt' then t0 = tc end
    else
      local sec = tostring(nxt - 1)
      split = tc - (nxt == 2 and t0 or last)
      redis.call('HSET', KEYS[1], 's' .. sec, str(split))
      if skip then redis.call('HSET', KEYS[1], 'c' .. sec, '1')
      else
        local b = tonumber(redis.call('HGET', KEYS[4], sec) or '')
        if not b or split < b then
          redis.call('HSET', KEYS[4], sec, str(split), 'u' .. sec, uid)
          top = 1
        end
      end
      if nxt == #M then
        total = tc - t0 + own
        redis.call('ZADD', KEYS[5], 'NX', str(total), uid)
        redis.call('HSET', KEYS[1], 'total', str(total), 'fin', str(tc))
        place = redis.call('ZRANK', KEYS[5], uid) + 1
      end
    end
    redis.call('ZADD', KEYS[2], ARGV[11 + nxt], str(tc))
    redis.call('XADD', KEYS[3], '*', 'uid', uid, 'mark', tostring(nxt), 'ts', str(tc), 'split', str(split),
               'best', tostring(top), 'cut', skip and '1' or '0', 'total', str(total))
    push(tostring(nxt), str(tc), str(split), tostring(top), skip and '1' or '0', str(total), tostring(place))
    last = tc
    nxt = nxt + 1
  end
end
if nxt > 1 and nxt <= #M then redis.call('ZADD', KEYS[2], km, ARGV[2]) end
redis.call('HSET', KEYS[1], 'ts', ARGV[2], 'km', string.format('%.5f', km), 'next', tostring(nxt), 'off', '0', 'pen', str(own))
if t0 then redis.call('HSET', KEYS[1], 't0', str(t0)) end
if last then redis.call('HSET', KEYS[1], 'last', str(last)) end
return out
"""
race_step = r.register_script(RACE_STEP_LUA)
