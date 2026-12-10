"""importer.py：匯入合併重建。用 fakeredis 跑真的 run_job（解析 → merge → derive → write_tmp → swap_in），不用 docker。"""
import asyncio
import time

from hypothesis import given, settings
from hypothesis import strategies as st

from app import importer as imp
from app import ingest as ing
from app.db import K
from tests.conftest import FAKE, reset

UID = "u1"


class _Bytes:
    """conftest 把所有連線都換成 decode_responses=True 的 FAKE；原始檔要用 bytes 讀。"""

    async def get(self, key):
        v = await FAKE.get(key)
        return None if v is None else v.encode()


imp.rb = _Bytes()


def gpx(pts):
    rows = "".join(
        f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}"><time>{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts / 1000))}</time></trkpt>'
        for ts, lat, lon in pts)
    return f'<?xml version="1.0"?><gpx version="1.1"><trk><trkseg>{rows}</trkseg></trk></gpx>'


def run_import(pts, job="j1"):
    async def go():
        await FAKE.set(imp.fkey(job), gpx(pts))
        await FAKE.hset(imp.jkey(job), mapping={"status": "queued", "name": "a.gpx", "uid": UID})
        await imp.run_job(job, UID)
        return await FAKE.hgetall(imp.jkey(job))
    return asyncio.run(go())


def fog_state():
    keys = sorted(k for k in asyncio.run(FAKE.keys(f"fog:{UID}:*")) if not k.endswith(":all"))
    parts = {k: asyncio.run(FAKE.smembers(k)) for k in keys}
    return parts, asyncio.run(FAKE.smembers(f"fog:{UID}:all"))


def now_ms():
    return int(time.time() * 1000)


walk = st.lists(st.tuples(st.integers(1_000, 7_200_000), st.floats(-0.01, 0.01), st.floats(-0.01, 0.01)),
                min_size=1, max_size=25)


def to_points(start, steps):
    t, lat, lon, out = start, 25.04, 121.56, []
    for gap, dlat, dlon in steps:
        t += gap
        lat, lon = lat + dlat, lon + dlon
        out.append((t // 1000 * 1000, lat, lon))
    return out


@settings(max_examples=40, deadline=None)
@given(live=walk, old=walk)
def test_匯入後迷霧總表等於各日各時段格子的聯集(live, old):
    """先即時回報一段，再匯入一段時間交錯的舊軌跡：重建後 fog:{uid}:all 仍等於各分表聯集，
    而且分表沒有殘留重建前的 key（swap_in 要把沒用到的舊分表刪掉）。"""
    reset()
    base = now_ms() - 22 * 3600_000
    for ts, lat, lon in to_points(base, live):
        if ts < now_ms():
            asyncio.run(ing.ingest(UID, ing.Fix(ts=ts, lat=lat, lon=lon)))
    st_ = run_import(to_points(base - 3600_000, old))
    assert st_["status"] == "done", st_
    parts, total = fog_state()
    union = set().union(*parts.values()) if parts else set()
    assert total == union
    # 分表等於用合併後全部點重算的結果（不多不少）
    pts, _ = asyncio.run(imp.read_existing(UID))
    want = {K.fog(UID, d, b): cells for (d, b), cells in imp.derive(pts)["fog"].items() if cells}
    assert parts == want
    assert not asyncio.run(FAKE.keys("imp:*"))   # 暫存 key 都清掉


def test_重複匯入同一份檔案_迷霧與足跡不變():
    reset()
    pts = to_points(now_ms() - 10 * 3600_000, [(5_000, 0.001, 0.001)] * 20)
    assert run_import(pts, "j1")["status"] == "done"
    before = fog_state(), asyncio.run(FAKE.xlen(K.footprint(UID)))
    ver = asyncio.run(FAKE.get(K.fp_ver(UID)))
    st_ = run_import(pts, "j2")
    assert st_["status"] == "done"
    assert st_["added"] == "0"
    assert st_["dup"] == "20"
    assert (fog_state(), asyncio.run(FAKE.xlen(K.footprint(UID)))) == before
    assert asyncio.run(FAKE.get(K.fp_ver(UID))) == ver   # 沒有新點就不換、不讓快取失效
