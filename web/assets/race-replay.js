// 回放的排名塔：由 /replay 的 race（每個人的越線紀錄 cross、里程對時間的曲線 curve）算出任何一個時間點的名次、差距、分段。
// 規則和比賽中的 app/race.py standings 一樣，播到最後就是正式成績；輸出的列也跟它同一種格式，race-tower.js 兩邊共用。
// 都是純函式，不碰畫面，測試在 web/tests/race-replay.test.mjs。
const SAME_KM = 0.008;   // 名次有 8 m 的遲滯（同 race.py），並排時不會一直換來換去
const STEP_MS = 500, MAX_STEPS = 7200;

// 曲線 [[時間, 里程], …] 裡，第 k 欄 ≤ v 的最後一筆（沒有就是 -1）
function lastLE(curve, k, v) {
  let lo = -1, hi = curve.length;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (curve[mid][k] <= v) lo = mid; else hi = mid; }
  return lo;
}
function lerpAt(curve, from, to, v) {
  const i = lastLE(curve, from, v), a = curve[i], b = curve[i + 1];
  if (!a) return b[to];
  return b ? a[to] + (b[to] - a[to]) * (v - a[from]) / (b[from] - a[from]) : a[to];
}
export const kmAt = (curve, t) => (curve.length ? lerpAt(curve, 0, 1, t) : null);
// 他騎到這個里程是什麼時候；還沒騎到就是 null
export const timeAt = (curve, km) => (!curve.length || km > curve.at(-1)[1] + 1e-6 ? null : lerpAt(curve, 1, 0, km));

export function raceReplay({ mode, marks, start, riders: list }) {
  const n = marks.length - 1;
  const riders = list.map((x) => ({ ...x, fin: x.total != null ? x.cross.at(-1)[1] : null }));
  // 全場最快的候選：每次越線依時間排好，補記的不算
  const crossed = riders.flatMap((x) => x.cross.filter((c) => !c[3]).map(([i, ts, ms]) => ({ i, ts, ms, uid: x.uid }))).sort((a, b) => a.ts - b.ts);
  const end = Math.max(start, ...riders.map((x) => x.fin ?? x.out ?? x.curve.at(-1)?.[0] ?? start));
  const stateAt = (x, t) => (x.fin != null && t >= x.fin ? 'FIN' : x.out != null && t >= x.out ? 'DNF' : x.t0 != null && t >= x.t0 ? 'RUN' : 'WAIT');
  const kmOf = (x, t) => (x.t0 == null ? 0 : kmAt(x.curve, x.out != null ? Math.min(t, x.out) : t) ?? marks[0].km);

  // 同時出發：遲滯會讓名次跟「之前誰在前面」有關，所以先從頭走一遍，記下每次換位的時間和順序。
  // 之後拖到哪個時間點都查得到同一個答案，不管是播過去還是跳過去
  const swaps = [];
  if (mode === 'race') {
    let order = riders.filter((x) => x.t0 != null);
    swaps.push([start, order]);
    const step = Math.max(STEP_MS, (end - start) / MAX_STEPS);
    for (let t = start; t < end + step; t += step) {
      const now = Math.min(t, end), run = order.filter((x) => stateAt(x, now) === 'RUN'), at = new Map(run.map((x) => [x, kmOf(x, now)]));
      let moved = false;
      for (let again = true; again;) {
        again = false;
        for (let i = 1; i < run.length; i++) {
          if (at.get(run[i]) > at.get(run[i - 1]) + SAME_KM) { [run[i - 1], run[i]] = [run[i], run[i - 1]]; again = moved = true; }
        }
      }
      if (moved) { order = [...run, ...order.filter((x) => !at.has(x))]; swaps.push([now, order]); }
    }
  }

  function at(t) {
    const info = new Map(riders.map((x) => {
      const state = stateAt(x, t), done = x.cross.filter((c) => c[1] <= t);
      const splits = Array(n).fill(null);
      for (const [i, , ms] of done) splits[i - 1] = ms;
      return [x, { uid: x.uid, state, km: kmOf(x, t), total: state === 'FIN' ? x.total : null, pen: x.t0 != null && t >= x.t0 ? x.pen : 0,
        splits, cut: done.filter((c) => c[3]).map((c) => c[0]), int: null, gap: null }];
    }));
    const by = (s) => riders.filter((x) => info.get(x).state === s);
    const fin = by('FIN').sort((a, b) => a.total - b.total);
    let front;
    if (mode === 'race') {
      const order = swaps[Math.max(0, lastLE(swaps, 0, t))][1];
      front = [...fin, ...order.filter((x) => info.get(x).state === 'RUN')];
      front.forEach((x, i) => {
        if (!i) return;
        const me = info.get(x), prev = front[i - 1], lead = front[0];
        if (me.state === 'FIN') { me.int = x.total - prev.total; me.gap = x.total - lead.total; return; }
        // 並排時前車可能還沒到我這裡：差距就是 0
        const late = (y) => Math.max(0, Math.round(t - (timeAt(y.curve, me.km) ?? t)));
        me.int = late(prev); me.gap = late(lead);
        if (info.get(prev).state === 'RUN') me.gap = Math.max(me.gap, info.get(prev).gap ?? 0);
      });
    } else {
      // 計時賽：大家都跟同一個人比同一個地方的用時。有人完賽就用最快完賽的人，還沒有就用騎最遠的人
      front = [...fin, ...by('RUN')];
      const ref = fin[0] ?? front.reduce((a, b) => (!a || info.get(b).km > info.get(a).km ? b : a), null);
      const behind = new Map(front.map((x) => {
        const me = info.get(x);
        if (me.state === 'FIN') return [x, x.total - ref.total];
        const there = x === ref ? null : timeAt(ref.curve, me.km);
        return [x, there == null ? 0 : Math.round((t - x.t0) - (there - ref.t0))];
      }));
      front.sort((a, b) => behind.get(a) - behind.get(b));
      front.forEach((x, i) => { if (i) Object.assign(info.get(x), { gap: behind.get(x) - behind.get(front[0]), int: behind.get(x) - behind.get(front[i - 1]) }); });
    }
    const out = by('DNF').sort((a, b) => info.get(b).km - info.get(a).km);
    const rows = [...front, ...by('WAIT'), ...out].map((x, i) => ({ ...info.get(x), pos: i + 1 }));
    const best = {};
    for (const c of crossed) if (c.ts <= t && (!best[c.i] || c.ms < best[c.i].ms)) best[c.i] = { ms: c.ms, uid: c.uid };
    return { rows, best };
  }
  return { start, end, at };
}
