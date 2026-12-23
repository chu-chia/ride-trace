// 競速頁 /race?id=…：依比賽狀態切三種畫面（body[data-view]）
//   setup  設定：賽制、起點線、計時點、終點線（在地圖上拖，或拉滑桿）、偷跑罰秒——只有建立者
//   live   比賽中：排名塔＋地圖（跟拍、傾斜、畫面外的人貼邊）＋分段表＋事件；建立者在這裡按起跑
//   result 成績：頒獎台、分段最快、完整成績
// 觀看連結（?watch=）免登入看 live／result。成績、名次、差距都是後端 app/race.py 算的，這裡只顯示。
import { api, tripGate, WATCH, $, $$, esc, clock, initialOf, inkOn, press, armConfirm, toast, sheetDrag, frameGate, parkedJitter, goBackOr } from '/assets/common.js';
import { createMap, addCompass, styleMenu } from '/assets/mapbase.js';
import { cameraGestures, resumeMs } from '/assets/gestures.js';
import { liveSocket } from '/assets/livesock.js';
import { edgeBadges, visibleRects } from '/assets/edges.js';
import { draggable } from '/assets/drag.js';
import { brg, pathOf } from '/assets/path.js';
import * as R from '/assets/race-core.js';

const tid = new URLSearchParams(location.search).get('id');
const info = await tripGate(tid);
if (WATCH) $('#back').hidden = true; else $('#back').href = `/trip?id=${tid}`;

const D = { trip: info, me: WATCH ? null : info.me, route: null, race: null, phase: null, go: null, lights: null, rows: [], best: {}, members: new Map(), events: [] };
const clk = R.serverClock();
const owner = () => !WATCH && D.trip.is_owner;
const put = (el, v) => { if (el._v !== v) { el._v = v; el.innerHTML = v; } };
const user = (uid) => D.members.get(uid)?.u || D.trip.people?.[uid] || { nickname: '？', color: '#888' };
const km1 = (km) => `${km.toFixed(1)} 公里`;
const MODE = R.MODE_NAME;
const P = () => (D.route ? pathOf(D.route) : null);
// 後端的里程（公里）→ 折線上的公尺（兩邊量法差千分之幾，用總長對齊）
const metre = (km) => km * 1000 * P().scale;
const at = (km) => P().at(Math.max(0, Math.min(P().total, metre(km))));
const headingAt = (km) => { const s = metre(km); return brg(P().at(Math.max(0, s - 15)), P().at(Math.min(P().total, s + 40))); };

/* ═════════ 地圖 ═════════ */
const M = createMap($('#map'), { style: 'dark', zoom: 10, terrain: true });
const map = M.map;
M.allowTilt(true);   // 2D 也能傾斜：手機兩指上下推、電腦右鍵拖曳
map.setPitch(50);
styleMenu(M, $('#bStyle'));
press($('#b3d'), M.is3d);
$('#b3d').onclick = () => { M.set3d(!M.is3d); press($('#b3d'), M.is3d); };
const compass = addCompass(M, $('.tools'));

const F = 'FeatureCollection', line = (c) => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: c } });
function addLayers() {
  if (!map.getSource('rc-route')) map.addSource('rc-route', { type: 'geojson', data: { type: F, features: [] } });
  if (!map.getSource('rc-course')) map.addSource('rc-course', { type: 'geojson', data: { type: F, features: [] } });
  const lay = { 'line-join': 'round', 'line-cap': 'round' };
  const add = (id, source, paint) => { if (!map.getLayer(id)) map.addLayer({ id, type: 'line', source, layout: lay, paint }); };
  add('rc-route', 'rc-route', { 'line-color': '#8a8a99', 'line-width': 4, 'line-opacity': 0.7 });
  add('rc-casing', 'rc-course', { 'line-color': '#000', 'line-width': 10, 'line-opacity': 0.55 });
  add('rc-course', 'rc-course', { 'line-color': '#fff', 'line-width': 5 });
  drawCourse();
}
M.onStyle(addLayers);
function drawCourse() {
  const src = map.getSource('rc-route'); if (!src || !D.route) return;
  src.setData(line(D.route.coords));
  const ms = curMarks(), c = [];
  if (ms.length > 1) { const a = metre(ms[0].km), z = metre(ms.at(-1).km); for (let s = a; s < z; s += Math.max(12, (z - a) / 1500)) c.push(P().at(s)); c.push(P().at(z)); }
  map.getSource('rc-course').setData(c.length ? line(c) : { type: F, features: [] });
}

/* ───── 起點線、計時點、終點線 ───── */
const view = () => document.body.dataset.view;
const curMarks = () => (view() === 'setup' ? E.marks : D.race?.marks || []);
const markName = (i, n) => (i === 0 ? 'START' : i === n - 1 ? 'FINISH' : `S${i}`);
let pins = [];
function drawMarks() {
  pins.splice(0).forEach((p) => p.remove());
  const ms = curMarks(), edit = view() === 'setup';
  if (!P()) return;
  pins = ms.map((m, i) => {
    const el = document.createElement('div');
    el.className = `r-mark ${i === 0 ? 'start' : i === ms.length - 1 ? 'finish' : ''} ${edit ? 'edit' : ''}`;
    if (i && i < ms.length - 1 && !edit) el.classList.add('mid');
    el.innerHTML = `<span>${edit ? markName(i, ms.length) : esc(m.name)}</span>`;
    const pin = new maplibregl.Marker({ element: el, anchor: 'bottom', draggable: edit, opacityWhenCovered: edit ? '1' : '0.35' }).setLngLat(at(m.km)).addTo(map);
    if (edit) {
      // 拖標記：吸在路線上，不能超過前後的點
      let hint = null;
      pin.on('drag', () => {
        const q = pin.getLngLat(), pr = P().project([q.lng, q.lat], hint);
        hint = pr.i;
        moveMark(i, pr.s / 1000 / P().scale);
        pin.setLngLat(at(E.marks[i].km));
      });
      pin.on('dragend', () => { hint = null; });
    }
    return pin;
  });
}

R.midMarks(map);

/* ───── 車手 ───── */
function upsert(u, state) {
  if (u.role === 'viewer') return null;
  let m = D.members.get(u.uid);
  if (!m) {
    const el = document.createElement('div');
    el.className = `rider rp-car ${u.uid === D.me ? 'me' : ''}`;
    el.innerHTML = '<div class="dot"></div><div class="name"></div>';
    el.onclick = () => follow(u.uid);
    m = { u, state: {}, el, marker: new maplibregl.Marker({ element: el, anchor: 'center', opacityWhenCovered: '1', subpixelPositioning: true }), pos: null, s: null };
    D.members.set(u.uid, m);
  }
  m.u = { ...m.u, ...u };
  m.el.style.setProperty('--c', m.u.color); m.el.style.setProperty('--ink', inkOn(m.u.color));
  m.el.classList.toggle('car', m.u.role === 'car');
  m.el.firstChild.textContent = m.u.role === 'car' ? '🚐' : initialOf(m.u.nickname);
  if (state) { m.state = { ...m.state, ...state }; if (state.lat != null && state.lat !== '' && !m.pos) goTo(m, +state.lon, +state.lat, 0); }
  return m;
}
// 新位置：在路線附近就沿著路線滑過去（過彎不會切西瓜），離開路線就直線滑
function goTo(m, lon, lat, dur) {
  const p = P(), pr = p && p.project([lon, lat], m.hint);
  const s = pr && pr.off < 40 ? pr.s : null;
  m.hint = s != null ? pr.i : null;
  const alongOk = s != null && m.s != null && Math.abs(s - m.s) < 600;
  m.anim = { t0: performance.now(), dur, s0: alongOk ? m.s : null, s1: s, from: m.pos || [lon, lat], to: s != null ? p.at(s) : [lon, lat] };
  m.to = m.anim.to;
  if (!dur || !m.pos) { m.pos = m.anim.to; m.s = s; m.anim = null; }
}
function step(m, now) {
  const a = m.anim; if (!a) return;
  const k = Math.min(1, (now - a.t0) / a.dur);
  if (a.s0 != null) { m.s = a.s0 + (a.s1 - a.s0) * k; m.pos = P().at(m.s); } else m.pos = [a.from[0] + (a.to[0] - a.from[0]) * k, a.from[1] + (a.to[1] - a.from[1]) * k];
  if (k >= 1) { m.s = a.s1; m.anim = null; }
}

/* ═════════ 鏡頭：跟拍領先者（lead）、全賽道（all）、跟拍某人（uid） ═════════ */
const cam = { mode: 'all', away: 0, turn: true, bearing: 0, last: null };   // turn：車頭朝上；使用者轉過地圖就固定他轉的角度
const wide = matchMedia('(min-width:901px)'), low = matchMedia('(max-height:500px) and (orientation:landscape)');
const sideways = () => wide.matches || low.matches;   // 面板在右邊一欄（電腦、手機橫向），不是底部
function pad() {
  if (view() === 'setup') return sideways() ? { top: 90, bottom: 40, left: 40, right: innerWidth - $('#panel').getBoundingClientRect().left + 20 } : { top: 110, bottom: innerHeight - $('#panel').getBoundingClientRect().top + 20, left: 40, right: 70 };
  const t = $('#tower').getBoundingClientRect(), p = $('#panel').getBoundingClientRect(), top = $('.rp-course').getBoundingClientRect().bottom + 16;
  const left = !tower.moved && t.width && t.right < innerWidth * 0.5 ? t.right + 10 : 20;
  return sideways() ? { top, bottom: 40, left, right: innerWidth - p.left + 20 } : { top, bottom: Math.min(innerHeight - p.top + 20, innerHeight - top - 120), left: Math.min(left, 130), right: 66 };
}
const target = () => {
  if (cam.mode === 'all') return null;
  if (cam.mode !== 'lead') return D.members.get(cam.mode)?.pos ? cam.mode : null;
  const run = D.rows.filter((x) => x.state === 'RUN' && D.members.get(x.uid)?.pos);
  // 同時出發：名次最前面、還在騎的人；計時賽：騎最遠的人
  const x = D.race?.mode === 'tt' ? run.reduce((a, b) => (!a || b.km > a.km ? b : a), null) : run[0];
  return (x || D.rows.find((y) => D.members.get(y.uid)?.pos))?.uid ?? null;
};
function fitAll(ms = 800) {
  if (!P()) return;
  M.unfollow();
  const ks = curMarks(), a = ks.length ? metre(ks[0].km) : 0, z = ks.length ? metre(ks.at(-1).km) : P().total;
  const pts = Array.from({ length: 41 }, (_, i) => P().at(a + ((z - a) * i) / 40));
  const b = pts.reduce((x, y) => x.extend(y), new maplibregl.LngLatBounds(pts[0], pts[0]));
  const pitch = Math.min(map.getPitch(), 45), was = { center: map.getCenter(), zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch(), padding: map.getPadding() };
  map.jumpTo({ pitch: 0, bearing: 0, padding: { top: 0, bottom: 0, left: 0, right: 0 } });   // 跟拍留下的留白會跟這次的相加，先清掉再算
  const box = pad(); box.top += 45;   // 標記牌、頭像在點的上面，多留一點
  const c = map.cameraForBounds(b, { padding: box, maxZoom: 16 });
  // 傾斜時經緯度框和畫面框對不上：先跳過去量賽道在畫面上的實際範圍，修正縮放和中心，再跳回來用動畫過去
  if (c) {
    map.jumpTo({ ...c, bearing: 0, pitch });
    for (let k = 0; k < 3; k++) {
      const q = pts.map((x) => map.project(x)), xs = q.map((v) => v.x), ys = q.map((v) => v.y);
      const w = innerWidth - box.left - box.right, h = innerHeight - box.top - box.bottom;
      const over = Math.max((Math.max(...xs) - Math.min(...xs)) / w, (Math.max(...ys) - Math.min(...ys)) / h);
      map.jumpTo({ zoom: Math.min(16, map.getZoom() - Math.log2(over)) });
      const r = pts.map((x) => map.project(x)), mx = (Math.max(...r.map((v) => v.x)) + Math.min(...r.map((v) => v.x))) / 2, my = (Math.max(...r.map((v) => v.y)) + Math.min(...r.map((v) => v.y))) / 2;
      map.jumpTo({ center: map.unproject([innerWidth / 2 + mx - (box.left + w / 2), innerHeight / 2 + my - (box.top + h / 2)]) });
    }
  }
  const end = { center: map.getCenter(), zoom: map.getZoom() };
  map.jumpTo(was);
  if (c) M.ease({ ...end, bearing: 0, pitch, padding: { top: 0, bottom: 0, left: 0, right: 0 }, duration: ms });
}
function follow(mode) {
  cam.mode = mode; cam.away = 0; cam.turn = true; cam.last = null;
  M.unfollow();
  if (mode === 'all') fitAll();
  else {
    const m = D.members.get(target());
    if (m?.pos) { cam.bearing = m.s != null ? brgOf(m) : map.getBearing(); M.ease({ center: m.pos, zoom: Math.max(map.getZoom(), 14.6), bearing: cam.bearing, padding: pad(), duration: 900 }); }
  }
  GEST.sync(); syncCam();
}
const brgOf = (m) => brg(P().at(Math.max(0, m.s - 15)), P().at(Math.min(P().total, m.s + 40)));
function syncCam() {
  press($('#bAll'), cam.mode === 'all' && !cam.away);
  $('#bAll').classList.toggle('away', cam.mode === 'all' && !!cam.away);
  const b = $('#follow'), who = cam.mode === 'all' ? null : target();
  // 一顆膠囊說明鏡頭在看誰：暫離時點了回來；全賽道時點了跟拍領先者
  put(b, cam.away ? `回到${cam.mode === 'all' ? '全賽道' : cam.mode === 'lead' ? '領先者' : esc(user(cam.mode).nickname)}` : cam.mode === 'all' ? '跟拍領先者' : `跟拍${cam.mode === 'lead' ? '領先者' : ''} ${esc(who ? user(who).nickname : '')}${cam.mode === 'lead' ? '' : '<i>改跟領先者</i>'}`);
  b.hidden = cam.mode === 'lead' && !cam.away && !who;
}
$('#follow').onclick = () => follow(cam.away ? cam.mode : 'lead');
const goAway = () => { cam.away = Date.now(); M.unfollow(); syncCam(); };
const GEST = cameraGestures(M, {
  centered: () => cam.mode !== 'all' && !cam.away,
  onPan: goAway,
  onZoom: () => { if (cam.mode === 'all') goAway(); },
  onRotate: () => { cam.turn = false; },
  onActivity: () => { if (cam.away) cam.away = Date.now(); },
});
compass?.addEventListener('click', () => { cam.turn = false; });   // 指北針：北方朝上，不再跟著車頭轉
$('#bAll').onclick = () => (view() === 'setup' ? fitAll() : follow('all'));
const syncTilt = () => press($('#bTilt'), map.getPitch() > 5);
map.on('pitchend', syncTilt);
$('#bTilt').onclick = () => { const on = map.getPitch() <= 5; M.ease({ pitch: on ? 60 : 0, duration: 500 }); press($('#bTilt'), on); };

/* ───── 畫面外的人：頭像貼邊，點了跟拍他 ───── */
const badges = edgeBadges($('#edges'), { onPick: follow });
function edges(who) {
  const p = pad(), side = sideways();
  const c = map.getCenter();
  badges.update({
    map, origin: (who && D.members.get(who)?.pos) || [c.lng, c.lat],
    area: { left: 8, right: side ? innerWidth - p.right + 8 : innerWidth - 8, top: p.top, bottom: side ? innerHeight - 8 : innerHeight - p.bottom + 12 },
    blocks: visibleRects(['#tower', '.tools', '#follow']),
    items: [...D.members.values()].filter((m) => m.pos && m.u.uid !== who).map((m) => {
      const x = D.rows.find((y) => y.uid === m.u.uid);
      return { uid: m.u.uid, name: m.u.nickname, color: m.u.color, pos: m.pos, state: m.state.status === 'lost' ? 'lost' : 'ok', tag: x && started() && x.state !== 'DNF' ? String(x.pos) : '' };
    }),
  });
}
const started = () => D.phase === 'run' || D.phase === 'done';

const gate = frameGate();
function frame(now) {
  requestAnimationFrame(frame);
  if (!gate(now) || view() !== 'live' || !P()) return;
  for (const m of D.members.values()) {
    if (!m.pos) continue;
    step(m, now);
    m.marker.setLngLat(m.pos);
    if (!m.on) { m.marker.addTo(map); m.on = true; }
  }
  if (cam.away && resumeMs() > 0 && !M.busy && Date.now() - cam.away > resumeMs()) follow(cam.mode);
  const who = target();
  if (who !== cam.last) { if (cam.last && who) M.retarget(); cam.last = who; syncCam(); }
  if (who && !cam.away) {
    const m = D.members.get(who);
    if (cam.turn && m.s != null && !M.busy) { const d = ((brgOf(m) - cam.bearing + 540) % 360) - 180; cam.bearing = (cam.bearing + d * 0.05 + 360) % 360; }
    M.follow(m.pos, { padding: pad(), ...(cam.turn ? { bearing: cam.bearing } : {}) });
  }
  edges(cam.away ? null : who);
}
requestAnimationFrame(frame);

/* ═════════ 比賽中 ═════════ */
const tower = draggable($('#tower'), $('#towerHead'));
let gapKey = 'int', tab = 'sec';
$('#sw').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; gapKey = b.dataset.k; $$('#sw button').forEach((x) => x.setAttribute('aria-pressed', String(x === b))); renderTower(); };
$('#tabs').onclick = (e) => { const b = e.target.closest('[data-t]'); if (!b) return; tab = b.dataset.t; $$('#tabs button').forEach((x) => x.classList.toggle('on', x === b)); $('#panel').classList.remove('small'); renderBody(); };
$('#rows').onclick = (e) => { const b = e.target.closest('.r-row'); if (b) follow(b.dataset.uid); };
const rowEls = new Map(), seen = new Map(), upTill = new Map();
// 每位車手一列只建一次，名次變了只改 --i：滑動動畫不會被打斷，點下去也一定點得到
function renderTower() {
  const box = $('#rows'), n = (D.race?.marks.length || 1) - 1, live = started();
  box.style.setProperty('--n', D.rows.length);
  $('#sw').hidden = D.race?.mode === 'tt';
  D.rows.forEach((x, i) => {
    let el = rowEls.get(x.uid);
    if (!el || el.dataset.n !== String(n)) {
      el?.remove();
      el = document.createElement('button'); el.type = 'button'; el.dataset.uid = x.uid; el.dataset.n = n;
      el.innerHTML = `<span class="pos num"></span><i class="bar"></i><span class="nm"></span><span class="gap num"></span><span class="spd num"></span><span class="secs">${'<i class="r-sec"></i>'.repeat(n)}</span>`;
      box.append(el); rowEls.set(x.uid, el);
    }
    if (live && seen.get(x.uid) > x.pos) upTill.set(x.uid, Date.now() + 1500);
    seen.set(x.uid, live ? x.pos : null);
    el.style.setProperty('--i', i); el.style.setProperty('--c', user(x.uid).color);
    el.className = `r-row ${x.uid === D.me ? 'me' : ''} ${x.state === 'DNF' ? 'dnf' : ''} ${upTill.get(x.uid) > Date.now() ? 'up' : ''} ${cam.mode === x.uid ? 'sel' : ''}`;
    const [pos, , nm, gap, spd, secs] = el.children;
    put(pos, live ? String(x.pos) : '–');
    put(nm, `${esc(user(x.uid).nickname)}${x.pen ? ` <span class="r-badge pen">+${x.pen}</span>` : ''}${x.total != null ? ' <span class="r-badge fin">完賽</span>' : ''}`);
    put(gap, live ? R.gapText(x, D.race.mode === 'tt' ? 'gap' : gapKey, D.members.get(x.uid)?.state.status === 'lost') : '');
    put(spd, x.state === 'RUN' ? String(x.spd) : '');
    [...secs.children].forEach((s, k) => { s.className = `r-sec ${R.sectorTone(D.rows, D.best, k, x)}`; });
  });
  for (const [uid, el] of rowEls) if (!D.rows.some((x) => x.uid === uid)) { el.remove(); rowEls.delete(uid); }
}
const pct = (km) => { const m = D.race.marks, a = m[0].km, z = m.at(-1).km; return Math.max(0, Math.min(100, ((km - a) / (z - a)) * 100)); };
function renderCourse() {
  const box = $('#course'), m = D.race.marks;
  put(box, `<div class="rail"></div><div class="done"></div>${m.map((x, i) => `<div class="tick ${i === m.length - 1 ? 'f' : ''}" style="left:${pct(x.km)}%"></div>`).join('')}<div class="dots"></div>`);
  const dots = box.querySelector('.dots');
  for (const x of D.rows) {
    let d = dots.querySelector(`[data-uid="${CSS.escape(x.uid)}"]`);
    if (!d) { d = document.createElement('div'); d.dataset.uid = x.uid; dots.append(d); }
    d.className = `dot ${x.uid === D.me ? 'me' : ''} ${x.state === 'DNF' ? 'out' : ''}`;
    d.style.setProperty('--c', user(x.uid).color); d.style.left = `${pct(x.km)}%`;
  }
  [...dots.children].forEach((d) => { if (!D.rows.some((x) => x.uid === d.dataset.uid)) d.remove(); });
  box.querySelector('.done').style.width = `${Math.max(0, ...D.rows.filter((x) => x.state !== 'DNF').map((x) => pct(x.km)))}%`;
}
const cell = (x, i) => { const v = x.splits[i], t = R.sectorTone(D.rows, D.best, i, x); return `<td class="num ${t ? `t-${t}` : ''}">${v == null ? '–' : R.fmtClock(v)}</td>`; };
const secTable = () => `<div class="scroll"><table class="rp-tbl"><tr><th>車手</th>${D.race.marks.slice(1).map((_, i) => `<th>第 ${i + 1} 段</th>`).join('')}<th>總時間</th></tr>${D.rows.map((x) => `<tr class="${x.uid === D.me ? 'me' : ''}"><td><span class="who" style="--c:${esc(user(x.uid).color)}">${esc(user(x.uid).nickname)}</span></td>${x.splits.map((_, i) => cell(x, i)).join('')}<td class="num">${x.state === 'DNF' ? '退賽' : x.total != null ? R.fmtClock(x.total) : '–'}</td></tr>`).join('')}</table></div>`;
const evList = () => D.events.filter((e) => R.RACE_EVENTS[e.type]).slice(-80).reverse().map((e) => `<div class="rp-ev"><i style="--c:${R.RACE_EVENTS[e.type][1]}"></i><time class="num">${clock(+e.ts)}</time><span>${e.uid ? `<b>${esc(user(e.uid).nickname)}</b> ` : ''}${esc(e.text)}</span></div>`).join('') || '<p class="rp-empty">比賽開始後，超車、最快分段、完賽都會列在這裡</p>';
function renderLive() {
  const c = D.race;
  put($('#mode'), `${MODE[c.mode]}・${km1(c.marks.at(-1).km - c.marks[0].km)}`);
  const run = D.rows.filter((x) => x.state === 'RUN'), fin = D.rows.filter((x) => x.total != null).length;
  const front = run.reduce((a, b) => (!a || b.km > a.km ? b : a), null);
  put($('#leadT'), front ? (c.mode === 'race' && fin ? '下一位離終點' : '最前面離終點') : '完賽');
  put($('#lead'), front ? km1(Math.max(0, c.marks.at(-1).km - front.km)) : `${fin}/${D.rows.length} 人`);
  renderTower(); renderCourse(); syncCam();
}
function tick() {   // 每 0.1 秒：比賽時間、起跑燈
  if (view() !== 'live' || !D.race) return;
  const now = clk.now(), L = R.lightsAt(D.lights, D.go, now), box = $('#center');
  if (D.race.mode === 'race') {
    const end = D.phase === 'done' ? Math.max(0, ...D.rows.map((x) => x.total ?? 0)) : null;
    $('#clockT').textContent = '比賽時間';
    $('#clock').textContent = R.fmtClock(end || (D.go && now > D.go ? now - D.go : 0), 0);
  } else { $('#clockT').textContent = '完賽'; $('#clock').textContent = `${D.rows.filter((x) => x.total != null).length}/${D.rows.length} 人`; }
  const show = D.race.mode === 'race' && !!D.go && (!L.out || now - D.go < 1500);
  if (box.hidden === show) box.hidden = !show;
  if (show) { [...$('#lights').children].forEach((el, i) => el.classList.toggle('on', i < L.lit)); put($('#centerT'), L.out ? '出發' : L.lit === 5 ? '燈滅就出發' : '準備起跑'); }
}
setInterval(tick, 100);

/* ═════════ 成績 ═════════ */
function resultHtml() {
  const c = D.race, fin = D.rows.filter((x) => x.total != null), lead = fin[0], n = c.marks.length - 1;
  const pod = [fin[1], fin[0], fin[2]].map((x, i) => (x ? `<div class="pd p${[2, 1, 3][i]}" style="--c:${esc(user(x.uid).color)};--ink:${inkOn(user(x.uid).color)}"><div class="av">${esc(initialOf(user(x.uid).nickname))}</div><b>${esc(user(x.uid).nickname)}</b><span class="num">${x === lead ? R.fmtClock(x.total) : R.fmtDelta(x.gap)}</span><div class="blk">${[2, 1, 3][i]}</div></div>` : '<div class="pd"></div>')).join('');
  const best = Array.from({ length: n }, (_, i) => D.best[i + 1] && `<div class="aw"><small>第 ${i + 1} 段最快</small><b>${esc(user(D.best[i + 1].uid).nickname)}</b><span class="num">${R.fmtClock(D.best[i + 1].ms)}</span></div>`).filter(Boolean).join('');
  const row = (x) => `<tr class="${x.uid === D.me ? 'me' : ''}"><td class="num p">${x.state === 'FIN' ? x.pos : '–'}</td><td><span class="who" style="--c:${esc(user(x.uid).color)}">${esc(user(x.uid).nickname)}</span>${x.pen ? ` <span class="r-badge pen">+${x.pen}</span>` : ''}</td><td class="num"><b>${x.total != null ? R.fmtClock(x.total) : '退賽'}</b></td><td class="num">${x.total == null ? `${km1(Math.max(0, x.km - c.marks[0].km))}` : x === lead ? '–' : R.fmtDelta(x.gap)}</td>${x.splits.map((_, i) => cell(x, i)).join('')}</tr>`;
  return `<div class="rp-res"><h2>${esc(D.trip.name)}</h2><p class="meta">${MODE[c.mode]}・${km1(c.marks.at(-1).km - c.marks[0].km)}・${D.rows.length} 人參賽・${fin.length} 人完賽</p>
    ${fin.length ? `<div class="podium">${pod}</div>` : '<p class="rp-empty">沒有人完賽</p>'}${best ? `<div class="aws">${best}</div>` : ''}
    <div class="scroll"><table class="rp-tbl res"><tr><th></th><th>車手</th><th>總時間</th><th>差距</th>${c.marks.slice(1).map((_, i) => `<th>第 ${i + 1} 段</th>`).join('')}</tr>${D.rows.map(row).join('')}</table></div>
    <p class="note"><span class="t-p">紫</span>＝全場最快，<span class="t-g">綠</span>＝比平均快，<span class="t-y">黃</span>＝比平均慢，灰＝沒有沿路線通過、回到路線才補記。${c.penalty_s && c.mode === 'race' ? '黃底數字是偷跑罰的秒數，已經加在總時間裡。' : ''}</p></div>`;
}

/* ═════════ 設定 ═════════ */
const E = { mode: 'race', pen: 10, marks: [], dirty: false };
const total = () => P().total / 1000 / P().scale;
function initEdit() {
  const c = D.race, len = total();
  E.mode = c?.mode || 'race'; E.pen = c?.penalty_s ?? 10; E.dirty = !c;
  // 起點線不放在路線最前面：大家要有地方在線後集合
  E.marks = c ? c.marks.map((m) => ({ km: m.km })) : [{ km: Math.min(0.3, len * 0.1) }, { km: Math.max(len * 0.5, len - 0.05) }];
}
function moveMark(i, km) {
  E.marks[i].km = R.clampMark(E.marks, i, km, total()); E.dirty = true;
  const el = $(`#body [data-mk="${i}"]`);
  if (el) { el.querySelector('small').textContent = where(i); const r = el.querySelector('input'); if (document.activeElement !== r) r.value = E.marks[i].km; }
  put($('#lens'), lens()); drawCourse(); syncSave();
}
const where = (i) => `路線第 ${E.marks[i].km.toFixed(2)} 公里`;
const lens = () => `${E.marks.slice(1).map((m, i) => `<div><small>第 ${i + 1} 段</small><b class="num">${km1(m.km - E.marks[i].km)}</b></div>`).join('')}<div><small>全程</small><b class="num">${km1(E.marks.at(-1).km - E.marks[0].km)}</b></div>`;
function setupHtml() {
  const n = E.marks.length, len = total();
  return `<div class="rp-set"><h2>競速設定</h2><p class="meta">${esc(D.trip.name)}・路線 ${km1(len)}</p>
    <h3>賽制</h3><div class="modes">${[['race', '同時出發', '在起點線後集合，五顆燈熄滅一起出發，先過終點的贏'], ['tt', '計時賽', '各自出發，過起點線開始計時，總時間短的贏']].map(([k, t, d]) => `<button type="button" data-mode="${k}" aria-pressed="${E.mode === k}"><b>${t}</b><span>${d}</span></button>`).join('')}</div>
    <h3>起點線、計時點、終點線</h3><p class="hint">在地圖上拖標記，或拉下面的滑桿</p>
    <div class="marks">${E.marks.map((m, i) => `<div class="mk" data-mk="${i}"><div class="t"><b>${i === 0 ? '起點線' : i === n - 1 ? '終點線' : `計時點 S${i}`}</b><small class="num">${where(i)}</small>${i && i < n - 1 ? `<button type="button" data-del="${i}">刪除</button>` : `<button type="button" data-see="${i}">看位置</button>`}</div><input type="range" min="0" max="${len.toFixed(3)}" step="0.01" value="${m.km}" aria-label="${i === 0 ? '起點線' : i === n - 1 ? '終點線' : `計時點 S${i}`}的位置"></div>`).join('')}</div>
    <button class="add" type="button" data-add ${R.newMarkAt(E.marks) ? '' : 'disabled'}>新增計時點</button>
    <div class="lens" id="lens"></div>
    ${E.mode === 'race' ? `<h3>偷跑</h3><div class="step"><span>燈滅前越過起點線，成績加</span><button type="button" data-pen="-5" aria-label="減少">−</button><b class="num">${E.pen} 秒</b><button type="button" data-pen="5" aria-label="增加">＋</button></div>` : ''}
    <p class="hint">比賽中網頁定位會改成每秒一點。用 Traccar Client 的人，請把回報間隔改成 1 秒。</p></div>`;
}
const syncSave = () => { const b = $('#save'); if (b) b.disabled = !E.dirty; };
function renderSetup() { put($('#body'), setupHtml()); $('#lens')._v = null; put($('#lens'), lens()); drawMarks(); drawCourse(); renderFoot(); }
const redraw = () => { E.dirty = true; const y = $('#body').scrollTop; $('#body')._v = null; renderSetup(); $('#body').scrollTop = y; };
$('#body').addEventListener('input', (e) => {
  const box = e.target.closest('[data-mk]'); if (!box) return;
  const i = +box.dataset.mk;
  moveMark(i, +e.target.value); e.target.value = E.marks[i].km; pins[i]?.setLngLat(at(E.marks[i].km));
});
$('#body').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b || view() !== 'setup') return;
  const d = b.dataset;
  if (d.mode) { E.mode = d.mode; redraw(); }
  else if (d.pen) { E.pen = Math.max(0, Math.min(60, E.pen + +d.pen)); redraw(); }
  else if (d.del) { E.marks.splice(+d.del, 1); redraw(); }
  else if ('add' in d) { const m = R.newMarkAt(E.marks); if (m) { E.marks.splice(m.index, 0, { km: m.km }); redraw(); } }
  else if (d.see) { M.unfollow(); M.ease({ center: at(E.marks[+d.see].km), zoom: 15.5, padding: pad(), duration: 800 }); }
});

/* ═════════ 面板與狀態切換 ═════════ */
let forced = null;   // 使用者自己選的畫面（比賽結束後想看地圖、開始前想改設定）
function pickView() {
  if (!D.route || !D.race) return owner() && D.route && D.trip.status !== 'ended' ? 'setup' : 'none';
  if (forced === 'setup' && (!owner() || D.race.started)) forced = null;
  if (forced) return forced;
  if (D.phase === 'done') return 'result';
  return D.phase === 'set' && owner() ? 'setup' : 'live';
}
function noneHtml() {
  const t = !D.route ? ['還沒有路線', owner() ? '競速要沿著路線計時，先規劃一條路線。' : '建立者規劃路線、設定競速後，這裡會顯示排名。'] : ['這趟不是競速', D.trip.status === 'ended' ? '行程已經結束。' : '建立者設定競速後，這裡會顯示排名。'];
  return `<div class="rp-set"><h2>${t[0]}</h2><p class="meta">${t[1]}</p></div>`;
}
function renderFoot() {
  const v = view(), f = [];
  if (v === 'setup') { f.push(`<button class="pri" type="button" id="save">${D.race ? '儲存設定' : '設成競速'}</button>`); if (D.race || R.isRace(D.trip)) f.push('<button type="button" data-a="unset">取消競速</button>'); if (D.race) f.push('<button type="button" data-a="live">看排名畫面</button>'); }
  if (v === 'live' && owner() && D.race) {
    if (D.trip.status === 'planned') f.push('<button class="pri" type="button" data-a="start">開始行程</button>');
    else if (D.phase === 'grid') f.push('<button class="pri" type="button" data-a="go">起跑</button>');
    if (D.trip.status === 'planned') f.push(`<a href="/trip?id=${tid}#team">邀請隊友</a>`);
    if (!D.race.started) f.push('<button type="button" data-a="setup">改設定</button>');
    else if (D.phase !== 'lights' && D.trip.status === 'live') f.push('<button type="button" data-a="reset">重新比賽</button>');
  }
  if (v === 'live' && D.phase === 'done') f.push('<button type="button" data-a="result">看成績</button>');
  if (v === 'result') { f.push('<button type="button" data-a="live">看地圖</button>'); if (owner() && D.trip.status === 'live') f.push('<button type="button" data-a="reset">重新比賽</button>'); if (D.trip.status === 'ended' && !WATCH) f.push(`<a href="/replay?id=${tid}">看回放</a>`); }
  if (v === 'none' && owner() && !D.route) f.push(`<a class="pri" href="/plan?trip=${tid}">規劃路線</a>`);
  const html = f.join('');
  if (!$('#foot').querySelector('[data-armed="1"]')) put($('#foot'), html);   // 「再按一次」倒數中不要重畫
  $('#foot').hidden = !html;
  syncSave();
}
const call = async (method, path, body) => {
  const sent = Date.now();
  try { const r = await api(`/api/trips/${tid}${path}`, { method, body }); if (r?.now) clk.sample(r.now, sent); return r || {}; }
  catch (err) { toast(err.message, { icon: '!', color: '#ff3b30' }); return null; }
};
$('#foot').onclick = (e) => {
  const b = e.target.closest('button'); if (!b) return;
  const a = b.id || b.dataset.a;
  const show = (v) => { forced = v; render(); };
  const redo = async (r) => { if (r) { forced = null; await load(); } };
  if (a === 'save') { b.disabled = true; call('PUT', '/race', { mode: E.mode, penalty_s: E.pen, marks: E.marks.map((m) => ({ name: '', km: +m.km.toFixed(3) })) }).then(async (r) => { if (!r) { b.disabled = false; return; } toast('競速設定好了', { icon: '⚑', color: '#e10600', sub: D.trip.status === 'live' ? '隊友的畫面已經換成競速' : '接著邀請隊友，人到齊再開始行程' }); forced = 'live'; await load(); }); }
  else if (a === 'live') show(D.phase === 'done' || D.phase === 'set' ? 'live' : null);
  else if (a === 'setup' || a === 'result') show(a);
  else if (a === 'unset') armConfirm(b, '再按一次取消', async () => { if (await call('DELETE', '/race')) goBackOr(`/trip?id=${tid}`); });
  else if (a === 'start') armConfirm(b, '再按一次：通知全隊開始', async () => redo(await call('POST', '/start')));
  else if (a === 'go') armConfirm(b, '確定起跑', async () => redo(await call('POST', '/race/go')));
  else if (a === 'reset') armConfirm(b, '再按一次：清除成績', async () => redo(await call('POST', '/race/reset')));
};
function renderBody() {
  const v = view();
  if (v === 'live') put($('#body'), tab === 'sec' ? secTable() : evList());
  else if (v === 'result') put($('#body'), resultHtml());
  else if (v === 'none') put($('#body'), noneHtml());
}
function render() {
  const v = pickView(), was = view();
  document.body.dataset.view = v;
  $('#name').textContent = D.trip.name;
  if (v !== was) {
    for (const m of D.members.values()) if (v !== 'live' && m.on) { m.marker.remove(); m.on = false; }
    if (v !== 'live') { badges.clear(); M.unfollow(); }
    $('#panel').classList.toggle('small', false);
    if (v === 'setup') { initEdit(); renderSetup(); }
    put($('#mode'), '');
    drawMarks(); drawCourse();
    // 等面板換好大小再框；比賽中直接跟拍領先者，還沒開始看全賽道
    if (v === 'setup' || v === 'live') requestAnimationFrame(() => (v === 'live' ? follow(D.phase === 'run' ? 'lead' : 'all') : fitAll(0)));
    M.pauseRender(v === 'result');
  }
  if (v === 'live') renderLive();
  renderBody(); renderFoot();
}

/* ═════════ 資料 ═════════ */
function apply(d) {
  const wasRun = D.phase === 'run';
  for (const k of ['phase', 'go', 'lights', 'best']) if (k in d) D[k] = d[k];
  if (d.rows) D.rows = d.rows;
  if (D.phase !== 'done' && forced === 'result') forced = null;
  render();
  if (!wasRun && D.phase === 'run' && view() === 'live' && cam.mode === 'all' && !cam.away) follow('lead');   // 開跑：鏡頭跟上領先者
}
let loading = null;
function load() {
  return (loading ||= (async () => {
    const sent = Date.now();
    try {
      const d = await api(`/api/trips/${tid}/race`); clk.sample(d.now, sent);
      const moved = JSON.stringify(d.race?.marks) !== JSON.stringify(D.race?.marks);
      D.race = d.race;
      if (!d.race) Object.assign(D, { phase: null, go: null, lights: null, rows: [], best: {} });
      apply(d);
      if (moved && view() !== 'setup') { drawMarks(); drawCourse(); }
    } catch (err) { if (!D.race) put($('#body'), `<div class="rp-set"><h2>讀不到競速資料</h2><p class="meta">${esc(err.message)}</p></div>`); }
    finally { loading = null; }
  })());
}
async function loadRoute() {
  try { const r = await api(`/api/trips/${tid}/route`); D.route = r?.coords?.length > 1 ? r : null; } catch { D.route = null; }
}
function onMessage(m) {
  switch (m.kind) {
    case 'snapshot':
      D.trip = { ...D.trip, ...m.trip, is_owner: D.trip.is_owner };
      m.trip.members.forEach((u) => upsert(u, u.state));
      D.events = m.trip.events || [];
      loadRoute().then(load);
      break;
    case 'pos': {
      const x = D.members.get(m.uid); if (!x) break;
      x.state = { ...x.state, ...m, status: 'ok' };
      const now = performance.now(), gap = x.at ? now - x.at : 1000; x.at = now;
      if (!parkedJitter(x, +m.lon, +m.lat)) goTo(x, +m.lon, +m.lat, Math.min(3000, Math.max(250, gap * 1.1)));
      break;
    }
    case 'status': { const x = D.members.get(m.uid); if (x) x.state.status = m.status; break; }
    case 'member': upsert(m.user, {}); load(); break;
    case 'kicked': { const x = D.members.get(m.uid); x?.marker.remove(); D.members.delete(m.uid); load(); break; }
    case 'trip': D.trip.status = m.status; if (m.status !== 'planned' && forced === 'live') forced = null; load(); break;
    case 'route': loadRoute().then(load); break;
    case 'race':
      if (!D.race || (m.go || null) !== (D.go || null)) load();   // 剛按起跑、重新比賽：整份重抓，順便對時
      apply(m); break;
    case 'race_cfg': load(); break;
    case 'event': {
      D.events.push(m); if (D.events.length > 200) D.events.shift();
      const ev = R.RACE_EVENTS[m.type];
      if (ev && view() === 'live') toast(`${m.uid ? `${user(m.uid).nickname} ` : ''}${m.text}`, { icon: ev[2], color: ev[1] });
      if (view() === 'live' && tab === 'ev') renderBody();
      break;
    }
  }
}
sheetDrag($('#panel'), { isOpen: () => !$('#panel').classList.contains('small'), setOpen: (o) => $('#panel').classList.toggle('small', !o), scroll: '.body', peek: '.handle, .tabs', keep: '.foot',
  mq: matchMedia('(max-width:900px) and (orientation:portrait), (max-width:900px) and (min-height:501px)') });
$('.handle').onclick = () => $('#panel').classList.toggle('small');
for (const mq of [wide, low]) mq.addEventListener('change', () => { if (view() === 'live') follow(cam.mode); else if (view() === 'setup') fitAll(0); });
await loadRoute();
liveSocket(`/ws/trips/${tid}${WATCH ? `?watch=${encodeURIComponent(WATCH)}` : ''}`, { onMessage, onForbidden: () => { tripGate(tid, { fresh: true }); } });
await load();
window.qijiRacePage = { D, cam, M, map, follow };   // 除錯、實測用
for (let i = 0; i < 2; i++) { await new Promise((ok) => setTimeout(ok, 1500)); await load(); }   // 多對時兩次，取往返最快的
