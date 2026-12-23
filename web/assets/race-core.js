// 競速模式的共用邏輯（騎士畫面 race-hud.js、競速頁 race.js）：時間格式、起跑燈、對時、名次文字、分段顏色。
// 都是純函式，不碰畫面，測試在 web/tests/race-core.test.mjs。成績和名次由後端 app/race.py 算，這裡只負責顯示。

// 1:23.4；一小時以上 1:02:03.4。先四捨五入到要顯示的位數再拆，59.97 秒才不會變成 0:60.0
export function fmtClock(ms, digits = 1) {
  if (ms == null || !Number.isFinite(ms)) return '--:--.-';
  const p = 10 ** digits, n = Math.round(Math.abs(ms) / 1000 * p);
  const min = Math.floor(n / (60 * p)), h = Math.floor(min / 60), m = min % 60;
  const ss = ((n % (60 * p)) / p).toFixed(digits).padStart(digits ? 3 + digits : 2, '0');
  return (ms < 0 && n ? '−' : '') + (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + `:${ss}`;
}
// 差距：一分鐘內 +3.2，超過用 +1:05.3
export function fmtDelta(ms) {
  if (ms == null || !Number.isFinite(ms)) return '';
  return (ms < 0 ? '−' : '+') + (Math.abs(ms) < 59950 ? (Math.abs(ms) / 1000).toFixed(1) : fmtClock(Math.abs(ms)));
}

// 這趟是不是競速：首頁「競速」開的（kind），或後來在競速頁設定的（race＝賽制）
export const isRace = (t) => t?.kind === 'race' || !!t?.race;
// 競速行程下一步還缺什麼：route 賽道 → marks 起點線、終點線 → null 都好了（不是競速也是 null）
export const raceTodo = (t, hasRoute) => (!isRace(t) ? null : !hasRoute ? 'route' : !t.race ? 'marks' : null);
export const MODE_NAME = { race: '同時出發', tt: '計時賽' };

// 對時：手機和伺服器的時鐘差。往返越快的那次越準，只留最好的一次
export function serverClock() {
  let best = Infinity, off = 0;
  return {
    sample(serverNow, sent, got = Date.now()) {
      const rtt = got - sent;
      if (serverNow && rtt <= best) { best = rtt; off = serverNow - (sent + got) / 2; }
    },
    now: () => Date.now() + off,
    get offset() { return off; },
  };
}

// 起跑燈：lights 第一顆亮的時間、go 燈滅的時間（都是伺服器時間）。回傳亮幾顆、燈滅了沒
export function lightsAt(lights, go, now) {
  if (!go) return { lit: 0, out: false };
  if (now >= go) return { lit: 0, out: true };
  return { lit: lights ? Math.max(0, Math.min(5, Math.floor((now - lights) / 1000) + 1)) : 0, out: false };
}

// 這個人現在的計時（毫秒）：完賽＝總時間；騎乘中從自己的起算時間跑；同時出發還沒過線的人從燈滅開始
export function elapsedOf(x, now, go) {
  if (x.total != null) return x.total;
  const t0 = x.t0 ?? (go && now >= go ? go : null);
  return x.state === 'DNF' || t0 == null ? null : Math.max(0, now - t0);
}

// 分段顏色：p 紫＝全場最快、g 綠＝比平均快、y 黃＝比平均慢；補記的（沒有沿路線通過）不上色
export function sectorTone(rows, best, i, x) {
  const v = x.splits[i];
  if (v == null) return '';
  if (x.cut?.includes(i + 1)) return 'c';
  if (best?.[i + 1]?.uid === x.uid) return 'p';
  const all = rows.filter((r) => r.splits[i] != null && !r.cut?.includes(i + 1)).map((r) => r.splits[i]);
  return v <= all.reduce((a, b) => a + b, 0) / all.length ? 'g' : 'y';
}

export const STATE_NAME = { FIN: '完賽', DNF: '退賽', WAIT: '待發', RUN: '' };
// 排名塔右邊那格：第一名顯示總時間或「領先」，其他人顯示差距。key＝int 與前車／gap 與第一名；lost＝失聯
export function gapText(x, key, lost = false) {
  if (x.state === 'DNF' || x.state === 'WAIT') return STATE_NAME[x.state];
  if (x.state === 'RUN' && lost) return '失聯';
  if (x.pos === 1) return x.total != null ? fmtClock(x.total) : '領先';
  return fmtDelta(x[key]);
}

// 我的前後車：回傳 { me, ahead, behind }，ahead.ms＝我落後前車、behind.ms＝後車落後我
export function neighbours(rows, uid) {
  const i = rows.findIndex((x) => x.uid === uid);
  if (i < 0) return { me: null, ahead: null, behind: null };
  const on = (x) => x && (x.state === 'RUN' || x.state === 'FIN');
  const a = rows[i - 1], b = rows[i + 1];
  return { me: rows[i], ahead: on(rows[i]) && on(a) ? { row: a, ms: rows[i].int } : null, behind: on(rows[i]) && on(b) ? { row: b, ms: b.int } : null };
}

// 手機上的小排名塔：前 3 名＋我（我在前 3 就前 4 名）。回傳要顯示的列，中間有跳過時 gapAt 是要畫分隔線的位置
export function miniRows(rows, uid) {
  const i = rows.findIndex((x) => x.uid === uid);
  if (rows.length <= 4 || i < 4) return { list: rows.slice(0, 4), gapAt: -1 };
  return { list: [...rows.slice(0, 3), rows[i]], gapAt: 3 };
}

// 比賽中定位要 1 秒一點：從起跑燈亮（計時賽是離起點線 300 m 內）到完賽；其他時候照平常的頻率省電
export function wantsFastGps(race, row, phase, now) {
  if (!race || !row || row.total != null || row.state === 'DNF') return false;
  if (row.state === 'RUN') return true;
  if (race.mode === 'race') return phase === 'lights' || phase === 'run';
  return phase === 'run' && Math.abs(race.marks[0].km - row.km) < 0.3 && now > 0;
}

// 設定頁：把第 i 個點移到 km，不能超過前後的點（至少隔 gap），也不能貼到路線頭尾
export function clampMark(marks, i, km, total, { gap = 0.05, edge = 0.03 } = {}) {
  const lo = i > 0 ? marks[i - 1].km + gap : edge, hi = i < marks.length - 1 ? marks[i + 1].km - gap : total - edge;
  return Math.max(lo, Math.min(hi, km));
}
// 新的計時點放在最長的那一段中間；放不下（太短或已經 5 個）回 null
export function newMarkAt(marks, { max = 7, gap = 0.05 } = {}) {
  if (marks.length >= max) return null;
  let at = 1;
  for (let i = 1; i < marks.length; i++) if (marks[i].km - marks[i - 1].km > marks[at].km - marks[at - 1].km) at = i;
  return marks[at].km - marks[at - 1].km < gap * 2 ? null : { index: at, km: (marks[at].km + marks[at - 1].km) / 2 };
}

// 競速事件：[名稱, 顏色, 符號]。行程頁、戰情室、回放、競速頁共用這一份
export const RACE_EVENTS = {
  race_set: ['競速', '#e10600', '⚑'], race_go: ['起跑', '#e10600', '▶'], race_reset: ['重新比賽', '#8e8e93', '↺'],
  race_jump: ['偷跑', '#ffd400', '!'], race_start: ['計時', '#e10600', '▶'], race_best: ['最快', '#c04be8', '★'],
  race_cut: ['補記', '#ffd400', '!'], race_pass: ['超車', '#00a854', '»'], race_finish: ['完賽', '#30d158', '⚑'],
  race_done: ['比賽結束', '#8e8e93', '■'], race_dnf: ['退賽', '#8e8e93', '✕'],
};
export const raceEv = (i) => Object.fromEntries(Object.entries(RACE_EVENTS).map(([k, v]) => [k, v[i]]));

// 地圖縮得很小時，中間的計時點會疊成一團：只留起點線、終點線（樣式在 race.css .r-mark.mid）
export function midMarks(map) {
  const sync = () => map.getContainer().classList.toggle('r-far', map.getZoom() < 12.5);
  map.on('zoom', sync); sync();
}
