"""geo.py：里程規則（geo.step）、迷霧格子、路線投影。"""
import math

import pytest
from hypothesis import given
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


@given(st.lists(st.tuples(st.floats(-3000, 3000), st.floats(-3000, 3000)), min_size=2, max_size=30), st.data())
def test_站在路線頂點上_離路線不超過30公尺(pts_m, data):
    """沒有 hint 時會在「最近距離 +30 m」內取路線最前面的一段（ced9c30），所以回報的距離最多比真正最近多 30 m；
    有 hint 時取最近的，站在頂點上就是 0。"""
    coords, cum = route(pts_m)
    k = data.draw(st.integers(0, len(coords) - 1))
    lon, lat = coords[k]
    _, off, _ = geo.project_on_route(coords, cum, lat, lon)
    assert off <= 30 + 0.01
    _, off, _ = geo.project_on_route(coords, cum, lat, lon, hint=max(0, k - 1))
    assert off < 0.01


def test_來回同一條路_沒有上次位置時取去程():
    """ced9c30：先往北 2 km 再折回，站在 1 km 處、沒有 hint，進度要是去程的 1 km，不是回程的 3 km。"""
    coords, cum = route([(0, 0), (2000, 0), (0, 0.5)])
    lat, lon = offset(LAT0, LON0, 1000, 0)
    km, off, i = geo.project_on_route(coords, cum, lat, lon)
    assert i == 0
    assert km == pytest.approx(1.0, abs=0.01)
    assert off < 1


@pytest.mark.xfail(strict=True, reason="反例（12-09 找到，待修）：有 hint 時仍取全域最近，回程上 GPS 偏 2 m 就跳回去程，進度差 2 km")
def test_來回同一條路_有上次位置時跟著上次的路段():
    """上一點已經在回程（segment 1），這一點 GPS 往西偏 2 m：應該還在回程 3 km 處。"""
    coords, cum = route([(0, 0), (2000, 0), (0, 0.5)])
    lat, lon = offset(LAT0, LON0, 1000, -2)
    km, _, i = geo.project_on_route(coords, cum, lat, lon, hint=1)
    assert i == 1
    assert km == pytest.approx(3.0, abs=0.01)
