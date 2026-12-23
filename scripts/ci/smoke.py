"""CI 冒煙測試：對剛啟動的 api（http://127.0.0.1:8750）走一遍最基本的流程。
註冊 → 建行程 → 開始 → 回報位置 → 讀行程、回放 → 各頁面能打開。任何一步失敗就 exit 1。
只用標準函式庫，GitHub Actions 的 runner 直接跑：python3 scripts/ci/smoke.py"""
import json
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8750"
TOKEN = None


def call(method, path, body=None, expect=200):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            code, raw = res.status, res.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    if code != expect:
        sys.exit(f"失敗：{method} {path} 回 {code}（預期 {expect}）：{raw[:300].decode(errors='replace')}")
    print(f"  OK {method} {path} {code}")
    try:
        return json.loads(raw)
    except ValueError:
        return raw


for _ in range(60):  # 等 api 起來
    try:
        if call("GET", "/api/health")["redis"]:
            break
    except (SystemExit, OSError):  # 還沒起來：連線被拒／被重設
        pass
    time.sleep(2)
else:
    sys.exit("失敗：api 2 分鐘內沒有就緒")

for page in ("/", "/login", "/settings", "/race", "/assets/app.css", "/assets/common.js"):
    call("GET", page)

user = f"ci{int(time.time()) % 100000}"
TOKEN = call("POST", "/api/register", {"username": user, "password": "ci-test-pw"})["token"]
call("GET", "/api/trips", expect=200)
trip = call("POST", "/api/trips", {"name": "CI 測試"})
tid = trip.get("id") or trip.get("trip", {}).get("id")
if not tid:
    sys.exit(f"失敗：建立行程沒有回傳 id：{str(trip)[:300]}")
call("POST", f"/api/trips/{tid}/start", {})
now = int(time.time() * 1000)
for i in range(3):
    res = call("POST", "/api/track", {"lat": 25.04 + i * 0.0005, "lon": 121.56, "speed": 8, "acc": 5, "ts": now + i * 2000})
    if str(res.get("trip")) != str(tid):
        sys.exit(f"失敗：回報位置沒有進行程 {tid}：{res}")
call("GET", f"/api/trips/{tid}")
# iPhone App 的背景同步：要真的等得住（曾經等到 5 秒 Redis 逾時回 500），也要分得出行程還在不在
got = call("GET", f"/api/app/sync?trip={tid}")
if (got["trip"], got["items"]) != ("live", []):
    sys.exit(f"失敗：App 同步的行程狀態不對：{got}")
t0 = time.time()
call("GET", f"/api/app/sync?trip={tid}&after={got['last']}&wait=7")
if not 6.5 < time.time() - t0 < 10:
    sys.exit(f"失敗：App 同步應該等 7 秒，實際 {time.time() - t0:.1f} 秒")
if call("GET", f"/api/trips/{tid}/race")["race"] is not None:   # 沒設競速的行程：讀得到、內容是空的
    sys.exit("失敗：一般行程不應該有競速設定")
call("POST", f"/api/trips/{tid}/race/go", {}, expect=409)
if call("GET", f"/api/trips/{tid}/replay")["race"] is not None:   # 一般行程的回放沒有排名塔
    sys.exit("失敗：一般行程的回放不應該有競速資料")
rid = call("POST", "/api/trips", {"name": "CI 競速", "kind": "race"})["id"]   # 首頁「競速」開的：列表認得出來，取消後變回一般行程
kind = lambda: {t["id"]: t.get("kind") for t in call("GET", "/api/trips")}[rid]  # noqa: E731
was = kind()
call("DELETE", f"/api/trips/{rid}/race")
if (was, kind()) != ("race", None):
    sys.exit(f"失敗：競速行程的類型不對：{was} → {kind()}")
call("POST", f"/api/trips/{tid}/end", {})

# 匯入足跡：比剛剛即時回報還舊的 GPX（要走合併重建），worker 處理完應該新增 20 點；同一份再傳一次應該全部算重複
gpx = ('<gpx><trk><trkseg>' + ''.join(
    f'<trkpt lat="{25.0 + i * 0.0004:.6f}" lon="121.5"><time>2025-06-01T08:{i:02d}:00Z</time></trkpt>' for i in range(20))
       + '</trkseg></trk></gpx>').encode()
for want_added in (20, 0):
    req = urllib.request.Request(BASE + "/api/footprint/import", method="POST", data=gpx,
                                 headers={"Authorization": f"Bearer {TOKEN}", "X-Filename": "ci.gpx"})
    with urllib.request.urlopen(req, timeout=10) as res:
        job = json.loads(res.read())["job"]
    for _ in range(30):
        st = call("GET", f"/api/footprint/imports/{job}")
        if st["status"] in ("done", "error"):
            break
        time.sleep(1)
    if st["status"] != "done" or st.get("added") != want_added:
        sys.exit(f"失敗：匯入結果不對（預期新增 {want_added}）：{st}")
summ = call("GET", "/api/footprint/summary")
if summ.get("points", 0) < 20:
    sys.exit(f"失敗：匯入後足跡點數不對：{summ}")
print("冒煙測試通過")
