"""API 延遲量測：用合成資料（不碰 data/ 的真實軌跡）灌一個帳號，量各端點的冷／熱延遲。

前置：臨時環境的 api＋worker（見最新 handoff「臨時環境」），不要對本機 6390 或正式機跑。
用法：python3 scripts/bench/api_bench.py [http://127.0.0.1:8759] [--days 300]
輸出每個端點：第一次（冷，沒快取）與之後 5 次的中位數（熱），以及回應大小。
"""
import argparse
import json
import math
import random
import statistics
import time
import urllib.error
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://127.0.0.1:8759")
ap.add_argument("--days", type=int, default=300, help="足跡天數（每天一趟 600 點）")
ap.add_argument("--riders", type=int, default=4)
args = ap.parse_args()
BASE = args.base


def call(method, path, body=None, token=None, raw=None, headers=None):
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    req = urllib.request.Request(BASE + path, method=method, data=data, headers={
        "Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})})
    t = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as res:
        out = res.read()
    return (time.perf_counter() - t) * 1000, out


def jcall(*a, **kw):
    return json.loads(call(*a, **kw)[1] or b"null")


def user(prefix):
    name = f"{prefix}{random.randrange(10**6)}"
    return jcall("POST", "/api/register", {"username": name, "password": "bench-password"})["token"]


def synthetic_gpx(days):
    """每天一趟：台灣西半部隨機起點，5 秒一點、時速 20～60 的隨機漫步。"""
    rnd = random.Random(42)
    end = int(time.time()) - 86400 * 2
    rows = []
    for d in range(days):
        t = end - (days - d) * 86400 + rnd.randrange(6, 20) * 3600
        lat, lon, ang = 23.0 + rnd.random() * 2, 120.3 + rnd.random() * 0.8, rnd.random() * 6.28
        for _ in range(600):
            ang += rnd.uniform(-0.3, 0.3)
            step = rnd.uniform(20, 60) / 3.6 * 5
            lat += step * math.cos(ang) / 110540
            lon += step * math.sin(ang) / (111320 * math.cos(math.radians(lat)))
            rows.append(f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><time>{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))}</time></trkpt>')
            t += 5
    return ('<?xml version="1.0"?><gpx version="1.1"><trk><trkseg>' + "".join(rows) + "</trkseg></trk></gpx>").encode()


def bench(label, path, token, n=5):
    cold, body = call("GET", path, token=token)
    warm = [call("GET", path, token=token)[0] for _ in range(n)]
    print(f"{label:<28} 冷 {cold:8.1f} ms   熱 {statistics.median(warm):8.1f} ms   {len(body) / 1024:9.1f} KB")
    return cold, statistics.median(warm)


print(f"準備資料：{args.days} 天足跡、{args.riders} 人行程 …")
tok = user("bench")
t0 = time.perf_counter()
job = jcall("POST", "/api/footprint/import", token=tok, raw=synthetic_gpx(args.days), headers={"X-Filename": "bench.gpx"})["job"]
while (st := jcall("GET", f"/api/footprint/imports/{job}", token=tok))["status"] not in ("done", "error"):
    time.sleep(0.5)
print(f"  匯入 {st.get('added')} 點：{(time.perf_counter() - t0):.1f} 秒（{st['status']}）")

trip = jcall("POST", "/api/trips", {"name": "效能量測"}, token=tok)
tid, code = trip["id"], trip["invite"]
toks = [tok] + [user("bench") for _ in range(args.riders - 1)]
for t in toks[1:]:
    jcall("POST", "/api/trips/join", {"code": code}, token=t)
jcall("POST", f"/api/trips/{tid}/start", {}, token=tok)
now = int(time.time() * 1000) - 3600_000
for k, t in enumerate(toks):   # 每人 1 小時、2.5 秒一點
    pts = [{"ts": now + i * 2500, "lat": 24.0 + i * 0.0002 + k * 0.001, "lon": 121.0 + k * 0.001, "speed": 12, "acc": 5} for i in range(1440)]
    for s in range(0, len(pts), 500):
        jcall("POST", "/api/track/batch", {"points": pts[s:s + 500]}, token=t)
time.sleep(2)

print("\n行程進行中")
res = {}
res["trip"] = bench("GET /trips/{id}", f"/api/trips/{tid}", tok)
res["snapshot"] = bench("GET /trips/{id}/snapshot", f"/api/trips/{tid}/snapshot", tok)
res["trips"] = bench("GET /trips", "/api/trips", tok)
jcall("POST", f"/api/trips/{tid}/finish", {}, token=tok)
time.sleep(3)
print("\n行程結束後")
res["replay"] = bench("GET /trips/{id}/replay", f"/api/trips/{tid}/replay", tok)
res["series"] = bench("GET /trips/{id}/series", f"/api/trips/{tid}/series?kind=speed", tok)
print("\n足跡（%d 天）" % args.days)
d1 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * (args.days + 5)))
d2 = time.strftime("%Y-%m-%d")
res["summary"] = bench("GET /footprint/summary", "/api/footprint/summary", tok)
res["cells_all"] = bench("GET /footprint/cells/all", "/api/footprint/cells/all", tok)
res["cells"] = bench("GET /footprint/cells 全期間", f"/api/footprint/cells?from={d1}&to={d2}", tok)
res["cells_night"] = bench("GET /footprint/cells 夜間", f"/api/footprint/cells?from={d1}&to={d2}&buckets=night", tok)
res["lines"] = bench("GET /footprint/lines 全期間", f"/api/footprint/lines?from={d1}&to={d2}", tok)
res["lines_day"] = bench("GET /footprint/lines 白天", f"/api/footprint/lines?from={d1}&to={d2}&buckets=day", tok)
res["heat"] = bench("GET /me/heat", "/api/me/heat", tok)
res["stats"] = bench("GET /me/stats", "/api/me/stats", tok)
res["towns"] = bench("GET /me/towns", "/api/me/towns", tok)
print("\n最慢前 5 名（冷）：")
for k, (c, w) in sorted(res.items(), key=lambda x: -x[1][0])[:5]:
    print(f"  {k:<14} 冷 {c:8.1f} ms  熱 {w:8.1f} ms")
