// 競速樣稿的模擬核心（web/assets/race-mock/sim.js）：計時格式、排名、設定頁帶過來的點。
// M1 做正式版時，這幾條規則要搬到正式程式的測試。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const web = path.resolve(import.meta.dirname, '..');
const realFetch = globalThis.fetch;
globalThis.fetch = async (u) => ({ json: async () => JSON.parse(fs.readFileSync(web + u, 'utf8')) });
const { fmtClock, createSim, parseMarks, MARKS, PENALTY } = await import('/assets/race-mock/sim.js');
globalThis.fetch = realFetch;

const run = (mode, each) => {
  const sim = createSim({ mode });
  sim.runTo(0.5);
  while (sim.phase === 'race' && sim.t < 5000) { each?.(sim, sim.standings()); sim.runTo(sim.t + 1); }
  return sim;
};

test('計時進位：59.97 秒是 1:00.0，不是 0:60.0', () => {
  assert.equal(fmtClock(59.97), '1:00.0');
  assert.equal(fmtClock(59.94), '0:59.9');
  assert.equal(fmtClock(59.5, 0), '1:00');
  assert.equal(fmtClock(3599.96), '1:00:00.0');
  assert.equal(fmtClock(5.04), '0:05.0');
  assert.equal(fmtClock(-0.04), '0:00.0');
  assert.equal(fmtClock(null), '--:--.-');
});

test('同時出發：騎乘中每個人都有差距，而且往後只會變大', () => {
  let rows = 0;
  run('race', (sim, st) => {
    for (const [i, x] of st.entries()) {
      if (i === 0 || x.state !== 'RUN') continue;
      rows++;
      assert.notEqual(x.interval, null, `${x.r.t} 在 ${sim.t} 秒沒有差距`);
      if (st[i - 1].state === 'RUN') assert.ok(x.gap >= (st[i - 1].gap ?? 0), `${x.r.t} 在 ${sim.t} 秒差距比前一名小`);
    }
  });
  assert.ok(rows > 5000);
});

test('計時賽：騎到一半比完賽者快的人排在前面；最後依總時間排', () => {
  let mixed = 0;
  const sim = run('tt', (_, st) => {
    const on = st.filter((x) => x.state === 'RUN' || x.state === 'FIN');
    on.forEach((x, i) => { if (i) assert.ok(x.gap >= (on[i - 1].gap ?? 0)); });
    if (on.some((x, i) => x.state === 'RUN' && on.slice(i + 1).some((y) => y.state === 'FIN'))) mixed++;
  });
  assert.ok(mixed > 0);
  const fin = sim.standings().filter((x) => x.state === 'FIN').map((x) => x.r.total);
  assert.equal(fin.length, 7);
  assert.deepEqual(fin, [...fin].sort((a, b) => a - b));
});

test('偷跑的人成績加罰秒，退賽的人排最後', () => {
  const st = run('race').standings();
  const hao = st.find((x) => x.r.t === 'HAO').r;
  assert.equal(PENALTY, 10);
  assert.ok(Math.abs(hao.total - hao.finish - 10) < 1e-9);   // 浮點相減，不能用 ===
  assert.equal(st.at(-1).r.t, 'WEI');
  assert.equal(st.at(-1).state, 'DNF');
});

test('設定頁帶過來的點：合法就用，順序錯、超出路線、太多就用預設', () => {
  assert.deepEqual(MARKS.map((m) => m.km), [1.5, 9.5, 17.5, 25.5]);
  assert.deepEqual(parseMarks('2,8.5,20', 65).map((m) => [m.name, m.km]), [['起點線', 2], ['S1', 8.5], ['終點線', 20]]);
  for (const bad of ['', '5', '9,3', '1,70', '1,x,9', '1,2,3,4,5,6,7,8']) assert.deepEqual(parseMarks(bad, 65).map((m) => m.km), [1.5, 9.5, 17.5, 25.5], bad);
});
