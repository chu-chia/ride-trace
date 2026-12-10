"""offroute.py：偏離路線判斷（184c47d）。用合成的直線路線與騎乘點餵 step()，和 worker 線上呼叫的方式一樣。"""
import math

from hypothesis import given
from hypothesis import strategies as st

from app import offroute as o
from tests.tracks import LAT0, LON0, offset

ROUTE_HD = 0.0   # 路線一律正北


def feed(points, *, remain_m=5_000, route_key="team:1", prev=None):
    """points: [(ts, north_m, east_m, acc)]，路線是 east=0 的正北直線，off＝|east|。回傳每一步的狀態。"""
    st_, out = prev, []
    for ts, n, e, acc in points:
        lat, lon = offset(LAT0, LON0, n, e)
        st_ = o.step(st_, lat=lat, lon=lon, ts=ts, acc=acc, off=abs(e), route_hd=ROUTE_HD,
                     route_key=route_key, remain_m=remain_m)
        out.append(st_)
    return out


@given(st.one_of(st.none(), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=5), st.integers()))
def test_門檻永遠夾在40到100公尺(acc):
    assert o.OFF_MIN_M <= o.threshold(acc) <= o.OFF_MAX_M


def test_門檻_沒有精度資料用60公尺():
    assert [o.threshold(x) for x in (None, "", "abc", 0, -3)] == [60, 60, 60, 60, 60]
    assert [o.threshold(x) for x in (5, 20, 30, 80)] == [40, 40, 60, 100]


@given(st.floats(-1e4, 1e4), st.floats(-1e4, 1e4))
def test_角度差介於0到180且對稱(a, b):
    d = o.angle_diff(a, b)
    assert 0 <= d <= 180
    assert d == o.angle_diff(b, a)


@given(speed=st.floats(3, 25), interval=st.integers(1_000, 5_000), acc=st.floats(3, 30),
       noise=st.lists(st.floats(-15, 15), min_size=10, max_size=80))
def test_照路線騎_GPS飄15公尺內_不會判偏離(speed, interval, acc, noise):
    """12-03 交接的誤判測試：照路線騎新舊邏輯都要 0 次重算。"""
    pts = [(1_700_000_000_000 + i * interval, i * speed * interval / 1000, e, acc) for i, e in enumerate(noise)]
    assert all(s["off"] == 0 for s in feed(pts))


@given(speed=st.floats(4, 25), interval=st.integers(1_000, 5_000), acc=st.floats(3, 30),
       before=st.integers(3, 20), turn=st.floats(70, 110))
def test_轉錯路口_離路線兩倍門檻前一定判偏離(speed, interval, acc, before, turn):
    """184c47d：轉錯路口要馬上抓到。先照路線騎一段，再往右偏 turn 度直直騎走：
    離路線超過 2 倍門檻的那一點（STRONG_RATIO）一定已經是偏離。"""
    step_m = speed * interval / 1000
    pts, n, e = [], 0.0, 0.0
    for i in range(before + 200):
        if i < before:
            n += step_m
        else:
            n += step_m * math.cos(math.radians(turn))
            e += step_m * math.sin(math.radians(turn))
        pts.append((1_700_000_000_000 + i * interval, n, e, acc))
    states = feed(pts)
    lim = o.threshold(acc)
    first_far = next(i for i, (_, _, e_, _) in enumerate(pts) if e_ >= lim * o.STRONG_RATIO)
    assert states[first_far]["off"] == 1
    assert all(s["off"] == 0 for s in states[:before])


@given(st.lists(st.tuples(st.floats(-500, 500), st.floats(-500, 500)), min_size=2, max_size=40),
       st.floats(0, o.ARRIVE_M))
def test_快到終點150公尺內_不會開始偏離(moves, remain):
    pts = [(1_700_000_000_000 + i * 3_000, n, e, 10) for i, (n, e) in enumerate(moves)]
    assert all(s["off"] == 0 for s in feed(pts, remain_m=remain))


@given(st.lists(st.floats(0, 500), min_size=2, max_size=40), st.floats(1, 30))
def test_停在原地_不管離路線多遠都不會開始偏離(offs, acc):
    """牽車、停紅燈、在停車場：沒有移動方向（hd=None）就不判斷。同一個位置、只有 off 在變。"""
    st_ = None
    for i, off in enumerate(offs):
        st_ = o.step(st_, lat=LAT0, lon=LON0, ts=1_700_000_000_000 + i * 3_000, acc=acc, off=off,
                     route_hd=ROUTE_HD, route_key="k", remain_m=5_000)
        assert st_["off"] == 0


@given(st.floats(1, 30), st.floats(0, 1))
def test_已偏離_離路線還在門檻一半以上就維持偏離(acc, frac):
    """遲滯：回到門檻一半以內才算回到路線，避免在門檻附近一直跳。"""
    lim = o.threshold(acc)
    prev = {"rk": "k", "off": 1, "n": 0, "joined": 1}
    off = lim * o.BACK_RATIO + frac * 400
    st_ = o.step(prev, lat=LAT0, lon=LON0, ts=1_700_000_000_000, acc=acc, off=off, route_hd=ROUTE_HD,
                 route_key="k", remain_m=5_000)
    assert st_["off"] == 1


def test_已偏離_回到門檻一半以內就解除():
    prev = {"rk": "k", "off": 1, "n": 0, "joined": 1}
    st_ = o.step(prev, lat=LAT0, lon=LON0, ts=1_700_000_000_000, acc=10, off=19, route_hd=ROUTE_HD,
                 route_key="k", remain_m=5_000)
    assert (st_["off"], st_["n"]) == (0, 0)


def test_換路線_偏離狀態與計數歸零():
    prev = {"rk": "team:1", "off": 1, "n": 5, "joined": 1, "poff": 300}
    st_ = o.step(prev, lat=LAT0, lon=LON0, ts=1_700_000_000_000, acc=10, off=300, route_hd=ROUTE_HD,
                 route_key="nav:2", remain_m=5_000)
    assert (st_["rk"], st_["off"], st_["n"], st_["joined"]) == ("nav:2", 0, 0, 0)


@given(speed=st.floats(4, 25), acc=st.floats(3, 30), start=st.floats(31, o.PREJOIN_M))
def test_剛出發還沒騎上路線_200公尺內往路線騎不判偏離(speed, acc, start):
    """12-03 踩過的坑：從巷子、停車場騎出來時離路線 50～120 m，還沒騎上路線前不能判偏離。
    從路線東邊 start 公尺處平行路線往北騎（沒有接近也沒有遠離），一直沒騎上路線。"""
    pts = [(1_700_000_000_000 + i * 2_500, i * speed * 2.5, start, acc) for i in range(40)]
    assert all(s["off"] == 0 for s in feed(pts))


def test_移動方向在斷訊30秒後作廢():
    a = o.step(None, lat=LAT0, lon=LON0, ts=0, acc=10, off=0, route_hd=0, route_key="k", remain_m=5_000)
    lat, lon = offset(LAT0, LON0, 50, 0)
    b = o.step(a, lat=lat, lon=lon, ts=5_000, acc=10, off=0, route_hd=0, route_key="k", remain_m=5_000)
    assert (b["hd"], round(b["spd"])) == (0.0, 10)   # 5 秒 50 m＝10 m/s（offset 的換算和 haversine 差 0.2%）
    lat, lon = offset(LAT0, LON0, 100, 0)
    c = o.step(b, lat=lat, lon=lon, ts=5_000 + 31_000, acc=10, off=0, route_hd=0, route_key="k", remain_m=5_000)
    assert (c["hd"], c["spd"]) == (None, 0.0)
