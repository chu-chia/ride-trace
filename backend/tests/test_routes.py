"""routes.py：polyline 解碼、道路名稱、路權檢查、Google Maps 連結、路線組裝；trips.py：同團撞色。"""
import pytest
from hypothesis import given
from hypothesis import strategies as st

from app import routes as R
from app.auth import PALETTE
from app.trips import dedupe_colors


def encode_polyline6(coords):
    """測試用的編碼器（Valhalla 的 polyline6 規格）。coords: [[lon, lat]]，精度 1e-6。"""
    out, plat, plon = [], 0, 0
    for lon, lat in coords:
        ilat, ilon = round(lat * 1e6), round(lon * 1e6)
        for d in (ilat - plat, ilon - plon):
            v = ~(d << 1) if d < 0 else d << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        plat, plon = ilat, ilon
    return "".join(out)


lonlat = st.tuples(st.integers(-180_000_000, 180_000_000), st.integers(-90_000_000, 90_000_000))


@given(st.lists(lonlat, max_size=50))
def test_polyline6解碼還原座標(pts):
    coords = [[lo / 1e6, la / 1e6] for lo, la in pts]
    assert R.decode_polyline6(encode_polyline6(coords)) == coords


# ---- 道路名稱（c31e8b3） ----

@pytest.mark.parametrize("n,names,hw,expect", [
    ("3", ["3"], False, "台3"), ("7甲", ["7甲"], False, "台7甲"), ("99", ["99"], False, "台99"),
    ("106", ["106"], False, "縣道106"), ("199乙", ["199乙"], False, "縣道199乙"), ("200", ["200"], False, "200"),
    ("1", ["1", "中山高速公路"], False, "國道1"), ("3甲", ["3甲"], True, "國道3甲"),
    ("中正路", ["中正路"], False, "中正路"), ("1234", ["1234"], False, "1234"),
])
def test_道路編號補台線縣道國道(n, names, hw, expect):
    assert R.road_name(n, names, hw) == expect


# ---- 路權（4d06c24） ----

E = lambda rc, name, km: {"road_class": rc, "names": [name], "length": km}


def test_機車不能走國道也不能走快速道路():
    edges = [E("motorway", "1", 2.0), E("trunk", "64", 1.5), E("trunk", "64", 0.5)]
    assert R.violations(edges, "scooter") == ["國道1（2.0 km）", "快速道路 台64（2.0 km）"]


def test_重機可以走快速道路_國道只有3甲例外():
    edges = [E("motorway", "3甲", 4.0), E("motorway", "3", 1.0), E("trunk", "64", 3.0)]
    assert R.violations(edges, "heavy") == ["國道3（1.0 km）"]


def test_汽車沒有限制_太短的路段不算():
    assert R.violations([E("motorway", "1", 9.0)], "car") == []
    assert R.violations([E("trunk", "64", 0.04)], "scooter") == []


# ---- Google Maps 連結 ----

def test_地名去掉後面的郵遞區號地址():
    url = ("https://www.google.com/maps/dir/台北車站+100台北市中正區/淡水老街+251新北市淡水區中正路/"
           "data=!4m2!4m1!2m2!1d121.517!2d25.047!2m2!1d121.44!2d25.17")
    assert R.parse_gmaps(url) == [{"lat": 25.047, "lon": 121.517, "name": "台北車站"},
                                  {"lat": 25.17, "lon": 121.44, "name": "淡水老街"}]


def test_我的位置沒有座標_略過():
    url = "https://www.google.com/maps/dir//淡水老街/data=!4m2!4m1!1m0!2m2!1d121.44!2d25.17"
    assert R.parse_gmaps(url) == [{"lat": 25.17, "lon": 121.44, "name": "淡水老街"}]


def test_api1格式只認座標():
    url = ("https://www.google.com/maps/dir/?api=1&origin=25.04,121.51&destination=25.17,121.44"
           "&waypoints=25.1,121.5|台北101")
    assert R.parse_gmaps(url) == [{"lat": 25.04, "lon": 121.51, "name": ""}, {"lat": 25.1, "lon": 121.5, "name": ""},
                                  {"lat": 25.17, "lon": 121.44, "name": ""}]


# ---- 組路線 ----

@st.composite
def valhalla_trip(draw):
    """合成的 Valhalla 回應：1～3 段，每段 2～40 個點，轉彎點落在形狀範圍內。"""
    legs, lon, lat = [], 121.5, 25.0
    streets = st.sampled_from(["", "中正路", "3", "106", "環河快速道路", "1"])
    for _ in range(draw(st.integers(1, 3))):
        n = draw(st.integers(2, 40))
        shape = [[lon, lat]]
        for _ in range(n - 1):
            lon += draw(st.floats(-0.01, 0.01))
            lat += draw(st.floats(-0.01, 0.01))
            shape.append([lon, lat])
        idxs = sorted(set([0, n - 1] + draw(st.lists(st.integers(0, n - 1), max_size=5))))
        mans = [{"type": draw(st.integers(1, 38)), "begin_shape_index": i, "length": draw(st.floats(0, 20)),
                 "street_names": [s] if (s := draw(streets)) else []} for i in idxs]
        legs.append({"shape": encode_polyline6([[round(a, 6), round(b, 6)] for a, b in shape]), "maneuvers": mans})
    return {"legs": legs, "summary": {"length": 1.0, "time": 600}}


@given(valhalla_trip())
def test_組路線_累積里程遞增_轉彎點對得上抽稀後的座標(trip):
    out = R.build_route(trip, [], "car", {})
    coords, cum = out["coords"], out["cum_km"]
    assert len(coords) == len(cum)
    assert cum[0] == 0.0
    assert all(a <= b for a, b in zip(cum, cum[1:]))
    for m in out["maneuvers"]:
        assert 0 <= m["i"] < len(coords)
        assert m["km"] == pytest.approx(cum[m["i"]], abs=1e-3)


@given(valhalla_trip())
def test_路線摘要不會是空的破折號_有路名就列出來(trip):
    """eef12aa：短程沒有超過 8 km 的路時，改列最長的兩條，不顯示「經 —」。"""
    out = R.build_route(trip, [], "car", {})
    has_name = any(m["street"] for m in out["maneuvers"])
    assert (out["via"] != "") is has_name
    parts = out["via"].split(" → ") if out["via"] else []
    assert len(parts) == len(set(parts)) <= 5


def test_組路線_沒辦法檢查路權時提醒自己確認():
    trip = {"legs": [{"shape": encode_polyline6([[121.5, 25.0], [121.51, 25.01]]),
                      "maneuvers": [{"type": 1, "begin_shape_index": 0, "length": 1.5, "street_names": ["中正路"]}]}],
            "summary": {"length": 1.5, "time": 300}}
    assert R.build_route(trip, None, "scooter", {})["warnings"] == ["（這條路線無法自動檢查路權，請自行確認沒有國道或快速道路）"]
    assert R.build_route(trip, None, "car", {})["warnings"] == []


# ---- 同團撞色（4a42809 UX-09） ----

@given(st.lists(st.sampled_from(PALETTE), min_size=1, max_size=len(PALETTE) // 2))
def test_同團撞色_人數不超過色盤一半時大家顏色都不一樣(colors):
    members = [{"uid": str(i), "color": c} for i, c in enumerate(colors)]
    dedupe_colors(members)
    assert len({m["color"] for m in members}) == len(members)
    seen = set()
    for m, orig in zip(members, colors):
        if orig in seen:                      # 後來的人才換色，原色留在 own_color
            assert m["own_color"] == orig and m["color"] != orig
        else:                                 # 第一個用這個顏色的人保留原色
            assert m["color"] == orig and "own_color" not in m
        seen.add(orig)


@given(st.lists(st.sampled_from(PALETTE), min_size=1, max_size=30))
def test_同團撞色_只換顏色不換人_新顏色都在色盤裡(colors):
    members = [{"uid": str(i), "color": c} for i, c in enumerate(colors)]
    dedupe_colors(members)
    assert [m["uid"] for m in members] == [str(i) for i in range(len(colors))]
    assert all(m["color"] in PALETTE for m in members)


# ---- worker 的進度投影（12-09：來回路線不跳段、換路線重新起算） ----

def test_worker進度_沿來回路線騎不跳段_換路線重新起算(fake_redis, monkeypatch):
    import asyncio

    from app import worker
    from app.db import K
    from tests.test_geo import route
    from tests.tracks import LAT0, LON0, offset

    coords, cum = route([(0, 0), (1000, 0), (0, 1)])       # 往北 1 km 再折回
    current = {"rid": "r1"}

    async def fake_route(tid):
        return current["rid"], coords, cum, 0

    async def none(*a, **kw):
        return None

    monkeypatch.setattr(worker, "load_route", fake_route)
    monkeypatch.setattr(worker, "load_navroute", none)
    monkeypatch.setattr(worker.events, "publish", none)
    monkeypatch.setattr(worker.events, "emit", none)
    worker.LAST_IDX.clear()

    def ride(along_m, east_m, k):
        lat, lon = offset(LAT0, LON0, along_m, east_m)
        f = {"lat": lat, "lon": lon, "ts": 1_700_000_000_000 + k * 2_500, "acc": 5}
        asyncio.run(worker.check_progress("t1", "u1", f))
        return float(asyncio.run(fake_redis.hget(K.progress("t1"), "u1")))

    kms = [ride(s if s <= 1000 else 2000 - s, (-2, 2)[k % 2], k) for k, s in enumerate(range(0, 2001, 20))]
    peak = 0.0
    for km in kms:
        assert km >= peak - 0.032
        peak = max(peak, km)
    assert kms[50] == pytest.approx(cum[1], abs=0.005)        # 折返點
    assert kms[75] == pytest.approx((cum[1] + cum[2]) / 2, abs=0.01)   # 回程中點（GPS 左右飄 2 m）

    current["rid"] = "r2"                                     # 換了路線：最遠里程不能沿用，回到 500 m 處要算去程
    assert ride(500, 0, 999) == pytest.approx(cum[1] / 2, abs=0.005)
