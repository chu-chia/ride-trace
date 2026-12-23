"""畫面類 bug 的取值檢查：無頭 Chrome 開行程頁，量元素的位置與大小（不做像素比對）。
每項檢查對應一個修過的 commit，改版面後跑一次，確認沒有改回去。

前置：api 要開著（臨時環境見最新 handoff「臨時環境」），本機要有 Playwright（python3 -m pip install playwright）。
用法：python3 scripts/ci/layout.py [http://127.0.0.1:8759] [trip|race]   第二個參數只跑一半（可以兩半同時跑），不給就全跑
沒有 Playwright 內建的瀏覽器時，用 CHROME_CHANNEL=chrome 改用電腦上的 Chrome
會註冊一個 lay 開頭的測試帳號、建一團進行中的行程；跑完把行程結束。
"""
import bisect
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8759"
PART = sys.argv[2] if len(sys.argv) > 2 else ""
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
    user = f"lay{os.getpid()}_{int(time.time()) % 100000}"  # 帶行程編號：trip、race 兩組可以同時跑
    tok = call("POST", "/api/register", {"username": user, "password": "layout-check-pw"})["token"]
    trip = call("POST", "/api/trips", {"name": "版面檢查用的超長行程名稱：北橫拉拉山上巴陵"}, tok)
    tid = trip.get("id") or trip.get("trip", {}).get("id")
    call("POST", f"/api/trips/{tid}/start", {}, tok)
    now = int(time.time() * 1000)
    for i in range(3):
        call("POST", "/api/track", {"lat": 25.04 + i * 0.0003, "lon": 121.56, "speed": 0.2, "acc": 5, "ts": now - 6000 + i * 2000}, tok)
    return user, tok, tid


def setup_race(tok):
    """競速行程（同時出發、還沒起跑）。需要本機 Valhalla 算路線，沒開就回 None 跳過"""
    tid = call("POST", "/api/trips", {"name": "[測試] 競速版面", "kind": "race"}, tok)["id"]
    try:
        call("PUT", f"/api/trips/{tid}/route", {"vehicle": "scooter", "points": [
            {"lat": 25.1180, "lon": 121.5353, "name": "起"}, {"lat": 25.1395, "lon": 121.5995, "name": "終"}]}, tok)
    except OSError as e:
        print(f"  略過競速版面：算不出路線（{e}）")
        return None
    call("PUT", f"/api/trips/{tid}/race", {"mode": "race", "penalty_s": 10, "marks": [
        {"name": "", "km": 0.3}, {"name": "", "km": 1.0}, {"name": "", "km": 2.0}]}, tok)
    return tid


def setup_replay(tok):
    """騎完一場計時賽（時間往後寫，伺服器收 5 分鐘內的，不用真的等）。需要 Valhalla 和 worker，缺了就回 None 跳過"""
    tid = setup_race(tok)
    if not tid:
        return None
    call("PUT", f"/api/trips/{tid}/race", {"mode": "tt", "marks": [{"name": "", "km": 0.3}, {"name": "", "km": 1.0}, {"name": "", "km": 2.0}]}, tok)
    call("POST", f"/api/trips/{tid}/start", {}, tok)
    r = call("GET", f"/api/trips/{tid}/route", token=tok)
    cum, base, pts = r["cum_km"], int(time.time() * 1000), []
    for s in range(150):   # 每秒 15 公尺，從 0.2 公里騎到 2.4 公里
        km = 0.2 + s * 0.015
        i = max(1, bisect.bisect_left(cum, km))
        f = (km - cum[i - 1]) / ((cum[i] - cum[i - 1]) or 1)
        (x0, y0), (x1, y1) = r["coords"][i - 1][:2], r["coords"][i][:2]
        pts.append({"lat": y0 + (y1 - y0) * f, "lon": x0 + (x1 - x0) * f, "speed": 15, "acc": 5, "ts": base + s * 1000})
    call("POST", "/api/track/batch", {"points": pts}, tok)
    for _ in range(40):
        rows = call("GET", f"/api/trips/{tid}/race", token=tok)["rows"]
        if rows[0]["state"] == "FIN":
            call("POST", f"/api/trips/{tid}/finish", {}, tok)
            return tid
        time.sleep(0.5)
    print("  略過回放排名塔：20 秒內沒有算出成績（worker 沒開？）")
    call("POST", f"/api/trips/{tid}/finish", {}, tok)
    return None


def open_trip(pw, tok, tid, w, h, *, mobile, landscape=False, safe=None, path="/trip"):
    b = pw.chromium.launch(channel=os.getenv("CHROME_CHANNEL") or None)
    ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2, is_mobile=mobile, has_touch=mobile)
    ctx.add_cookies([{"name": "qiji_session", "value": tok, "url": BASE}])
    page = ctx.new_page()
    if safe:
        cdp = ctx.new_cdp_session(page)
        cdp.send("Emulation.setSafeAreaInsetsOverride", {"insets": safe})
    page.goto(f"{BASE}{path}?id={tid}", wait_until="domcontentloaded")
    page.wait_for_function("() => document.querySelector('#qPlan') || document.querySelector('#tower .r-row') ? true : document.querySelector('#quickTeam') ? document.querySelector('#quickTeam').textContent !== '載入中' : !['load', undefined].includes(document.body.dataset.view)", timeout=20000)
    page.wait_for_timeout(1200)
    return b, page


def check_race(pw, tok, tid):
    """競速頁與導航上的比賽資訊：不溢出、互不遮住、能切傾斜、拖地圖會暫離"""
    wide = "() => document.documentElement.scrollWidth - innerWidth"
    for w, h, mobile in ((390, 844, True), (844, 390, True), (1440, 900, False)):
        print(f"競速頁 {w}×{h}")
        b, page = open_trip(pw, tok, tid, w, h, mobile=mobile, path="/race")
        check("設定畫面沒有橫向溢出", page.evaluate("() => document.body.dataset.view") == "setup" and page.evaluate(wide) <= 0, page.evaluate(wide))
        b.close()
    call("POST", f"/api/trips/{tid}/start", {}, tok)
    b, page = open_trip(pw, tok, tid, 1440, 900, mobile=False, path="/race")
    page.wait_for_timeout(1500)
    before = page.evaluate("() => Math.round(qijiRacePage.map.getPitch())")
    page.evaluate("() => document.querySelector('#bTilt').click()")
    page.wait_for_timeout(1200)
    page.wait_for_function("() => !qijiRacePage.map.isMoving()", timeout=8000)   # 機器忙的時候動畫會超過 1.2 秒
    after = page.evaluate("() => Math.round(qijiRacePage.map.getPitch())")
    state = page.evaluate("() => ({view: document.body.dataset.view, lost: qijiRacePage.map.painter.context.gl.isContextLost()})")
    check("傾斜鈕能切換平面和傾斜", (before == 0) != (after == 0), {"before": before, "after": after, **state})
    page.mouse.move(720, 450)
    page.mouse.down()
    page.mouse.move(560, 520, steps=6)
    page.mouse.up()
    page.wait_for_timeout(300)
    check("拖地圖後暫離跟拍", page.evaluate("() => !!qijiRacePage.cam.away"))
    b.close()
    for w, h in ((390, 844), (844, 390)):
        print(f"導航中的競速資訊 {w}×{h}")
        b, page = open_trip(pw, tok, tid, w, h, mobile=True, path="/nav")
        page.wait_for_selector("#rhTop", state="visible", timeout=10000)
        page.wait_for_timeout(1500)
        box = {s: page.evaluate(RECT, s) for s in ("#nvTurn", "#rhTop", "#rhMini", ".tools", "#nvSheet")}
        for a, c in (("#nvTurn", "#rhTop"), ("#rhTop", "#rhMini"), ("#rhTop", ".tools"), ("#rhMini", ".tools"), ("#rhMini", "#nvSheet")):
            check(f"{a} 和 {c} 不重疊", not overlap(box[a], box[c]), {a: box[a], c: box[c]})
        check("沒有橫向溢出", page.evaluate(wide) <= 0, page.evaluate(wide))
        b.close()


def check_replay(pw, tok, tid):
    """競速行程的回放：排名塔不壓到別的東西，播到最後等於正式成績，WebGL 被系統收回再還回來還能繼續播"""
    key = "(k) => document.querySelector('#scrub').dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true}))"
    first = "() => { const r = document.querySelector('#tower .r-row'); return [r.querySelector('.pos').textContent, r.querySelector('.gap').textContent]; }"
    total = call("GET", f"/api/trips/{tid}/race", token=tok)["rows"][0]["total"]
    want = f"{(total + 50) // 60000}:{(total + 50) // 100 % 600 / 10:04.1f}"
    for w, h, mobile in ((390, 844, True), (844, 390, True), (1440, 900, False)):
        print(f"競速回放 {w}×{h}")
        b, page = open_trip(pw, tok, tid, w, h, mobile=mobile, path="/replay")
        box = {s: page.evaluate(RECT, s) for s in ("#tower", "#rtop", ".tools", "#panel", "#pbar")}
        hit = [s for s in box if s != "#tower" and overlap(box["#tower"], box[s])]
        check("排名塔看得到，不壓到其他東西", box["#tower"] and not hit, box)
        over = page.evaluate("() => document.documentElement.scrollWidth - innerWidth")
        check("沒有橫向溢出", over <= 0, over)
        got = page.evaluate(first)
        check("一打開停在起跑前，不先顯示名次", got == ["–", ""], got)
        page.evaluate(key, "End")
        page.wait_for_timeout(300)
        got = page.evaluate(first)
        check("播到最後等於正式成績", got == ["1", want], {"got": got, "want": want})
        if w == 1440:
            page.evaluate(key, "Home")
            page.evaluate("() => { window._gl = qijiMap.painter.context.gl.getExtension('WEBGL_lose_context'); _gl.loseContext(); document.querySelector('#play').click(); }")
            page.wait_for_timeout(1500)
            page.evaluate("() => _gl.restoreContext()")
            page.wait_for_timeout(1500)
            a = page.evaluate("() => parseFloat(document.querySelector('#knob').style.left)")
            page.wait_for_timeout(1000)
            z = page.evaluate("() => [parseFloat(document.querySelector('#knob').style.left), !!qijiMap.getLayer('rp-seg')]")
            check("WebGL 被收回再恢復，播放繼續、軌跡還在", z[0] > a and z[1], {"before": a, "after": z})
        b.close()


def check_home(pw, tok):
    """首頁：三種開團方式並排，競速的取名表單和按鈕打開就看得到，標籤的字不被列表樣式蓋掉"""
    for w, h, mobile in ((390, 844, True), (320, 640, True), (1440, 900, False)):
        print(f"首頁 {w}×{h}")
        b, page = open_trip(pw, tok, "", w, h, mobile=mobile, path="/")
        page.wait_for_selector(".live.race")
        tops = page.evaluate("() => ['#qPlan', '#qNow', '#qRace'].map((s) => Math.round(document.querySelector(s).getBoundingClientRect().top))")
        check("建立行程、臨時開團、競速在同一列", len(set(tops)) == 1, tops)
        over = page.evaluate("() => document.documentElement.scrollWidth - innerWidth")
        check("沒有橫向溢出", over <= 0, over)
        color = page.evaluate("() => getComputedStyle(document.querySelector('#trips .stg.race')).color")
        check("競速標籤是白字", color == "rgb(255, 255, 255)", color)
        page.evaluate("() => document.querySelector('#qRace').click()")
        page.wait_for_timeout(900)
        r = page.evaluate(RECT, "#planGo")
        check("取名後的按鈕在畫面內", r and r["y"] >= 0 and r["y"] + r["height"] <= h, r)
        b.close()


def main():
    _, tok, tid = setup()
    if PART != "race":
        check_trip(tok, tid)
    call("POST", f"/api/trips/{tid}/end", {}, tok)
    rid = setup_race(tok) if PART != "trip" else None
    if rid:
        with sync_playwright() as pw:
            check_home(pw, tok)
            check_race(pw, tok, rid)
        call("POST", f"/api/trips/{rid}/end", {}, tok)
        done = setup_replay(tok)
        if done:
            with sync_playwright() as pw:
                check_replay(pw, tok, done)
    if FAILS:
        sys.exit(f"{len(FAILS)} 項失敗：" + "、".join(FAILS))
    print("全部通過")


def check_trip(tok, tid):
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


if __name__ == "__main__":
    main()
