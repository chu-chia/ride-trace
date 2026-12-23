"""產生報告網頁展示用的足跡資料（report/demo-data/footprint.json）：**全部是合成的**，不是任何人的紀錄。

repo 是公開的，展示資料不能放任何人的位置紀錄。
作法：虛構一位以臺中車站為起點的騎士，路線用本機 Valhalla 在公開地標（車站、風景區）之間算出來，
再用固定亂數種子排出一年的騎乘日，照後端各 API 的格式算出格子、熱力圖、鄉鎮、統計。每次產生的結果都一樣。
鄉鎮界線是公開資料，沿用檔案裡原本的那一份。

用法（repo 根目錄；Valhalla 要開著：docker compose up -d valhalla）：
    python3 scripts/pages/make_fake_footprint.py && python3 scripts/pages/check_demo_data.py
"""
from __future__ import annotations

import json
import math
import random
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "report" / "demo-data" / "footprint.json"
VALHALLA = "http://127.0.0.1:8752/route"
TPE = timezone(timedelta(hours=8))
CELL = 0.0015            # 跟 backend/app/geo.py 一樣
STEP_M = 150             # 每 150 m 一個點，跟平均車速下的回報間隔差不多
FIRST, LAST = date(2025, 12, 1), date(2026, 11, 28)
BASE = (24.1369, 120.6850)   # 臺中車站

# 公開地標（lat, lon）
CITY = [(24.1787, 120.6466), (24.1818, 120.6046), (24.1574, 120.6660), (24.1120, 120.6160), (24.2541, 120.7237),
        (24.1830, 120.7330), (24.1235, 120.6756), (24.0995, 120.6780), (24.1266, 120.7185), (24.2370, 120.5577)]
HALF_DAY = [(24.3120, 120.5497), (24.0566, 120.4346), (24.0817, 120.5385), (23.8655, 120.9110), (23.9650, 120.9680),
            (24.2586, 120.8278), (23.8263, 120.7850), (24.4206, 120.7738)]
# 長途：(出發日, [每一天的途經點])。ia＝忽略通行管制（南橫埡口在 OSM 標成管制）
TOURS = [
    (date(2025, 12, 20), [[BASE, (23.9650, 120.9680), (24.1370, 121.2760), (24.1580, 121.6220)], [(24.1580, 121.6220), (23.9930, 121.6010), (23.4970, 121.3770), (23.1250, 121.2190), (22.7930, 121.1230)],
                         [(22.7930, 121.1230), (22.3650, 120.9010), (22.0020, 120.7450), (22.3680, 120.5940), (22.6390, 120.3020)], [(22.6390, 120.3020), (22.9970, 120.2130), (23.4790, 120.4410), (23.7120, 120.5410), BASE]]),
    (date(2026, 2, 14), [[BASE, (24.5700, 120.8220), (24.8018, 120.9717), (24.9890, 121.3140), (25.0478, 121.5170)], [(25.0478, 121.5170), (25.1680, 121.4430), (25.2900, 121.5660), (25.1310, 121.7390)],
                         [(25.1310, 121.7390), (25.0160, 121.9450), (24.8590, 121.8230), (24.7540, 121.7580), (24.5950, 121.8510)], [(24.5950, 121.8510), (24.3000, 121.7550), (23.9930, 121.6010)],
                         [(23.9930, 121.6010), (23.4870, 121.5080), (23.0990, 121.3790), (22.7930, 121.1230)], [(22.7930, 121.1230), (22.3650, 120.9010), (22.1910, 120.8900), (21.9460, 120.7980), (22.0020, 120.7450)],
                         [(22.0020, 120.7450), (22.3680, 120.5940), (22.4650, 120.4490), (22.6390, 120.3020), (22.9970, 120.1600)], [(22.9970, 120.1600), (23.2680, 120.1240), (23.5700, 120.3000), (24.0566, 120.4346), BASE]]),
    (date(2026, 3, 21), [[BASE, (23.7120, 120.5410), (23.4790, 120.4410), (23.5100, 120.8050)], [(23.5100, 120.8050), (23.4870, 120.8840), (23.8110, 120.8530), BASE]]),
    (date(2026, 4, 18), [[BASE, (24.2586, 120.8278), (24.4220, 120.8650), (24.6900, 121.0600), (24.7940, 121.1770), (24.8830, 121.2870)], [(24.8830, 121.2870), (24.6500, 121.4720), (24.6390, 121.5020), (24.7540, 121.7580)],
                         [(24.7540, 121.7580), (24.8590, 121.8230), (24.9370, 121.7110), (24.9677, 121.5410), (25.0478, 121.5170)], [(25.0478, 121.5170), (24.9890, 121.3140), (24.8018, 120.9717), (24.6860, 120.8790), (24.3500, 120.6300), BASE]]),
    (date(2026, 6, 13), [[BASE, (23.4790, 120.4410), (23.0830, 120.5880)], ("ia", [(23.0830, 120.5880), (23.2516, 120.9880), (23.1720, 121.0440), (23.1000, 121.2200)]), [(23.1000, 121.2200), (23.3360, 121.3120), (23.7440, 121.4470), (23.9930, 121.6010)],
                         [(23.9930, 121.6010), (24.1580, 121.6220), (24.1810, 121.3110), (23.9650, 120.9680), BASE]]),
    (date(2026, 9, 26), [[BASE, (23.7120, 120.5410), (22.9970, 120.2130), (22.6820, 120.4860)], [(22.6820, 120.4860), (22.7450, 120.7320), (22.6820, 120.4860), (22.8870, 120.4830), (23.0830, 120.5880)], [(23.0830, 120.5880), (23.1330, 120.4200), (23.4430, 120.6040), (23.6000, 120.6800), BASE]]),
    (date(2026, 10, 24), [[BASE, (24.3500, 120.6300), (24.8200, 120.9250), (25.0650, 121.1100), (25.1680, 121.4430)], [(25.1680, 121.4430), (25.1660, 121.5480), (25.2230, 121.6390), (25.1090, 121.8450), (25.0478, 121.5170)], [(25.0478, 121.5170), (24.9330, 121.3700), (24.8830, 121.2870), (24.5700, 120.8220), BASE]]),
]


def hav_m(a, b) -> float:
    p = math.radians
    h = math.sin(p(b[0] - a[0]) / 2) ** 2 + math.cos(p(a[0])) * math.cos(p(b[0])) * math.sin(p(b[1] - a[1]) / 2) ** 2
    return 12_742_000 * math.asin(math.sqrt(h))


def decode(s: str) -> list[tuple[float, float]]:
    """Valhalla polyline6 → [(lat, lon), …]"""
    out, i, cur = [], 0, [0, 0]
    while i < len(s):
        for k in (0, 1):
            shift = val = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                val |= (b & 31) << shift
                shift += 5
                if b < 32:
                    break
            cur[k] += ~(val >> 1) if val & 1 else val >> 1
        out.append((cur[0] / 1e6, cur[1] / 1e6))
    return out


def route(via, ignore_access=False) -> list[tuple[float, float]]:
    opt = {"use_highways": 0, "use_tolls": 0, "use_ferry": 0, **({"ignore_access": True} if ignore_access else {})}
    body = {"locations": [{"lat": a, "lon": b, "type": "through" if 0 < i < len(via) - 1 else "break", "radius": 60} for i, (a, b) in enumerate(via)],
            "costing": "motorcycle", "costing_options": {"motorcycle": opt}, "directions_type": "none"}
    req = urllib.request.Request(VALHALLA, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as res:
        legs = json.load(res)["trip"]["legs"]
    return [p for leg in legs for p in decode(leg["shape"])]


def sample(line) -> list[tuple[float, float]]:
    out, left = [line[0]], STEP_M
    for a, b in zip(line, line[1:]):
        d = hav_m(a, b)
        at = left
        while at <= d:
            out.append((a[0] + (b[0] - a[0]) * at / d, a[1] + (b[1] - a[1]) * at / d))
            at += STEP_M
        left = at - d
    return out


def simplify(line, tol=12.0) -> list[tuple[float, float]]:
    """Douglas–Peucker（公尺，平面近似）：檔案小一點，線形看不出差別"""
    k = math.cos(math.radians(line[0][0])) * 111_320
    pts = [(lon * k, lat * 110_570) for lat, lon in line]
    keep, stack = {0, len(line) - 1}, [(0, len(line) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = pts[a], pts[b]
        dx, dy = bx - ax, by - ay
        n = dx * dx + dy * dy
        best, at = tol, None
        for i in range(a + 1, b):
            x, y = pts[i]
            t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / n)) if n else 0
            d = math.hypot(ax + t * dx - x, ay + t * dy - y)
            if d > best:
                best, at = d, i
        if at:
            keep.add(at)
            stack += [(a, at), (at, b)]
    return [line[i] for i in sorted(keep)]


def town_finder(features):
    shapes = []
    for f in features:
        g = f["geometry"]
        for poly in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
            shapes.append((min(xs), min(ys), max(xs), max(ys), poly, f["properties"]["id"]))

    def find(lat, lon):
        for x0, y0, x1, y1, poly, tid in shapes:
            if not (x0 <= lon <= x1 and y0 <= lat <= y1):
                continue
            inside = False
            for ring in poly:
                for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                    if (ay > lat) != (by > lat) and lon < (bx - ax) * (lat - ay) / (by - ay) + ax:
                        inside = not inside
            if inside:
                return tid
        return None
    return find


def main():
    geo = json.loads(OUT.read_text(encoding="utf-8"))["http"]["GET /api/towns/geo"]
    rand = random.Random(20261201)
    cache: dict = {}

    def ride(via, ia=False):
        key = (tuple(via), ia)
        if key not in cache:
            line = route(via, ia)
            pts = sample(line)
            cache[key] = (line, pts, sum(hav_m(a, b) for a, b in zip(line, line[1:])) / 1000)
        return cache[key]

    # 排一年的騎乘日：長途照表，其他週末跑半日，平日市區
    plan: dict[date, list] = {}
    for start, legs in TOURS:
        for i, leg in enumerate(legs):
            ia, via = (True, leg[1]) if leg[0] == "ia" else (False, leg)
            plan[start + timedelta(days=i)] = [ride(via, ia)]
    for n in range((LAST - FIRST).days + 1):
        d = FIRST + timedelta(days=n)
        if d in plan or (d not in (FIRST, LAST) and rand.random() > (0.6 if d.weekday() >= 5 else 0.42)):
            continue
        to = rand.choice(HALF_DAY if d.weekday() >= 5 else CITY)
        plan[d] = [ride([BASE, to]), ride([to, BASE])]

    heat: Counter = Counter()
    first_seen: dict = {}
    days, points = {}, 0
    for d in sorted(plan):
        ts = int(datetime(d.year, d.month, d.day, 14, tzinfo=TPE).timestamp() * 1000)
        for _, pts, _ in plan[d]:
            points += len(pts)
            for lat, lon in pts:
                c = (int(lat // CELL), int(lon // CELL))
                heat[c] += 1
                first_seen.setdefault(c, ts)
        days[d.strftime("%Y%m%d")] = round(sum(r[2] for r in plan[d]), 2)

    find = town_finder(geo["body"]["features"])
    center = lambda c: ((c[0] + 0.5) * CELL, (c[1] + 0.5) * CELL)  # noqa: E731
    town = {c: find(*center(c)) for c in heat}
    names = {f["properties"]["id"]: (f["properties"]["name"], f["properties"]["county"]) for f in geo["body"]["features"]}
    lit: dict[str, int] = {}
    for c, ts in first_seen.items():
        if town[c]:
            lit[town[c]] = min(ts, lit.get(town[c], ts))
    counties: dict[str, dict] = {}
    for tid, (name, county) in names.items():
        b = counties.setdefault(county, {"county": county, "lit": 0, "total": 0, "towns": []})
        b["total"] += 1
        if tid in lit:
            b["lit"] += 1
            b["towns"].append(name)

    ranked = sorted(heat.items(), key=lambda x: (-x[1], x[0]))
    per_town: Counter = Counter()
    for c, n in ranked[:400]:
        if town[c]:
            per_town[town[c]] += n
    months: Counter = Counter()
    for k, km in days.items():
        months[k[:6]] += km
    side = CELL * 111.32
    flat = [v for c in sorted(heat) for v in c]
    total = round(sum(days.values()), 1)
    t0 = int(datetime(2026, 12, 1, 12, tzinfo=TPE).timestamp() * 1000)
    midnight = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    span = f"from={FIRST}&to={LAST}&buckets=dawn,day,dusk,night"
    lines = [[[round(lon, 5), round(lat, 5)] for lat, lon in simplify(line)] for line, _, _ in cache.values()]
    pace = [("primary_rural", "省道等主要道路（郊區）", .34, 52.0), ("secondary_urban", "縣道等次要道路（市區）", .22, 34.0), ("primary_urban", "省道等主要道路（市區）", .18, 38.0),
            ("primary_rural_curvy", "省道等主要道路（郊區・彎路）", .14, 41.0), ("secondary_rural", "縣道等次要道路（郊區）", .12, 46.0)]
    body = {
        "GET /api/footprint/imports": {"imports": []},
        "GET /api/me": {"uid": "139", "username": "demo_wei", "nickname": "嘉瑋", "color": "#5ac8fa", "active_trip": None},
        "GET /api/me/towns": {"total": len(names), "lit": len(lit), "ids": sorted(lit),
                              "counties": sorted(counties.values(), key=lambda b: (-b["lit"] / b["total"], b["county"])),
                              "recent": [{"id": i, "name": names[i][0], "county": names[i][1], "ts": ts} for i, ts in sorted(lit.items(), key=lambda x: (-x[1], x[0]))[:8]]},
        "GET /api/footprint/summary": {"days": days, "points": points, "cells_all": len(heat), "first_ts": midnight(FIRST), "last_ts": midnight(LAST), "cell_deg": CELL},
        "GET /api/footprint/cells/all": {"cells": flat, "count": len(heat), "cell_deg": CELL},
        f"GET /api/footprint/lines?{span}": {"type": "Feature", "properties": {"points": points, "stride": 1}, "geometry": {"type": "MultiLineString", "coordinates": lines}},
        f"GET /api/footprint/cells?{span}": {"cells": flat, "count": len(heat), "area_km2": round(sum(side * side * math.cos(math.radians(center(c)[0])) for c in heat), 1),
                                             "km": total, "days": len(days), "cell_deg": CELL, "buckets": ["dawn", "day", "dusk", "night"]},
        "GET /api/me/heat?limit=35000": {"cells": [[round(center(c)[1], 5), round(center(c)[0], 5), n] for c, n in ranked[:35000]], "total_cells": len(heat)},
        "GET /api/me/stats": {"total_km": total, "days": len(days), "trips": len(TOURS), "months": [{"month": m, "km": round(v, 1)} for m, v in sorted(months.items())],
                              "places": [{"id": i, "name": names[i][0], "county": names[i][1], "points": n} for i, n in per_town.most_common(8)], "now": t0},
        "GET /api/me/pace": {"overall": {"km": total, "kmh": round(1 / sum(s / v for _, _, s, v in pace), 1)},
                             "rows": [{"cat": c, "name": n, "km": round(total * s, 1), "kmh": v} for c, n, s, v in pace]},
    }
    http = {k: {"status": 200, "body": v} for k, v in body.items()}
    http["GET /api/towns/geo"] = geo
    OUT.write_text(json.dumps({"synthetic": True, "t0": t0, "http": http}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"寫入 {OUT.name}（{OUT.stat().st_size / 1e6:.1f} MB）：{len(days)} 天、{total} km、{points} 點、{len(heat)} 格、{len(lit)}／{len(names)} 鄉鎮")


if __name__ == "__main__":
    main()
