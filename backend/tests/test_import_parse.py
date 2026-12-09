"""import_parse.py：足跡匯入解析。任何輸入都只能回傳結果或丟 ImportError_（訊息給使用者看）；
其他例外在 ZIP 裡會讓整包匯入失敗（parse_any 只略過 ImportError_／ParseError 的子檔）。"""
import io
import json
import math
import zipfile

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.import_parse import ImportError_, _ts, parse_any


def check(res):
    pts = res["points"]
    assert pts == sorted(pts)
    for ts, lat, lon, ele in pts:
        assert isinstance(ts, int)
        assert -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0)
        assert not math.isnan(ele)


def parse_ok(name, data):
    try:
        res = parse_any(name, data)
    except ImportError_:
        return None
    check(res)
    return res


# 隨機的 JSON：故意塞各格式會讀的 key，型別亂給
KEYS = ["locations", "timelineObjects", "semanticSegments", "rawSignals", "timelinePath", "point", "time", "startTime",
        "endTime", "latitudeE7", "longitudeE7", "latLng", "LatLng", "timestamp", "timestampMs", "accuracy", "position",
        "visit", "topCandidate", "placeLocation", "activity", "start", "end", "activitySegment", "placeVisit",
        "duration", "startTimestamp", "location", "simplifiedRawPath", "points", "altitude", "altitudeMeters",
        "accuracyMeters", "durationMinutesOffsetFromStartTime"]
scalars = st.one_of(st.none(), st.booleans(), st.integers(-10**14, 10**14), st.floats(allow_nan=False),
                    st.sampled_from(["", "geo:25.03,121.56", "25.0°, 121.5°", "2026-12-09T01:02:03Z", "1700000000",
                                     "abc", "²", "９９"]))
json_val = st.recursive(scalars, lambda c: st.one_of(st.lists(c, max_size=4),
                                                     st.dictionaries(st.sampled_from(KEYS), c, max_size=5)),
                        max_leaves=25)


@pytest.mark.xfail(strict=True, reason="反例（12-09 找到，待修）：{'locations': True}、{'timelineObjects': [None]} 等結構會丟 "
                                       "TypeError／AttributeError，ZIP 裡一個這樣的子檔就讓整包匯入失敗")
@settings(max_examples=400, suppress_health_check=[HealthCheck.too_slow])
@given(st.one_of(st.dictionaries(st.sampled_from(KEYS), json_val, max_size=4), st.lists(json_val, max_size=4)))
def test_任意JSON只會回結果或看不懂的錯誤(obj):
    parse_ok("x.json", json.dumps(obj).encode())


@settings(max_examples=200)
@given(st.binary(max_size=300), st.sampled_from(["a.gpx", "a.kml", "a.json", "a.zip", "a.txt"]))
def test_任意位元組只會回結果或看不懂的錯誤(data, name):
    parse_ok(name, data)


@settings(max_examples=150)
@given(st.lists(st.tuples(st.floats(-100, 100), st.floats(-200, 200),
                          st.one_of(st.just("2026-12-09T01:02:03Z"), st.just(""), st.text(max_size=8)),
                          st.one_of(st.none(), st.floats(allow_nan=True), st.text(max_size=4))), max_size=10))
def test_任意GPX軌跡點(pts):
    body = "".join(f'<trkpt lat="{la}" lon="{lo}"><time>{t}</time>' + (f"<ele>{e}</ele>" if e is not None else "")
                   + "</trkpt>" for la, lo, t, e in pts)
    gpx = f'<?xml version="1.0"?><gpx><trk><trkseg>{body}</trkseg></trk></gpx>'.encode()
    parse_ok("a.gpx", gpx)


def test_ZIP裡一個子檔看不懂_其他照樣匯入():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("settings.json", '{"foo": 1}')
        z.writestr("Records.json", json.dumps({"locations": [
            {"latitudeE7": 250330000, "longitudeE7": 1215654000, "timestamp": "2026-12-09T01:02:03Z"}]}))
    res = parse_any("takeout.zip", buf.getvalue())
    assert res["points"] == [(1796778123000, 25.033, 121.5654, 0.0)]
    assert res["files"] == 1


def test_Records_精度差於200公尺的點不要():
    obj = {"locations": [{"latitudeE7": 250000000, "longitudeE7": 1215000000, "timestamp": "1700000000000", "accuracy": 201},
                         {"latitudeE7": 250000000, "longitudeE7": 1215000000, "timestamp": "1700000000000", "accuracy": 200}]}
    assert parse_any("r.json", json.dumps(obj).encode())["points"] == [(1_700_000_000_000, 25.0, 121.5, 0.0)]


@pytest.mark.parametrize("raw,expect", [
    ("1700000000", 1_700_000_000_000), ("1700000000000", 1_700_000_000_000), (1700000000, 1_700_000_000_000),
    ("2026-12-09T09:02:03+08:00", 1_796_778_123_000), ("2026-12-09T01:02:03", 1_796_778_123_000),
    ("", None), (None, None), ("昨天", None),
])
def test_時間戳格式(raw, expect):
    assert _ts(raw) == expect
