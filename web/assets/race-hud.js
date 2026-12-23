// 競速：行程頁的競速卡片，和疊在導航模式（nav.js）上的騎士畫面——名次、計時、前後車差距、分段、小排名塔、起跑燈、完賽。
// 地圖的拖曳、縮放、傾斜、跟隨、畫面外的頭像都是導航模式原本的，這裡只加資訊。成績和名次由後端 app/race.py 算。
// window.qijiRace 給其他檔案用：place（nav.js 排版面）、posOf（畫面外頭像上的名次）、fast（trip.js 要不要 1 秒一點）、cfg
import { api, $, esc, armConfirm, toast, inkOn } from '/assets/common.js';
import { draggable } from '/assets/drag.js';
import * as R from '/assets/race-core.js';

const Q = new URLSearchParams(location.search), tid = Q.get('id'), PREVIEW = Q.has('preview');
await new Promise((ok) => { const t = setInterval(() => { if (window.qijiState?.trip && window.qijiExtra && window.qijiNav) { clearInterval(t); ok(); } }, 100); });
const S = window.qijiState, X = window.qijiExtra, M = window.qijiM, N = window.qijiNav, map = M.map;
const D = { race: null, phase: null, go: null, lights: null, rows: [], best: {} };
const clk = R.serverClock();
const raceUrl = `/race?id=${tid}`;

document.body.insertAdjacentHTML('beforeend', `
<section class="rh-top" id="rhTop" aria-label="競速">
  <div class="rh-r1"><div class="rh-pos num"><b id="rhPos">–</b><small id="rhOf"></small></div>
    <div class="rh-time"><label id="rhLabel"></label><b class="num" id="rhTime">0:00.0</b></div><div class="rh-secs" id="rhSecs"></div></div>
  <div class="rh-r2" id="rhGap"></div>
  <div class="r-strip" id="rhStrip" aria-hidden="true"></div>
</section>
<div class="r-tower rh-mini" id="rhMini" role="group" aria-label="排名，點一下看他在哪"><div class="rh-grip" aria-hidden="true"><i></i></div><div id="rhRows"></div></div>
<div class="rh-lights" id="rhLights" role="status"><div class="r-lights">${'<i></i>'.repeat(5)}</div><p></p></div>
<div class="rh-fin" id="rhFin" role="dialog" aria-label="完賽"></div>`);
$('#rhRows').innerHTML = '<button type="button" class="r-row"><span class="pos num"></span><i class="bar"></i><span class="nm"></span><span class="gap num"></span></button>'.repeat(4);
const mini = draggable($('#rhMini'), $('#rhMini'));

const put = (el, v) => { if (el._v !== v) { el._v = v; el.innerHTML = v; } };
const user = (uid) => S.members.get(uid)?.u || S.trip?.people?.[uid] || { nickname: '？', color: '#888' };
const nick = (uid) => (uid === S.me ? '你' : user(uid).nickname);
const lost = (uid) => S.members.get(uid)?.state?.status === 'lost';
const mine = () => D.rows.find((x) => x.uid === S.me) || null;
const owner = () => S.trip?.owner === S.me;
const running = () => D.phase === 'run' || D.phase === 'done';
const meters = (km) => { const m = Math.abs(km) * 1000; return m >= 1000 ? `${(m / 1000).toFixed(1)} 公里` : `${Math.round(m)} 公尺`; };
const showHud = () => !!D.race && !PREVIEW;

/* ---------- 起點線、計時點、終點線：標在地圖上（行程頁、導航都看得到） ---------- */
let pins = [];
function drawMarks() {
  pins.splice(0).forEach((p) => p.remove());
  const ms = D.race?.marks || [];
  pins = ms.map((m, i) => {
    const el = document.createElement('div');
    el.className = `r-mark ${i === 0 ? 'start' : i === ms.length - 1 ? 'finish' : 'mid'}`;
    el.innerHTML = `<span>${esc(m.name)}</span>`;
    return new maplibregl.Marker({ element: el, anchor: 'bottom', opacityWhenCovered: '0.35' }).setLngLat([m.lon, m.lat]).addTo(map);
  });
  put($('#rhStrip'), ms.length ? `<div class="rail"></div><div class="done"></div>${ms.slice(1).map((m, i) => `<div class="tick ${i === ms.length - 2 ? 'f' : ''}" style="left:${pct(m.km)}"></div>`).join('')}<div class="dots"></div>` : '');
}
R.midMarks(map);
const pct = (km) => { const a = D.race.marks[0].km, z = D.race.marks.at(-1).km; return `${Math.max(0, Math.min(100, ((km - a) / (z - a)) * 100)).toFixed(2)}%`; };

/* ---------- 行程頁的競速卡片 ---------- */
const card = document.createElement('div');
card.className = 'raceCard'; card.hidden = true;
document.querySelector('.panel-body[data-b="team"]').prepend(card);
function renderCard() {
  const c = D.race, t = S.trip;
  const set = owner() && t.status !== 'ended' && !c?.started;
  card.hidden = !c && !(set && X.route);
  if (card.hidden) return;
  const len = c ? `${(c.marks.at(-1).km - c.marks[0].km).toFixed(1)} 公里・${c.marks.length - 1} 段` : '';
  const state = !c ? '' : D.phase === 'done' ? '比賽結束' : c.started ? '比賽中' : t.status === 'live' ? (c.mode === 'race' ? '等建立者按起跑' : '通過起點線就開始計時') : '行程開始後才能比賽';
  put(card, `<i class="fl"></i><div><b>${c ? `競速・${c.mode === 'race' ? '同時出發' : '計時賽'}` : R.isRace(t) ? '還沒設起點線、終點線' : '這趟要比賽嗎？'}</b><small>${c ? `${len}・${state}` : '設好就會計時、排名'}</small></div><a class="btn" href="${raceUrl}">${!c || set ? '設定' : D.phase === 'done' ? '看成績' : '看排名'}</a>`);
}

/* ---------- 導航模式上的騎士畫面 ---------- */
function gapCard(label, uid, ms, cls = '') {
  return `<div class="rh-c ${cls}" style="--c:${esc(uid ? user(uid).color : '#fff')}"><span><small>${label}</small>${uid ? esc(nick(uid)) : ''}</span><b class="num">${ms == null ? '–' : (Math.abs(ms) / 1000).toFixed(1)}</b></div>`;
}
const note = (text, act = '') => `<div class="rh-c solo wrap" style="--c:var(--r-red)"><span>${text}</span>${act}</div>`;
function infoHtml(x) {
  const c = D.race, d = x?.ts ? c.marks[0].km - x.km : null;
  if (S.trip.status === 'planned') return note('行程開始後才能比賽');
  if (!x) return note('你沒有參加這場比賽，可以看排名', `<a href="${raceUrl}">戰情</a>`);
  if (x.state === 'DNF') return note('你已退出比賽，位置照樣回報', `<a href="${raceUrl}">戰情</a>`);
  if (x.total != null) return note(`${D.phase === 'done' ? '' : '暫列'}第 ${x.pos} 名・${R.fmtClock(x.total)}${x.pen ? `（含罰 ${x.pen} 秒）` : ''}`, `<a href="${raceUrl}">${D.phase === 'done' ? '看成績' : '戰情'}</a>`);
  const line = d == null ? '還沒有你在路線上的位置' : d >= 0 ? `離起點線 ${meters(d)}` : `已經超過起點線 ${meters(d)}，要退回線後`;
  if (D.phase === 'grid') return note(line, owner() ? '<button type="button" data-go>起跑</button>' : '') ;
  if (D.phase === 'lights') return note(d != null && d < 0 ? line : `燈滅才能過線，${c.penalty_s ? `偷跑加 ${c.penalty_s} 秒` : '先等燈滅'}`);
  if (x.state === 'WAIT') return note(d != null && d < 0 ? line : `${line}，通過就開始計時`);
  if (c.mode === 'tt') {   // 計時賽：在同一個里程跟目前最快的人比
    const other = x.pos > 1 ? D.rows[0] : D.rows.find((y) => y.uid !== x.uid && y.gap != null);
    if (!other || (x.pos > 1 && x.gap == null)) return note(x.pos === 1 ? '目前最快' : '等前面的人先通過這裡才能比');
    return x.pos > 1 ? gapCard(`落後最快的第 1 名（秒）`, other.uid, x.gap, 'solo') : gapCard('目前最快，領先（秒）', other.uid, other.gap, 'solo');
  }
  const n = R.neighbours(D.rows, S.me);
  return (n.ahead ? gapCard(`前車・第 ${x.pos - 1} 名`, n.ahead.row.uid, n.ahead.ms) : '<div class="rh-c" style="--c:#fff"><span>領先</span><b>P1</b></div>')
    + (n.behind ? gapCard(`後車・第 ${x.pos + 1} 名`, n.behind.row.uid, n.behind.ms) : '<div class="rh-c"><span><small>後車</small>後面沒有人</span></div>');
}
function renderHud() {
  const on = showHud();
  const was = document.body.classList.contains('racing');
  document.body.classList.toggle('racing', on);
  $('#rhTop').classList.toggle('on', on); $('#rhMini').classList.toggle('on', on && D.rows.length > 1);
  if (!on) { if (was) N.layout(); return; }
  const c = D.race, x = mine(), rank = x && running() && (x.state === 'RUN' || x.state === 'FIN');
  put($('#rhPos'), rank ? `P${x.pos}` : '');
  put($('#rhOf'), rank ? `/${D.rows.length}` : `${D.rows.length} 人`);
  const next = x && x.state !== 'DNF' && x.total == null ? c.marks[x.next - 1] : null, left = next && x.ts ? next.km - x.km : null;
  put($('#rhLabel'), `${c.mode === 'race' ? '比賽時間' : '我的計時'}${next && left > 0 ? `・${esc(next.name)} 還有 ${meters(left)}` : ''}`);
  put($('#rhSecs'), x ? x.splits.map((_, i) => `<div><i class="r-sec ${R.sectorTone(D.rows, D.best, i, x)}"></i>${i + 1}</div>`).join('') : '');
  if (!$('#rhGap').querySelector('[data-armed="1"]')) put($('#rhGap'), infoHtml(x));   // 「再按一次」倒數中不要重畫
  const strip = $('#rhStrip');
  if (strip.firstChild) {
    strip.querySelector('.done').style.width = x?.km != null ? pct(x.km) : '0';
    const dots = strip.querySelector('.dots');
    for (const y of D.rows) {
      let d = dots.querySelector(`[data-uid="${CSS.escape(y.uid)}"]`);
      if (!d) { d = document.createElement('div'); d.dataset.uid = y.uid; d.className = 'dot'; dots.append(d); }
      d.className = `dot ${y.uid === S.me ? 'me' : ''} ${y.state === 'DNF' ? 'out' : ''}`;
      d.style.setProperty('--c', user(y.uid).color);
      d.style.left = pct(y.km ?? 0);
    }
    [...dots.children].forEach((d) => { if (!D.rows.some((y) => y.uid === d.dataset.uid)) d.remove(); });
  }
  // 小排名塔：固定四列只改內容，不重建（重建會讓手指按住拖曳時斷掉）
  const m = R.miniRows(D.rows, S.me);
  [...$('#rhRows').children].forEach((el, i) => {
    const y = m.list[i]; el.hidden = !y; if (!y) return;
    el.dataset.uid = y.uid;
    el.className = `r-row ${y.uid === S.me ? 'me' : ''} ${y.state === 'DNF' ? 'dnf' : ''} ${i === m.gapAt ? 'cutline' : ''}`;
    el.style.setProperty('--c', user(y.uid).color);
    put(el.children[0], running() ? String(y.pos) : '–'); put(el.children[2], esc(nick(y.uid)));
    put(el.children[3], running() ? R.gapText(y, c.mode === 'tt' ? 'gap' : 'int', lost(y.uid)) : '');
  });
  if (!was) N.layout();
  tick();
}
$('#rhRows').onclick = (e) => { const b = e.target.closest('.r-row'); if (b) N.focusMate(b.dataset.uid); };
$('#rhGap').onclick = (e) => {
  const b = e.target.closest('[data-go]');
  if (b) armConfirm(b, '確定起跑', async () => {
    const sent = Date.now();
    try { const r = await api(`/api/trips/${tid}/race/go`, { method: 'POST' }); clk.sample(r.now, sent); await load(); }
    catch (err) { toast(err.message, { icon: '!', color: '#ff3b30' }); }
  });
};

// 計時、起跑燈：每 0.1 秒更新一次（只在導航畫面開著時）
let litSaid = '', finShown = false;
function tick() {
  if (!S.navMode || !showHud()) return;
  const now = clk.now(), x = mine();
  $('#rhTime').textContent = R.fmtClock(x ? R.elapsedOf(x, now, D.race.mode === 'race' ? D.go : null) ?? 0 : D.go && now > D.go ? now - D.go : 0);
  const L = R.lightsAt(D.lights, D.go, now), box = $('#rhLights'), since = D.go ? now - D.go : -1;
  const on = !!D.go && D.race.mode === 'race' && (!L.out || since < 1500) && !(x?.total != null);
  box.classList.toggle('on', on);
  if (on) {
    [...box.firstChild.children].forEach((el, i) => el.classList.toggle('on', i < L.lit));
    put(box.lastChild, L.out ? '出發' : L.lit === 5 ? '燈滅就出發' : '準備起跑');
    const key = `${D.go}-${L.out ? 'go' : 'ready'}`;
    if (key !== litSaid) { litSaid = key; N.say(L.out ? '出發' : '準備起跑'); if (L.out) load(); }
  }
}
setInterval(tick, 100);

function showFinish(x) {
  const done = D.phase === 'done', box = $('#rhFin');
  put(box, `<p>完賽</p><div class="big">P${x.pos}</div><div class="tm num">${R.fmtClock(x.total)}</div>
    <p>${x.pen ? `含偷跑罰 ${x.pen} 秒。` : ''}${x.pos === 1 ? (done ? '第一名' : '目前領先') : x.gap != null ? `落後第一名 ${(x.gap / 1000).toFixed(1)} 秒` : ''}${done ? '' : '，還有人在騎'}</p>
    <div class="acts"><button type="button" data-x>繼續看地圖</button><a class="pri" href="${raceUrl}">看成績</a></div>`);
  box.classList.add('on');
}
$('#rhFin').onclick = (e) => { if (e.target.closest('[data-x]')) $('#rhFin').classList.remove('on'); };

/* ---------- 導航抽屜裡：戰情、退出比賽 ---------- */
document.querySelector('#nvSheet .nv-grid').insertAdjacentHTML('beforebegin', `<div class="rh-acts nv-grid" id="rhActs" hidden><a class="nv-tile" href="${raceUrl}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 20V10M12 20V4M19 20v-7"/></svg>競速戰情</a><button class="nv-tile" type="button" id="rhQuit"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h5v16h-5M10 8l-4 4 4 4M6 12h9"/></svg>退出比賽</button></div>`);
$('#rhQuit').onclick = (e) => armConfirm(e.currentTarget, '再按一次退出', async () => {
  try { await api(`/api/trips/${tid}/race/quit`, { method: 'POST' }); await load(); }
  catch (err) { toast(err.message, { icon: '!', color: '#ff3b30' }); }
});

/* ---------- 資料：進頁面抓一次，之後靠 WebSocket（kind＝race／race_cfg） ---------- */
function apply(d) {
  const before = mine();
  for (const k of ['phase', 'go', 'lights', 'best']) if (k in d) D[k] = d[k];
  if (d.rows) D.rows = d.rows;
  const x = mine();
  // 自己剛完賽（不是一打開頁面就已經完賽）才跳出來；別人陸續完賽時名次會變，開著就跟著更新
  if (x?.total != null && before && before.total == null) { finShown = true; showFinish(x); N.say(`完賽，第 ${x.pos} 名`); }
  else if (finShown && x?.total != null && $('#rhFin').classList.contains('on')) showFinish(x);
  if (x?.total == null) { finShown = false; $('#rhFin').classList.remove('on'); }
  // 起跑燈亮了還沒進導航：自動切過去，才看得到燈
  if (D.phase === 'lights' && x && !S.navMode && !PREVIEW) dispatchEvent(new Event('qiji:nav-open'));
  $('#rhActs').hidden = !D.race; $('#rhQuit').hidden = !x || x.state === 'DNF' || x.total != null;
  renderCard(); renderHud();
}
function setCfg(race) {
  D.race = race; window.qijiRace.cfg = race;
  if (S.trip) S.trip.race = race?.mode;   // 行程頁的「下一步」看這個（R.raceTodo）
  if (!race) Object.assign(D, { phase: null, go: null, lights: null, rows: [], best: {} });
  drawMarks();
  dispatchEvent(new Event('qiji:race'));
}
let loading = null;
function load() {
  return (loading ||= (async () => {
    try { const sent = Date.now(), d = await api(`/api/trips/${tid}/race`); clk.sample(d.now, sent); setCfg(d.race); apply(d); }
    catch { /* 斷線：重新連上時會再抓一次 */ }
    finally { loading = null; }
  })());
}
addEventListener('qiji:msg', (e) => {
  const m = e.detail;
  if (m.kind === 'race') {
    // 還沒看過這場的起跑時間、剛重新比賽：整份重抓（順便對時）
    if (!D.race || (m.go || null) !== (D.go || null)) load();
    apply(m);
  } else if (m.kind === 'race_cfg') load();
  else if (m.kind === 'snapshot' || m.kind === 'trip' || m.kind === 'route') load();
});
window.qijiRace = {
  cfg: null,
  posOf: (uid) => { const x = running() && D.rows.find((y) => y.uid === uid); return x && x.state !== 'DNF' ? String(x.pos) : ''; },
  fast: () => R.wantsFastGps(D.race, mine(), D.phase, clk.now()),
  // nav.js layout()：HUD 排在轉彎卡下面，回傳上方面板的下緣；橫向時小排名塔放在左欄右邊
  place(top, land, left) {
    const box = $('#rhTop');
    if (!document.body.classList.contains('racing')) return top;
    box.style.top = `${top + 6}px`;
    const b = box.getBoundingClientRect().bottom;
    // 直向時橫幅、「跟隨某人」排在 HUD 正下方，小排名塔再往下讓
    const under = ['#nvBanner', '#nvFocus'].reduce((h, q) => h + ($(q).classList.contains('nv-hidden') ? 0 : $(q).offsetHeight + 8), 0);
    if (!mini.moved) { const el = $('#rhMini').style; el.left = land ? `${left}px` : '8px'; el.top = land ? 'max(12px, var(--sat))' : `${b + 8 + under}px`; } else mini.place();
    return b;
  },
};
await load();
for (let i = 0; i < 2; i++) { await new Promise((ok) => setTimeout(ok, 1500)); if (D.race) await load(); }  // 多對時兩次，取往返最快的
