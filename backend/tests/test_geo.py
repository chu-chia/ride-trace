"""geo.py：里程規則（geo.step）、迷霧格子、路線投影。"""
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import geo
from tests.tracks import LAT0, LON0, accs, offset, ride


def total(pts):
    anchor, km, mv = None, 0.0, 0.0
    for ts, lat, lon, _, acc in pts:
        d, m, anchor = geo.step(anchor, (ts, lat, lon), acc)
        km, mv = km + d, mv + m
    return km, mv, anchor


@given(ride())
def test_里程與移動時間不為負_移動時間不超過總時間(pts):
    km, mv, _ = total(pts)
    assert km >= 0
    assert 0 <= mv <= (pts[-1][0] - pts[0][0]) / 1000


@given(ride())
def test_每一步移動時間只出現在有算里程的步驟(pts):
    anchor = None
    for ts, lat, lon, _, acc in pts:
        d, m, anchor = geo.step(anchor, (ts, lat, lon), acc)
        if m > 0:
            assert d > 0


# 93b21fa：停車時 GPS 漂移不灌里程
@given(st.floats(5, 50), st.lists(st.tuples(st.floats(0, 1), st.floats(0, 2 * math.pi)), min_size=2, max_size=80))
def test_停著時漂移在精度一半內_里程為零(acc, jitter):
    pts = []
    for i, (r, ang) in enumerate(jitter):
        lat, lon = offset(LAT0, LON0, r * acc / 2 * math.cos(ang), r * acc / 2 * math.sin(ang))
        pts.append((1_700_000_000_000 + i * 5_000, lat, lon, None, acc))
    km, mv, _ = total(pts)
    assert km == 0.0
    assert mv == 0.0


# geo.step 註解：位移不到門檻時錨點不動，慢速前進累積到門檻再一起算，不會被吃掉
@given(st.integers(5, 400), st.floats(0.3, 2.9))
def test_慢速前進每步小於門檻也不會被吃掉(n, step_m):
    pts = [(1_700_000_000_000 + i * 1_000, *offset(LAT0, LON0, i * step_m, 0), None, None) for i in range(n)]
    km, _, anchor = total(pts)
    straight = geo.haversine_m(LAT0, LON0, anchor[1], anchor[2])
    assert km == pytest.approx(straight, abs=1e-6)
    last = pts[-1]
    assert geo.haversine_m(anchor[1], anchor[2], last[1], last[2]) < geo.MIN_MOVE_M


def test_瞬移的那一步不算里程_並從瞬移後重新起算():
    a = (1_700_000_000_000, LAT0, LON0)
    far = (a[0] + 10_000, *offset(LAT0, LON0, 5_000, 0))          # 10 秒 5 km＝1800 km/h
    assert geo.step(a, far) == (0.0, 0.0, far)


def test_斷訊超過一小時那一步不算里程():
    a = (1_700_000_000_000, LAT0, LON0)
    b = (a[0] + 3_601_000, *offset(LAT0, LON0, 100, 0))
    assert geo.step(a, b) == (0.0, 0.0, b)


def test_同一時間或倒退的點_錨點不動():
    a = (1_700_000_000_000, LAT0, LON0)
    b = (a[0], *offset(LAT0, LON0, 100, 0))
    assert geo.step(a, b) == (0.0, 0.0, a)


@given(accs.filter(lambda a: a is not None))
def test_最小位移門檻夾在3到50公尺(acc):
    assert geo.MIN_MOVE_M <= geo.min_move_m(acc) <= geo.MAX_ACC_M


@pytest.mark.parametrize("acc,expect", [(None, 3), ("", 3), ("abc", 3), (0, 3), (-5, 3), (10, 10), (999, 50)])
def test_最小位移門檻_各種輸入(acc, expect):
    assert geo.min_move_m(acc) == expect


@pytest.mark.parametrize("acc,expect", [(None, False), ("", False), ("x", False), (50, False), (50.1, True), ("80", True)])
def test_精度太差判斷(acc, expect):
    assert geo.is_rough(acc) is expect


@given(ride(max_size=2), st.booleans())
def test_迷霧格子一定包含目前位置(pts, first):
    (t1, la1, lo1, *_), (t2, la2, lo2, *_) = pts
    prev = None if first else (t1, la1, lo1)
    cells = geo.segment_cells(prev, (t2, la2, lo2))
    assert geo.cell_of(la2, lo2) in cells
    if first:
        assert cells == {geo.cell_of(la2, lo2)}


def test_迷霧格子沿路補點不斷線():
    """往北騎 1 km、10 秒一點：經過的每一格都要點亮（80 m 補一格，格子約 166 m）。"""
    a = (1_700_000_000_000, LAT0, LON0)
    b = (a[0] + 60_000, *offset(LAT0, LON0, 1_000, 0))
    rows = {int(c.split(":")[0]) for c in geo.segment_cells(a, b)}
    assert rows == set(range(min(rows), max(rows) + 1))
    assert geo.cell_of(LAT0, LON0).split(":")[0] == str(min(rows))


@pytest.mark.parametrize("hour,bucket", [(3, "night"), (4, "dawn"), (7, "dawn"), (8, "day"), (16, "day"),
                                         (17, "dusk"), (19, "dusk"), (20, "night"), (0, "night")])
def test_時段分類用台灣時間(hour, bucket):
    from datetime import datetime

    ts = int(datetime(2026, 12, 9, hour, 30, tzinfo=geo.TPE).timestamp() * 1000)
    assert geo.bucket_of(ts) == bucket
    assert geo.day_key(ts) == "20261209"


# ---- 路線投影 ----

def route(points_m):
    """以公尺座標 (north, east) 建路線，回傳 coords [[lon, lat]] 與累積 km。"""
    coords, cum = [], [0.0]
    for n, e in points_m:
        lat, lon = offset(LAT0, LON0, n, e)
        coords.append([lon, lat])
    for (lo1, la1), (lo2, la2) in zip(coords, coords[1:]):
        cum.append(cum[-1] + geo.haversine_m(la1, lo1, la2, lo2) / 1000)
    return coords, cum


@given(st.lists(st.tuples(st.floats(-3000, 3000), st.floats(-3000, 3000)), min_size=2, max_size=30),
       st.floats(-4000, 4000), st.floats(-4000, 4000), st.one_of(st.none(), st.integers(0, 40)))
def test_投影結果在路線範圍內(pts_m, n, e, hint):
    coords, cum = route(pts_m)
    lat, lon = offset(LAT0, LON0, n, e)
    km, off, i = geo.project_on_route(coords, cum, lat, lon, hint)
    assert 0 <= i < len(coords) - 1
    assert cum[i] - 1e-9 <= km <= cum[i + 1] + 1e-9
    assert off >= 0


def brute_min_m(coords, lat, lon):
    """到整條路線的最短距離（和 project_on_route 一樣用局部平面近似）。"""
    kx, ky = 111320 * math.cos(math.radians(lat)), 110540
    best = float("inf")
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        ax, ay, bx, by = (x1 - lon) * kx, (y1 - lat) * ky, (x2 - lon) * kx, (y2 - lat) * ky
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


@given(st.lists(st.tuples(st.floats(-3000, 3000), st.floats(-3000, 3000)), min_size=2, max_size=30),
       st.floats(-4000, 4000), st.floats(-4000, 4000), st.floats(0, 30))
def test_離路線距離就是到整條路線的最短距離_不受挑哪一段影響(pts_m, n, e, reached):
    """12-09：沒有 hint（取最前面一段）或有 hint（取里程接得上的一段）時，距離都要是真正最近的，
    不然偏離判斷會多算最多 30 m。"""
    coords, cum = route(pts_m)
    lat, lon = offset(LAT0, LON0, n, e)
    expect = brute_min_m(coords, lat, lon)
    assert geo.project_on_route(coords, cum, lat, lon)[1] == pytest.approx(expect, abs=1e-6)
    assert geo.project_on_route(coords, cum, lat, lon, 0, reached)[1] == pytest.approx(expect, abs=1e-6)


def test_來回同一條路_沒有上次位置時取去程():
    """ced9c30：先往北 2 km 再折回，站在 1 km 處、沒有 hint，進度要是去程的 1 km，不是回程的 3 km。"""
    coords, cum = route([(0, 0), (2000, 0), (0, 0.5)])
    lat, lon = offset(LAT0, LON0, 1000, 0)
    km, off, i = geo.project_on_route(coords, cum, lat, lon)
    assert i == 0
    assert km == pytest.approx(1.0, abs=0.01)
    assert off < 1


@pytest.mark.parametrize("east", [-2, 0, 2])
def test_來回同一條路_上一點在回程_GPS往哪邊飄都留在回程(east):
    """12-09 反例：原本有 hint 時仍取全域最近，回程上 GPS 往西偏 2 m 就跳回去程，進度從 3 km 變 1 km。"""
    coords, cum = route([(0, 0), (2000, 0), (0, 0.5)])
    lat, lon = offset(LAT0, LON0, 1000, east)
    km, _, i = geo.project_on_route(coords, cum, lat, lon, hint=1, reached_km=cum[1] + 0.98)
    assert i == 1
    assert km == pytest.approx((cum[1] + cum[2]) / 2, abs=0.005)   # 回程的中點


@settings(max_examples=60)
@given(out_m=st.floats(500, 3000), step_m=st.floats(5, 60), noise=st.lists(st.floats(-8, 8), min_size=400, max_size=400),
       gap=st.floats(0, 3))
def test_沿著來回路線騎_進度一路往前不會跳段(out_m, step_m, noise, gap):
    """去程、回程是同一條路（相隔 gap 公尺），每一點 GPS 左右飄 8 m 內：
    照 worker 的方式帶上一點的線段與里程，進度只會往前（折返點最多先退 BACK_KM），最後停在路線終點附近。"""
    coords, cum = route([(0, 0), (out_m / 2, 0), (out_m, 0), (out_m / 2, gap), (0, gap)])
    total = cum[-1]
    hint = pkm = None
    s, k, kms = 0.0, 0, []
    while s <= total * 1000:
        along = s if s <= out_m else 2 * out_m - s
        lat, lon = offset(LAT0, LON0, along, noise[k % len(noise)])
        km, _, hint = geo.project_on_route(coords, cum, lat, lon, hint, pkm)
        pkm = max(km, pkm or 0.0)          # 跟 worker 一樣記到過最遠的里程
        kms.append(km)
        s += step_m
        k += 1
    peak = 0.0
    for km in kms:
        assert km >= peak - geo.BACK_KM - 0.002
        peak = max(peak, km)
    assert kms[-1] >= total - (step_m + 30) / 1000


@given(st.lists(st.tuples(st.floats(-3000, 3000), st.floats(-3000, 3000)), min_size=2, max_size=30), st.data())
def test_站在路線頂點上_離路線趨近零(pts_m, data):
    coords, cum = route(pts_m)
    k = data.draw(st.integers(0, len(coords) - 1))
    lon, lat = coords[k]
    assert geo.project_on_route(coords, cum, lat, lon)[1] < 0.01
    assert geo.project_on_route(coords, cum, lat, lon, max(0, k - 1), cum[k])[1] < 0.01


# ---- 效能改寫：結果要和原本的寫法一樣 ----

@settings(max_examples=500, deadline=None)
@given(st.integers(0, 4_102_444_800_000))   # 1970～2100 年
def test_local_hour_等於datetime算的台北小時(ts):
    from app.geo import local_dt, local_hour
    assert local_hour(ts) == local_dt(ts).hour


MIDNIGHT_TPE = 1_767_196_800_000   # 2026-01-01 00:00 台北


@pytest.mark.parametrize("ms,want", [
    (3 * 3600_000 + 3599_999, "night"), (4 * 3600_000, "dawn"), (8 * 3600_000 - 1, "dawn"), (8 * 3600_000, "day"),
    (17 * 3600_000, "dusk"), (20 * 3600_000 - 1, "dusk"), (20 * 3600_000, "night"), (0, "night"),
])
def test_bucket_of_時段邊界(ms, want):
    from app.geo import bucket_of, local_dt
    assert local_dt(MIDNIGHT_TPE).hour == 0
    assert bucket_of(MIDNIGHT_TPE + ms) == want


@settings(max_examples=300, deadline=None)
@given(st.floats(21.5, 26.5), st.floats(119.5, 122.5), st.floats(-0.03, 0.03), st.floats(-0.03, 0.03))
def test_approx_m_台灣範圍3公里內和haversine差不到千分之一(lat, lon, dlat, dlon):
    """畫線切段（3 km、250 km/h 門檻）用平面近似，誤差要小到不會改變切段結果。"""
    from app.geo import approx_m, haversine_m
    h = haversine_m(lat, lon, lat + dlat, lon + dlon)
    assert abs(approx_m(lat, lon, lat + dlat, lon + dlon) - h) <= max(0.01, h * 0.001)
