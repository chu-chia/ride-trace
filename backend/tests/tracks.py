"""產生假軌跡的 hypothesis 策略（全部是合成資料，不用 data/ 的真實 GPS）。"""
import math

from hypothesis import strategies as st

LAT0, LON0 = 25.04, 121.56            # 台北附近，緯度影響經度換算
M_PER_DEG_LAT = 110_540
M_PER_DEG_LON = 111_320 * math.cos(math.radians(LAT0))


def offset(lat, lon, north_m, east_m):
    return lat + north_m / M_PER_DEG_LAT, lon + east_m / M_PER_DEG_LON


accs = st.one_of(st.none(), st.floats(min_value=1, max_value=50, allow_nan=False))


@st.composite
def ride(draw, min_size=2, max_size=60):
    """依時間排好、時間戳不重複的軌跡：[(ts, lat, lon, kmh, acc)]。
    每步 1～30 秒、往任意方向 0～300 m，偶爾出現長時間斷訊或瞬移，覆蓋 geo.step 的各個分支。"""
    n = draw(st.integers(min_value=min_size, max_value=max_size))
    ts = draw(st.integers(min_value=1_700_000_000_000, max_value=1_800_000_000_000))
    lat, lon = LAT0, LON0
    pts = []
    for i in range(n):
        if i:
            gap = draw(st.one_of(st.integers(1_000, 30_000), st.just(4_000_000)))   # 偶爾斷訊超過 1 小時
            ts += gap
            dist = draw(st.one_of(st.floats(0, 300), st.just(50_000.0)))            # 偶爾瞬移 50 km
            ang = draw(st.floats(0, 2 * math.pi))
            lat, lon = offset(lat, lon, dist * math.cos(ang), dist * math.sin(ang))
        kmh = draw(st.one_of(st.none(), st.floats(0, 120)))
        pts.append((ts, lat, lon, kmh, draw(accs)))
    return pts
