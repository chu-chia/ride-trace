"""導航偏離誤判測試：拿足跡裡的真實騎乘段（無精度資料、約 10 秒一點），每 ~800 m 取一點當途經點規劃出貼著軌跡的路線，
照實際軌跡重播，新邏輯（app/offroute.py）應該 0 次重算（搭船、地圖上沒有的路例外，新舊都會一直重算）。
  cd backend && uv run python -m tools.navsim_fp --n 12
"""
import argparse
import asyncio

from app.db import r
from tools.navsim import cum_of, route, simulate

GAP_MS = 20000


async def rides(uid, n):
    pts, cur = [], "-"
    while True:
        res = await r.xrange(f"footprint:{uid}", cur, "+", count=20000)
        for sid, f in res:
            pts.append({"ts": int(sid.split("-")[0]), "lat": float(f["lat"]), "lon": float(f["lon"]), "acc": None})
        if len(res) < 20000:
            break
        a, b = res[-1][0].split("-")
        cur = f"{a}-{int(b) + 1}"
    segs, s = [], 0
    for i in range(1, len(pts) + 1):
        if i == len(pts) or pts[i]["ts"] - pts[i - 1]["ts"] > GAP_MS:
            seg = pts[s:i]
            if len(seg) > 100:
                d = cum_of(seg)[-1]
                v = d / ((seg[-1]["ts"] - seg[0]["ts"]) / 1000) * 3.6
                if 6000 < d < 40000 and v > 20:
                    segs.append(seg)
            s = i
    return segs[-n:]


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uid", default="1")
    ap.add_argument("--n", type=int, default=10)
    a = ap.parse_args()
    total = {"old": 0, "new": 0}
    for seg in await rides(a.uid, a.n):
        cum = cum_of(seg)
        vias, nxt = [seg[0]], 800
        for p, c in zip(seg, cum):
            if c >= nxt:
                vias.append(p)
                nxt += 800
        vias.append(seg[-1])
        try:
            team = await route([{"lat": p["lat"], "lon": p["lon"], **({"name": "地圖上的點"} if 0 < i < len(vias) - 1 else {})}
                                for i, p in enumerate(vias)])
        except Exception as e:  # noqa: BLE001
            print("  跳過（算不出路線）", str(e)[:60])
            continue
        res = {m: await simulate(seg, team, m) for m in ("old", "new")}
        cnt = {m: sum(e["kind"] == "reroute" for e in res[m]["events"]) for m in res}
        for m in cnt:
            total[m] += cnt[m]
        bad = [(e["t"], e.get("why")) for e in res["new"]["events"] if e["kind"] == "offroute"]
        print(f"  {cum[-1] / 1000:5.1f} km {len(seg)} 點：舊 {cnt['old']} 次、新 {cnt['new']} 次 {bad if bad else ''}")
    print("合計", total)


if __name__ == "__main__":
    asyncio.run(main())
