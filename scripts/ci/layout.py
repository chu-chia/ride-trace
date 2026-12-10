"""畫面類 bug 的取值檢查：無頭 Chrome 開行程頁，量元素的位置與大小（不做像素比對）。
每項檢查對應一個修過的 commit，改版面後跑一次，確認沒有改回去。

前置：api 要開著（臨時環境見最新 handoff「臨時環境」），本機要有 Playwright（python3 -m pip install playwright）。
用法：python3 scripts/ci/layout.py [http://127.0.0.1:8759]
會註冊一個 lay 開頭的測試帳號、建一團進行中的行程；跑完把行程結束。
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8759"
FAILS: list[str] = []


def call(method, path, body=None, token=None):
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.loads(res.read() or b"null")


def check(name, ok, detail=""):
    print(f"  {'OK ' if ok else '失敗'} {name}{'' if ok else f'：{detail}'}")
    if not ok:
        FAILS.append(name)


def overlap(a, b):
    return a and b and a["x"] < b["x"] + b["width"] - 1 and b["x"] < a["x"] + a["width"] - 1 \
        and a["y"] < b["y"] + b["height"] - 1 and b["y"] < a["y"] + a["height"] - 1


RECT = "(s) => { const e = document.querySelector(s); if (!e || !e.offsetParent && getComputedStyle(e).position !== 'fixed') return null; const r = e.getBoundingClientRect(); return r.width && r.height ? {x:r.x,y:r.y,width:r.width,height:r.height} : null; }"
TOAST = "async () => { const m = await import('/assets/common.js'); m.toast('版面檢查', {sub: '這是一則測試提示'}); await new Promise(r => setTimeout(r, 600)); }"


def setup():
    user = f"lay{int(time.time()) % 100000}"
    tok = call("POST", "/api/register", {"username": user, "password": "layout-check-pw"})["token"]
    trip = call("POST", "/api/trips", {"name": "版面檢查用的超長行程名稱：北橫拉拉山上巴陵"}, tok)
    tid = trip.get("id") or trip.get("trip", {}).get("id")
    call("POST", f"/api/trips/{tid}/start", {}, tok)
    now = int(time.time() * 1000)
    for i in range(3):
        call("POST", "/api/track", {"lat": 25.04 + i * 0.0003, "lon": 121.56, "speed": 0.2, "acc": 5, "ts": now - 6000 + i * 2000}, tok)
    return user, tok, tid


def open_trip(pw, tok, tid, w, h, *, mobile, landscape=False, safe=None):
    b = pw.chromium.launch()
    ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2, is_mobile=mobile, has_touch=mobile)
    ctx.add_cookies([{"name": "qiji_session", "value": tok, "url": BASE}])
    page = ctx.new_page()
    if safe:
        cdp = ctx.new_cdp_session(page)
        cdp.send("Emulation.setSafeAreaInsetsOverride", {"insets": safe})
    page.goto(f"{BASE}/trip?id={tid}", wait_until="domcontentloaded")
    page.wait_for_function("() => document.querySelector('#quickTeam')?.textContent !== '載入中'", timeout=20000)
    page.wait_for_timeout(1200)
    return b, page


def main():
    _, tok, tid = setup()
    with sync_playwright() as pw:
        print("手機直向 390×844")
        b, page = open_trip(pw, tok, tid, 390, 844, mobile=True)
        for small in (False, True):
            page.evaluate("(s) => document.querySelector('#panel').classList.toggle('small', s)", small)
            page.wait_for_timeout(700)
            r = page.evaluate(RECT, "#panel")
            check(f"抽屜{'收合' if small else '展開'}時和畫面一樣寬（354c869）", r and abs(r["width"] - 390) <= 1, r)
        page.evaluate(TOAST)
        t = page.evaluate(RECT, ".toasts .toast")
        for sel, label in (("#rtop", "頂部標題列"), (".tools", "右側工具列")):
            o = page.evaluate(RECT, sel)
            check(f"提示不蓋{label}（41de317）", t and not overlap(t, o), {"toast": t, sel: o})
        b.close()

        print("手機橫向 844×390（左側動態島 47px、底部橫條 21px）")
        b, page = open_trip(pw, tok, tid, 844, 390, mobile=True, landscape=True,
                            safe={"top": 0, "left": 47, "right": 47, "bottom": 21})
        r = page.evaluate(RECT, "#panel")
        check("側欄讓開左側安全區（1cc5597）", r and r["x"] >= 47, r)
        sub = page.evaluate("() => { const e = document.querySelector('#tOnline')?.parentElement; return e && {sw: e.scrollWidth, cw: e.clientWidth, tight: e.classList.contains('tight'), text: e.textContent}; }")
        check("行程標題副標不截字（放不下就只留 2/3，63067be）", sub and sub["sw"] <= sub["cw"] + 1, sub)
        b.close()

        print("電腦 1440×900")
        b, page = open_trip(pw, tok, tid, 1440, 900, mobile=False)
        page.evaluate(TOAST)
        t, p = page.evaluate(RECT, ".toasts .toast"), page.evaluate(RECT, "#panel")
        check("提示不壓在側欄上（5e62edc）", t and p and t["x"] >= p["x"] + p["width"], {"toast": t, "panel": p})
        if t and p:
            mid = (p["x"] + p["width"] + 1440) / 2
            check("提示在地圖區置中（5e62edc）", abs(t["x"] + t["width"] / 2 - mid) <= 40, {"center": t["x"] + t["width"] / 2, "want": mid})
        b.close()

    call("POST", f"/api/trips/{tid}/end", {}, tok)
    if FAILS:
        sys.exit(f"{len(FAILS)} 項失敗：" + "、".join(FAILS))
    print("全部通過")


if __name__ == "__main__":
    main()
