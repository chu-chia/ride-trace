// 競速模式樣稿（M0）：假資料模擬引擎＋共用地圖／格式化／樣稿控制列。不接後端，只給使用者看畫面用。
// 賽道：北宜公路（route.json），起點線 1.5 km、S1 9.5、S2 17.5、終點 25.5 km
import { createMap } from '/assets/mapbase.js';

export const Q = new URLSearchParams(location.search);
export const MODE = Q.get('mode') === 'tt' ? 'tt' : 'race';   // race＝同時出發、tt＝計時賽
export const MULT = Math.max(1, Math.min(120, Number(Q.get('x')) || 20));   // 模擬時間倍速

// 北宜公路完整線形（本機 Valhalla 算的公開道路資料，tools 產生方式見 route.json 旁的說明；登入頁那份抽稀過，彎道會變鋸齒）
const ROUTE = (await fetch('/assets/race-mock/route.json').then((r) => r.json())).coords;
const toRad = (d) => d * Math.PI / 180;
function hav(a, b) {
  const dLat = toRad(b[1] - a[1]), dLon = toRad(b[0] - a[0]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a[1])) * Math.cos(toRad(b[1])) * Math.sin(dLon / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h));
}
const CUM = [0];
for (let i = 1; i < ROUTE.length; i++) CUM.push(CUM[i - 1] + hav(ROUTE[i - 1], ROUTE[i]));

// 設定頁放的點用網址帶過來（?marks=1.5,9.5,25.5&pen=5）；沒帶或格式不對就用預設
export const MAX_MARKS = 7;   // 起點＋終點＋最多 5 個計時點
export function parseMarks(text, totalKm) {
  const km = String(text || '').split(',').map(Number);
  const ok = km.length >= 2 && km.length <= MAX_MARKS && km.every((v, i) => Number.isFinite(v) && v >= 0 && v <= totalKm && (i === 0 || v > km[i - 1]));
  return (ok ? km : [1.5, 9.5, 17.5, 25.5]).map((v, i, a) => (i === 0 ? { id: 'start', name: '起點線', km: v }
    : i === a.length - 1 ? { id: 'finish', name: '終點線', km: v } : { id: `s${i}`, name: `S${i}`, km: v }));
}
export const MARKS = parseMarks(Q.get('marks'), CUM[CUM.length - 1]);
export const SECTORS = MARKS.length - 1;
export const RACE_NAME = '北宜公路';
export const PENALTY = Q.has('pen') ? Math.max(0, Math.min(60, Number(Q.get('pen')) || 0)) : 10;
// 樣稿頁面之間的連結：賽制、倍速、設定頁放的點都要一起帶著走
export function link(page, extra = {}) {
  const q = new URLSearchParams({ mode: MODE, x: MULT });
  for (const k of ['marks', 'pen']) if (Q.has(k)) q.set(k, Q.get(k));
  for (const [k, v] of Object.entries(extra)) q.set(k, v);
  return `${page}?${q}`;
}

export function coordAt(km) {
  km = Math.max(0, Math.min(CUM[CUM.length - 1], km));
  let lo = 0, hi = CUM.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (CUM[m] <= km) lo = m; else hi = m; }
  const f = (km - CUM[lo]) / ((CUM[hi] - CUM[lo]) || 1);
  return [ROUTE[lo][0] + (ROUTE[hi][0] - ROUTE[lo][0]) * f, ROUTE[lo][1] + (ROUTE[hi][1] - ROUTE[lo][1]) * f];
}
export function bearingAt(km) {
  const a = coordAt(km - 0.08), b = coordAt(km + 0.12);
  const y = Math.sin(toRad(b[0] - a[0])) * Math.cos(toRad(b[1]));
  const x = Math.cos(toRad(a[1])) * Math.sin(toRad(b[1])) - Math.sin(toRad(a[1])) * Math.cos(toRad(b[1])) * Math.cos(toRad(b[0] - a[0]));
  return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
}
// 地圖上點一下 → 吸附到路線上的里程（平面近似，樣稿夠用）
export function nearestKm([lon, lat]) {
  const kx = Math.cos(toRad(lat));
  let best = Infinity, bk = 0;
  for (let i = 1; i < ROUTE.length; i++) {
    const [ax, ay] = [ROUTE[i - 1][0] * kx, ROUTE[i - 1][1]], [bx, by] = [ROUTE[i][0] * kx, ROUTE[i][1]];
    const px = lon * kx, py = lat, dx = bx - ax, dy = by - ay;
    const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / ((dx * dx + dy * dy) || 1)));
    const d = (ax + dx * t - px) ** 2 + (ay + dy * t - py) ** 2;
    if (d < best) { best = d; bk = CUM[i - 1] + (CUM[i] - CUM[i - 1]) * t; }
  }
  return bk;
}
export const routeTotal = () => CUM[CUM.length - 1];
export const routeSlice = (a, b) => {
  const out = [coordAt(a)];
  for (let i = 0; i < CUM.length; i++) if (CUM[i] > a && CUM[i] < b) out.push(ROUTE[i]);
  out.push(coordAt(b));
  return out;
};

// ---- 格式化 ----
export function fmtClock(s, digits = 1) {
  if (s == null || !isFinite(s)) return '--:--.-';
  // 先四捨五入到要顯示的位數，再拆時分秒；反過來做 59.97 秒會變成 0:60.0
  const p = 10 ** digits, n = Math.round(Math.abs(s) * p);
  const min = Math.floor(n / (60 * p)), h = Math.floor(min / 60), m = min % 60;
  const ss = ((n % (60 * p)) / p).toFixed(digits).padStart(digits ? 3 + digits : 2, '0');
  return (s < 0 && n ? '-' : '') + (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + `:${ss}`;
}
export const fmtDelta = (s) => (s == null || !isFinite(s) ? '' : `${s >= 0 ? '+' : '−'}${Math.abs(s).toFixed(1)}`);

// ---- 車手 ----
export const ROSTER = [
  { n: '阿明', t: 'MIN', c: '#0a84ff', base: 57.2 },
  { n: '小華', t: 'HUA', c: '#ff9f0a', base: 56.6 },
  { n: '阿凱', t: 'KAI', c: '#30d158', base: 56.9, me: true },
  { n: '傑哥', t: 'JIE', c: '#bf5af2', base: 55.8 },
  { n: '雲雲', t: 'YUN', c: '#ff375f', base: 55.9 },
  { n: '浩子', t: 'HAO', c: '#5ac8fa', base: 56.4, jump: true },
  { n: '婷婷', t: 'TIN', c: '#ffd60a', base: 54.9 },
  { n: '大偉', t: 'WEI', c: '#ac8e68', base: 55.2, dnfAt: 14.2 },
];

function rng(seed) {
  return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

const STEP = 0.5;          // 模擬步長（秒）
const TT_GAP = 30;         // 計時賽每人間隔出發（秒）

export function createSim({ mode = MODE, seed = 7 } = {}) {
  const rand = rng(seed);
  const start = MARKS[0].km;
  const riders = ROSTER.map((x, i) => ({
    ...x, id: i,
    km: mode === 'race' ? start - 0.012 - Math.floor(i / 2) * 0.012 - (i % 2) * 0.004 : start - 0.25,
    spd: 0, next: 0, clockStart: mode === 'race' ? 0 : null, finish: null, total: null,
    penalty: 0, dnf: false, splits: Array(SECTORS).fill(null), markT: Array(MARKS.length).fill(null), hist: [],
    fac: Array.from({ length: SECTORS }, () => 0.96 + rand() * 0.08),
    per: 55 + rand() * 90, ph: rand() * 6.28, amp: 0.08 + rand() * 0.06,
    go: mode === 'race' ? 0 : i * TT_GAP,
  }));
  const S = {
    mode, riders, t: 0, phase: mode === 'race' ? 'grid' : 'race', lights: 0, realT: 0, holdMs: 700 + rand() * 900,
    events: [], best: Array(SECTORS).fill(null), order: riders.slice(), finished: [], listeners: [],
  };
  const emit = (e) => { e.t = S.t; S.events.unshift(e); if (S.events.length > 40) S.events.pop(); S.listeners.forEach((f) => f(e)); };
  S.on = (f) => S.listeners.push(f);

  function crossMarks(r, prevKm, prevT) {
    while (r.next < MARKS.length && prevKm < MARKS[r.next].km && r.km >= MARKS[r.next].km) {
      const m = MARKS[r.next];
      const tc = prevT + (m.km - prevKm) / ((r.km - prevKm) || 1) * STEP;   // 兩點之間依里程內插越線時間
      r.markT[r.next] = tc;
      if (r.next === 0) {
        if (mode === 'tt') { r.clockStart = tc; emit({ type: 'start', r, text: `${r.t} 通過起點線，開始計時` }); }
      } else {
        const sec = r.next - 1;
        const prevMark = sec === 0 ? r.clockStart : r.markT[r.next - 1];
        const st = tc - prevMark;
        r.splits[sec] = st;
        if (S.best[sec] == null || st < S.best[sec]) {
          S.best[sec] = st;
          emit({ type: 'purple', r, sec, text: `${r.t} S${sec + 1} 全場最快 ${fmtClock(st)}` });
        }
        if (r.next === MARKS.length - 1) {
          r.finish = tc; r.total = tc - r.clockStart + r.penalty;
          S.finished.push(r);
          S.order = S.order.filter((x) => x !== r);
          const pos = S.standings().findIndex((x) => x.r === r) + 1;
          const done = riders.every((x) => x.finish != null || x.dnf);
          emit({ type: 'finish', r, text: `${r.t} 完賽${done ? '' : '，暫列'} P${pos}　${fmtClock(r.total)}` });
        }
      }
      r.next++;
    }
  }

  function step() {
    for (const r of riders) {
      if (r.finish != null || r.dnf) { r.spd = r.finish != null ? Math.max(0, r.spd - 6) : 0; continue; }
      if (S.t < r.go) continue;
      const sec = Math.max(0, Math.min(SECTORS - 1, r.next - 1));
      let target = r.base * r.fac[sec] * (1 + r.amp * Math.sin(6.283 * S.t / r.per + r.ph));
      if (r.dnfAt && r.km > r.dnfAt) target = 0;
      r.spd += (target - r.spd) * (r.spd < 20 ? 0.06 : 0.12) + (rand() - 0.5) * 1.2;
      r.spd = Math.max(0, Math.min(98, r.spd));
      if (r.dnfAt && r.km > r.dnfAt && r.spd < 2) { r.dnf = true; r.spd = 0; S.order = S.order.filter((x) => x !== r); emit({ type: 'dnf', r, text: `${r.t} 退賽（DNF）` }); continue; }
      const pk = r.km, pt = S.t;
      r.km += r.spd / 3600 * STEP;
      r.hist.push([S.t + STEP, r.km]);
      crossMarks(r, pk, pt);
    }
    S.t += STEP;
    if (mode === 'race') {
      // 名次有 8 m 的遲滯，GPS 抖動不會一直超來超去
      const o = S.order;
      for (let i = 1; i < o.length; i++) {
        if (o[i].km > o[i - 1].km + 0.008) {
          o[i].ovt = (o[i].ovt || 0) + 1;
          emit({ type: 'overtake', r: o[i], other: o[i - 1], text: `${o[i].t} 超越 ${o[i - 1].t}` });
          [o[i - 1], o[i]] = [o[i], o[i - 1]];
        }
      }
    }
    if (riders.every((r) => r.finish != null || r.dnf)) S.phase = 'done';
  }

  // 某人經過第 km 公里的時間（hist 依時間排、里程只增不減 → 二分搜尋＋內插）
  S.timeAtKm = (r, km) => {
    const h = r.hist;
    if (!h.length || h[h.length - 1][1] < km) return null;
    let lo = 0, hi = h.length - 1;
    if (h[0][1] >= km) return h[0][0];
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (h[m][1] < km) lo = m; else hi = m; }
    const f = (km - h[lo][1]) / ((h[hi][1] - h[lo][1]) || 1);
    return h[lo][0] + (h[hi][0] - h[lo][0]) * f;
  };
  S.elapsed = (r) => (r.total != null ? r.total : r.clockStart == null ? null : S.t - r.clockStart);

  // 計時賽：每個人跟「同一個人的時間曲線」比（有人完賽用第一位完賽者，否則用騎最遠的人），差幾秒。
  // 大家都對同一條曲線，騎到一半的人才能跟已完賽的人排在一起
  function ttDeltas(list) {
    const ref = S.finished[0] || list.reduce((a, r) => (!a || r.km > a.km ? r : a), null);
    const endKm = MARKS[MARKS.length - 1].km;
    return new Map(list.map((r) => {
      const km = r.finish != null ? endKm : r.km;
      const mine = (r.finish != null ? r.finish : S.t) - r.clockStart;
      const t = r === ref ? null : S.timeAtKm(ref, km);
      return [r, t == null ? 0 : mine - (t - ref.clockStart)];
    }));
  }
  S.standings = () => {
    const out = riders.filter((r) => r.dnf);
    if (mode === 'tt') {
      const started = riders.filter((r) => r.clockStart != null && !r.dnf);
      const d = ttDeltas(started);
      started.sort((a, b) => d.get(a) - d.get(b));
      const wait = riders.filter((r) => r.clockStart == null && !r.dnf);
      return [...started, ...wait, ...out].map((r, i) => {
        if (r.dnf) return { r, pos: i + 1, interval: null, gap: null, state: 'DNF' };
        if (r.clockStart == null) return { r, pos: i + 1, interval: null, gap: null, state: 'WAIT' };
        const gap = i ? d.get(r) - d.get(started[0]) : null;
        return { r, pos: i + 1, interval: gap, gap, state: r.total != null ? 'FIN' : 'RUN' };
      });
    }
    const list = [...S.finished.slice().sort((a, b) => a.total - b.total), ...S.order, ...out];
    const lead = list[0], rows = [];
    list.forEach((r, i) => {
      const row = { r, pos: i + 1, interval: null, gap: null, state: r.dnf ? 'DNF' : r.total != null ? 'FIN' : 'RUN' };
      rows.push(row);
      if (r.dnf || i === 0 || S.phase === 'grid' || S.phase === 'lights') return;
      const ahead = list[i - 1];
      if (r.total != null) { row.interval = r.total - ahead.total; row.gap = r.total - lead.total; return; }
      // 名次有 8 m 遲滯，真的並排時後面的人可能稍微超前：前車還沒到這裡，差距就是 0，不是沒有資料
      const ta = S.timeAtKm(ahead, r.km), tl = S.timeAtKm(lead, r.km);
      row.interval = ta == null ? 0 : S.t - ta;
      row.gap = tl == null ? 0 : S.t - tl;
      if (ahead.total == null) row.gap = Math.max(row.gap, rows[i - 1].gap || 0);
    });
    return rows;
  };
  S.sectorColor = (sec, v) => {
    if (v == null) return '';
    if (S.best[sec] != null && v <= S.best[sec] + 1e-6) return 'p';
    const vals = riders.map((r) => r.splits[sec]).filter((x) => x != null);
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
    return v <= avg ? 'g' : 'y';
  };

  let acc = 0;
  S.tick = (realMs) => {
    if (S.phase === 'grid' || S.phase === 'lights') {
      S.realT += realMs;
      const lt = S.realT - 2000;
      const lights = Math.max(0, Math.min(5, Math.floor(lt / 1000) + 1));
      if (lt >= 0 && S.phase === 'grid') S.phase = 'lights';
      S.lights = lt < 0 ? 0 : lights;
      if (lt >= 5000 + S.holdMs) {
        S.phase = 'race'; S.lights = 0; S.t = 0;
        emit({ type: 'go', text: '燈滅，比賽開始' });
        for (const r of riders) if (r.jump) { r.penalty = PENALTY; emit({ type: 'jump', r, text: PENALTY ? `${r.t} 偷跑，成績 +${PENALTY} 秒` : `${r.t} 偷跑（不罰秒）` }); }
      }
      return;
    }
    if (S.phase !== 'race') return;
    acc += realMs / 1000 * MULT;
    let n = 0;
    while (acc >= STEP && n++ < 800 && S.phase === 'race') { step(); acc -= STEP; }
  };
  S.runToEnd = () => {
    if (S.phase !== 'race') { S.realT = 1e9; S.tick(0); }
    let n = 0;
    while (S.phase === 'race' && n++ < 200000) step();
  };
  // 快轉到第 sec 秒（截圖、直接看比賽中段用：網址加 ?t=600）
  S.runTo = (sec) => {
    if (S.phase !== 'race') { S.realT = 1e9; S.tick(0); }
    let n = 0;
    while (S.phase === 'race' && S.t < sec && n++ < 200000) step();
  };
  S.me = riders.find((r) => r.me);
  if (Number(Q.get('t'))) S.runTo(Number(Q.get('t')));
  return S;
}

// ---- 地圖 ----
export function raceMap(el, { zoom = 12, center = coordAt(10) } = {}) {
  const M = createMap(el, { style: 'dark', zoom, center, terrain: false, interactive3d: true });
  const map = M.map;
  M.onStyle(() => {
    if (map.getSource('rm-route')) return;
    map.addSource('rm-route', { type: 'geojson', data: { type: 'Feature', geometry: { type: 'LineString', coordinates: ROUTE } } });
    map.addSource('rm-course', { type: 'geojson', data: { type: 'Feature', geometry: { type: 'LineString', coordinates: routeSlice(MARKS[0].km, MARKS.at(-1).km) } } });
    map.addLayer({ id: 'rm-route', type: 'line', source: 'rm-route', paint: { 'line-color': '#5a5a6a', 'line-width': 3, 'line-opacity': 0.6 } });
    map.addLayer({ id: 'rm-course-glow', type: 'line', source: 'rm-course', paint: { 'line-color': '#e10600', 'line-width': 10, 'line-opacity': 0.25, 'line-blur': 4 } });
    map.addLayer({ id: 'rm-course', type: 'line', source: 'rm-course', paint: { 'line-color': '#ff2a1f', 'line-width': 4 } });
  });
  const markEls = MARKS.map((m, i) => {
    const e = document.createElement('div');
    e.className = `rm-mark ${i === 0 ? 'start' : i === MARKS.length - 1 ? 'finish' : 'sector'}`;
    e.innerHTML = `<span>${i === 0 ? 'START' : i === MARKS.length - 1 ? 'FINISH' : m.name}</span>`;
    return new maplibregl.Marker({ element: e, anchor: 'bottom' }).setLngLat(coordAt(m.km)).addTo(map);
  });
  const riderMarkers = new Map();
  function update(riders, focus) {
    for (const r of riders) {
      let mk = riderMarkers.get(r.id);
      if (!mk) {
        const e = document.createElement('div');
        e.className = 'rm-car';
        e.style.setProperty('--c', r.c);
        e.innerHTML = `<i></i><b>${r.t}</b>`;
        mk = new maplibregl.Marker({ element: e }).setLngLat(coordAt(r.km)).addTo(map);
        riderMarkers.set(r.id, mk);
      }
      mk.setLngLat(coordAt(r.km));
      const el2 = mk.getElement();
      el2.classList.toggle('me', !!r.me);
      el2.classList.toggle('focus', r === focus);
      el2.classList.toggle('out', r.dnf);
      el2.style.zIndex = r === focus || r.me ? 5 : 1;
    }
    // 靠太近的名字只留一個：跟拍的人 → 我 → 名單順序，其他人只留圓點
    const shown = [];
    for (const r of [...riders].sort((a, b) => (b === focus) - (a === focus) || !!b.me - !!a.me)) {
      const p = map.project(coordAt(r.km));
      const hide = shown.some((q) => Math.abs(q.x - p.x) < 50 && Math.abs(q.y - p.y) < 17);
      if (!hide) shown.push(p);
      riderMarkers.get(r.id).getElement().classList.toggle('nolab', hide);
    }
  }
  return { M, map, update, markEls };
}

// 跟拍時每一幀都在移動鏡頭，會把使用者的拖曳、縮放打斷：手指按著就先停，滾輪停 0.4 秒。
// 真的拖動了呼叫 onDrag；回傳的函式說明「現在該不該讓使用者自己動」
export function userHold(map, { onDrag = () => {}, resumeMs = 0 } = {}) {
  const down = new Map();
  let until = 0, moved = false;
  const el = map.getCanvasContainer();
  el.addEventListener('pointerdown', (e) => { down.set(e.pointerId, [e.clientX, e.clientY]); moved = false; }, true);
  addEventListener('pointermove', (e) => {
    const p = down.get(e.pointerId);
    if (p && !moved && Math.hypot(e.clientX - p[0], e.clientY - p[1]) > 6) { moved = true; onDrag(); }
  });
  const up = (e) => { if (down.delete(e.pointerId) && moved) until = performance.now() + resumeMs; };
  addEventListener('pointerup', up);
  addEventListener('pointercancel', up);
  el.addEventListener('wheel', () => { until = Math.max(until, performance.now() + 400); }, { passive: true, capture: true });
  return () => down.size > 0 || performance.now() < until;
}

// ---- 樣稿控制列（切賽制、倍速、重來、換頁） ----
export function mockBar() {
  const box = document.createElement('div');
  box.className = 'mockbar';
  box.innerHTML = `<button type="button" class="mb-toggle" aria-expanded="false">樣稿</button>
  <div class="mb-panel" hidden>
    <div class="mb-row"><span>賽制</span><a class="${MODE === 'race' ? 'on' : ''}" href="${link(location.pathname, { mode: 'race' })}">同時出發</a><a class="${MODE === 'tt' ? 'on' : ''}" href="${link(location.pathname, { mode: 'tt' })}">計時賽</a></div>
    <div class="mb-row"><span>倍速</span>${[1, 10, 20, 60].map((x) => `<a class="${MULT === x ? 'on' : ''}" href="${link(location.pathname, { x })}">${x}×</a>`).join('')}</div>
    <div class="mb-row"><span>畫面</span><a href="${link('index.html')}">目錄</a><a href="${link('setup.html')}">設定</a><a href="${link('rider.html')}">騎士</a><a href="${link('war.html')}">戰情室</a><a href="${link('result.html')}">成績</a></div>
    <div class="mb-row"><a href="${link(location.pathname)}">重新開始</a></div>
  </div>`;
  document.body.append(box);
  const btn = box.querySelector('.mb-toggle'), panel = box.querySelector('.mb-panel');
  btn.onclick = () => { panel.hidden = !panel.hidden; btn.setAttribute('aria-expanded', String(!panel.hidden)); };
  return box;
}

export function loop(fn) {
  let last = performance.now();
  const f = (now) => { fn(Math.min(250, now - last), now); last = now; requestAnimationFrame(f); };
  requestAnimationFrame(f);
}

// ---- 可拖動的面板（排名塔）：拖 handle 移動，位置記在 localStorage（每台裝置自己的偏好） ----
export function draggable(el, handle = el, key = `rm:pos:${location.pathname}:${el.id}`) {
  handle.style.touchAction = 'none';
  handle.style.cursor = 'grab';
  const clamp = (x, y) => [Math.max(0, Math.min(innerWidth - el.offsetWidth, x)), Math.max(0, Math.min(innerHeight - 40, y))];
  const place = (x, y) => { [x, y] = clamp(x, y); el.style.left = `${x}px`; el.style.top = `${y}px`; el.style.right = 'auto'; el.style.bottom = 'auto'; };
  try { const p = JSON.parse(localStorage.getItem(key)); if (p) requestAnimationFrame(() => place(p[0], p[1])); } catch {}
  let sx, sy, ox, oy, id = null, moved = false;
  handle.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    const r = el.getBoundingClientRect();
    sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top; id = e.pointerId; moved = false;
  });
  addEventListener('pointermove', (e) => {
    if (e.pointerId !== id) return;
    const dx = e.clientX - sx, dy = e.clientY - sy;
    if (!moved && Math.hypot(dx, dy) < 6) return;   // 小於 6px 當成點擊（戰情室點列要能選人）
    if (!moved) { moved = true; el.classList.add('dragging'); handle.setPointerCapture?.(id); }
    place(ox + dx, oy + dy);
  });
  const end = (e) => {
    if (e.pointerId !== id) return;
    id = null;
    if (!moved) return;
    el.classList.remove('dragging');
    const r = el.getBoundingClientRect();
    try { localStorage.setItem(key, JSON.stringify([r.left, r.top])); } catch {}
    // 拖完放開時不要觸發點擊。觸控拖完不會有 click，攔截器要自己撤掉，不然會吃掉使用者的下一次點擊
    const swallow = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
    addEventListener('click', swallow, { capture: true, once: true });
    setTimeout(() => removeEventListener('click', swallow, true), 50);
  };
  addEventListener('pointerup', end);
  addEventListener('pointercancel', end);
  addEventListener('resize', () => { const r = el.getBoundingClientRect(); if (el.style.left) place(r.left, r.top); });
}
