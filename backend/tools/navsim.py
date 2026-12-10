"""導航偏離模擬：拿真實騎乘的 GPS（含真實雜訊與回報間隔）重播，故意規劃一條「在某個路口要轉、但你實際沒轉」的路線，
比較舊邏輯（150 m＋前端等 10 秒＋冷卻 30 秒、沒有車頭方向）和新邏輯（app/offroute.py）各在什麼時候、怎麼重新規劃。

用法（Mac，docker 要開 redis、valhalla；密碼自動從 .env 讀）：
  cd backend && uv run python -m tools.navsim --trip 62 --uid 1
  cd .. && python3 -m http.server 8757 --bind 127.0.0.1 → http://localhost:8757/backend/tools/navsim_viewer.html

輸出在 data/navsim/（含私人軌跡，data/ 不進版控）。重新規劃的路線是真的打本機 Valhalla 算的；
前端收到偏離到送出重算之間的延遲用 UI_DELAY_S 估（progress 每 1.5 秒推一次＋API 來回）。
"""
import argparse
import asyncio
import json
import math
from pathlib import Path

from app import offroute
from app.db import r
from app.geo import bearing_deg, haversine_m, project_on_route
from app.routes import valhalla_routes

ROOT = Path(__file__).resolve().parents[2]

UI_DELAY_S = 1.5
NEW_COOLDOWN_S = 10
OLD = {"off_m": 150, "after_s": 10, "cooldown_s": 30}
VEHICLE = "scooter"


def offset_point(lat, lon, bearing, dist_m):
    """從 (lat, lon) 往 bearing 方向走 dist_m 公尺。"""
    dy = math.cos(math.radians(bearing)) * dist_m / 110540
    dx = math.sin(math.radians(bearing)) * dist_m / (111320 * math.cos(math.radians(lat)))
    return lat + dy, lon + dx


async def route(points):
    return (await valhalla_routes(points, VEHICLE))[0]


def cum_of(pts):
    out, s = [0.0], 0.0
    for a, b in zip(pts, pts[1:]):
        s += haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
        out.append(s)
    return out


async def make_scenarios(pts, n_want=3):
    """在實際軌跡的 30%～70% 處往左右推 300～500 m 放一個途經點，讓規劃路線在前面某個路口轉走、你實際沒轉。
    只留「前段跟路線重合 ≥ 600 m、之後確實偏離 ≥ 200 m」的情境。"""
    cum = cum_of(pts)
    total = cum[-1]
    start, end = pts[0], pts[-1]
    out = []
    for frac in (0.35, 0.5, 0.65, 0.3, 0.45, 0.6, 0.7):
        i = next(k for k, c in enumerate(cum) if c >= total * frac)
        j = min(len(pts) - 1, i + 3)
        hd = bearing_deg(pts[i]["lat"], pts[i]["lon"], pts[j]["lat"], pts[j]["lon"])
        for side in (90, -90):
            for dist in (350, 500):
                w = offset_point(pts[i]["lat"], pts[i]["lon"], (hd + side) % 360, dist)
                try:
                    rt = await route([{"lat": start["lat"], "lon": start["lon"]},
                                      {"lat": w[0], "lon": w[1], "name": "地圖上的點"},
                                      {"lat": end["lat"], "lon": end["lon"]}])
                except Exception:  # noqa: BLE001  這個點算不出路線就換下一個
                    continue
                # 找軌跡第一次離這條路線 > 120 m 的位置（之前都要貼著路線）
                hint, first_off = None, None
                for k, p in enumerate(pts):
                    _, off, hint = project_on_route(rt["coords"], rt["cum_km"], p["lat"], p["lon"], hint)
                    if off > 120:
                        first_off = k
                        break
                if first_off is None or cum[first_off] < 600:
                    continue
                max_off = max(project_on_route(rt["coords"], rt["cum_km"], p["lat"], p["lon"])[1] for p in pts[first_off:])
                if max_off < 200:
                    continue
                if any(abs(cum[first_off] - s["split_m"]) < 300 for s in out):
                    continue  # 跟已選的情境偏離點太近，換一個
                out.append({"name": f"情境 {len(out) + 1}", "detour": {"lat": w[0], "lon": w[1]}, "route": rt,
                            "split_m": round(cum[first_off])})
                print(f"  {out[-1]['name']}：實際軌跡第 {cum[first_off]:.0f} m 處開始偏離，最遠 {max_off:.0f} m")
                break
            if len(out) >= n_want:
                return out
    return out


async def simulate(pts, team, mode):
    """mode＝old／new。回傳每個點的狀態與事件。"""
    active, active_id, nav_n = team, "team", 0
    hint, st, reached = None, None, None
    off_since, last_reroute, pending = None, -1e9, None
    frames, events = [], []
    t0 = pts[0]["ts"]
    for k, p in enumerate(pts):
        t = (p["ts"] - t0) / 1000
        # 前端送出的重算在這個時間點之後生效
        if pending and t >= pending["at"]:
            active, active_id, hint = pending["route"], pending["id"], None
            events.append({"t": round(pending["at"], 1), "k": k, "kind": "reroute", "id": pending["id"],
                           "coords": active["coords"], "km": active["summary"]["km"], "heading": pending["heading"]})
            pending = None
            if mode == "new":
                st = dict(st or {}, n=0, off=0)
        # 跟 worker 一樣帶上一點的線段與到過最遠的里程（換路線時 hint 歸 None，最遠里程也重算）
        reached = None if hint is None else max(reached or 0.0, km)
        km, off, hint = project_on_route(active["coords"], active["cum_km"], p["lat"], p["lon"], hint, reached)
        tkm, toff, _ = project_on_route(team["coords"], team["cum_km"], p["lat"], p["lon"])
        # 走個人路線時騎回全隊路線（跟 worker 一樣的規則）
        if active_id != "team":
            back = offroute.back_on_team(off, toff, p.get("acc")) if mode == "new" else off > OLD["off_m"] and toff < 60
            if back:
                events.append({"t": round(t, 1), "k": k, "kind": "rejoin"})
                active, active_id, hint = team, "team", None
                km, off, hint = project_on_route(team["coords"], team["cum_km"], p["lat"], p["lon"], None)
        f = {"t": round(t, 1), "lat": p["lat"], "lon": p["lon"], "acc": p.get("acc"), "off": round(off), "route": active_id}
        if mode == "new":
            rh = offroute.route_bearing(active["coords"], active["cum_km"], hint)
            st = offroute.step(st, lat=p["lat"], lon=p["lon"], ts=p["ts"], acc=p.get("acc"), off=off, route_hd=rh, route_key=active_id,
                                remain_m=(active["cum_km"][-1] - km) * 1000)
            f.update(offr=st["off"], lim=st["lim"], why=st["why"], hd=st["hd"], spd=st["spd"])
            if st["off"] and k and frames[-1].get("offr") == 0:
                events.append({"t": round(t, 1), "k": k, "kind": "offroute", "why": st["why"]})
            want = st["off"] and not pending and t - last_reroute >= NEW_COOLDOWN_S
            heading = st["hd"] if st["spd"] >= 1 else None
        else:
            is_off = off > OLD["off_m"]
            f.update(offr=int(is_off), lim=OLD["off_m"])
            if is_off and off_since is None:
                off_since = t
                events.append({"t": round(t, 1), "k": k, "kind": "offroute", "why": "dist"})
            if not is_off:
                off_since = None
            want = is_off and not pending and t - off_since > OLD["after_s"] and t - last_reroute >= OLD["cooldown_s"]
            heading = None  # iPhone Safari 沒有 coords.heading
        frames.append(f)
        if want:
            last_reroute = t
            nav_n += 1
            try:
                rt = await route([{"lat": p["lat"], "lon": p["lon"], **({"heading": heading} if heading is not None else {})},
                                  {"lat": team["coords"][-1][1], "lon": team["coords"][-1][0]}])
            except Exception as e:  # noqa: BLE001
                events.append({"t": round(t, 1), "k": k, "kind": "fail", "msg": str(e)[:80]})
                continue
            pending = {"at": t + UI_DELAY_S, "route": rt, "id": f"nav{nav_n}", "heading": heading}
            events.append({"t": round(t, 1), "k": k, "kind": "request", "heading": heading})
            off_since = None
    return {"frames": frames, "events": events}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trip", default="62")
    ap.add_argument("--uid", default="1")
    ap.add_argument("--n", type=int, default=3)
    a = ap.parse_args()
    raw = await r.xrange(f"track:{a.trip}:{a.uid}")
    pts = []
    for _, f in raw:
        p = {"ts": int(f["ts"]), "lat": float(f["lat"]), "lon": float(f["lon"]),
             "acc": float(f["acc"]) if f.get("acc") else None}
        if pts and haversine_m(pts[-1]["lat"], pts[-1]["lon"], p["lat"], p["lon"]) < 1 and p["ts"] - pts[-1]["ts"] < 60000:
            continue  # 停著不動的重複點
        pts.append(p)
    # 從開始移動的地方算起
    k0 = next(k for k, p in enumerate(pts) if haversine_m(pts[0]["lat"], pts[0]["lon"], p["lat"], p["lon"]) > 50)
    pts = pts[max(0, k0 - 1):]
    print(f"行程 {a.trip}：{len(pts)} 點，{cum_of(pts)[-1] / 1000:.1f} km")
    scen = await make_scenarios(pts, a.n)
    out = {"trip": a.trip, "track": [[p["lon"], p["lat"]] for p in pts], "scenarios": []}
    # 對照組：照當天真正規劃的路線騎，不應該重算
    rid = await r.hget(f"trip:{a.trip}", "route")
    if rid:
        team = await r.json().get(f"route:{rid}")
        res = {m: await simulate(pts, team, m) for m in ("old", "new")}
        sc = {"name": "對照：照原路線騎", "baseline": True, "team": team["coords"], "old": res["old"], "new": res["new"]}
        for m in ("old", "new"):
            sc[m]["summary"] = {"reroutes": sum(e["kind"] == "reroute" for e in res[m]["events"])}
            print(f"  對照 {m}：重算 {sc[m]['summary']['reroutes']} 次（應該是 0）")
        out["scenarios"].append(sc)
    for s in scen:
        res = {m: await simulate(pts, s["route"], m) for m in ("old", "new")}
        # 分岔路口：明顯偏離（> 120 m）之前，最後一個還貼著路線（< 20 m）的點
        rt, cum, hint, offs = s["route"], cum_of(pts), None, []
        for p in pts:
            _, off, hint = project_on_route(rt["coords"], rt["cum_km"], p["lat"], p["lon"], hint)
            offs.append(off)
        k_split = next(k for k, c in enumerate(cum) if c >= s["split_m"])
        k_jct = max(k for k in range(k_split) if offs[k] < 20)
        t_jct = (pts[k_jct]["ts"] - pts[0]["ts"]) / 1000
        sc = {"name": s["name"], "detour": s["detour"], "junction": {"k": k_jct, "t": round(t_jct, 1)},
              "team": rt["coords"], "old": res["old"], "new": res["new"]}
        for m in ("old", "new"):
            ev = res[m]["events"]
            off_e = next((e for e in ev if e["kind"] == "offroute" and e["t"] >= t_jct), None)
            rr_e = next((e for e in ev if e["kind"] == "reroute" and e["t"] >= t_jct), None)
            false_e = [e for e in ev if e["kind"] == "reroute" and e["t"] < t_jct]
            sc[m]["summary"] = {"detect_s": off_e and round(off_e["t"] - t_jct, 1), "reroute_s": rr_e and round(rr_e["t"] - t_jct, 1),
                                "reroute_m": rr_e and round(cum[rr_e["k"]] - cum[k_jct]),
                                "reroutes": sum(e["kind"] == "reroute" for e in ev), "false_before": len(false_e)}
            print(f"  {s['name']} {m}：{sc[m]['summary']}")
        out["scenarios"].append(sc)
    dst = ROOT / "data" / "navsim"
    dst.mkdir(parents=True, exist_ok=True)
    (dst / f"trip{a.trip}.json").write_text(json.dumps(out, ensure_ascii=False))
    print("寫入", dst / f"trip{a.trip}.json")


if __name__ == "__main__":
    asyncio.run(main())
