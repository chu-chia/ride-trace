// 競速的顯示邏輯（web/assets/race-core.js）與畫面外的頭像位置（edges.js）
import { test } from 'node:test';
import assert from 'node:assert/strict';
const R = await import('/assets/race-core.js');
const { edgeSpot, inFrontOf } = await import('/assets/edges.js');
const { pathOf } = await import('/assets/path.js');

test('計時進位：59.97 秒是 1:00.0，不是 0:60.0', () => {
  assert.deepEqual([59970, 59940, 5040, 3599960, -40, null].map((x) => R.fmtClock(x)), ['1:00.0', '0:59.9', '0:05.0', '1:00:00.0', '0:00.0', '--:--.-']);
  assert.equal(R.fmtClock(59500, 0), '1:00');
  assert.deepEqual([0, 3240, -1500, 59940, 59960, 65300, null].map(R.fmtDelta), ['+0.0', '+3.2', '−1.5', '+59.9', '+1:00.0', '+1:05.3', '']);
});

test('競速行程的下一步：賽道 → 起點線、終點線 → 都好了；一般行程不管', () => {
  const T = (kind, race) => ({ kind, race });
  assert.deepEqual([T('race'), T(undefined, 'tt'), T('race', 'race'), T(), null].map(R.isRace), [true, true, true, false, false]);
  assert.deepEqual([[T('race'), false], [T('race'), true], [T('race', 'tt'), true], [T('race', 'tt'), false], [T(undefined, 'race'), true], [T(), false]].map((a) => R.raceTodo(...a)),
    ['route', 'marks', null, 'route', null, null]);
});

test('起跑燈：每秒亮一顆，五顆全亮後等到燈滅', () => {
  const lights = 10_000, go = 16_500;
  assert.deepEqual([9_999, 10_000, 11_000, 14_000, 16_499].map((t) => R.lightsAt(lights, go, t).lit), [0, 1, 2, 5, 5]);
  assert.deepEqual(R.lightsAt(lights, go, 16_500), { lit: 0, out: true });
  assert.deepEqual(R.lightsAt(null, null, 1), { lit: 0, out: false });
});

test('對時：只留往返最快的那次', () => {
  const c = R.serverClock();
  c.sample(5_000, 1_000, 1_400);       // 往返 400 ms → 差 3800
  assert.equal(c.offset, 3_800);
  c.sample(5_100, 1_500, 1_520);       // 往返 20 ms → 差 3590
  assert.equal(c.offset, 3_590);
  c.sample(9_999, 2_000, 2_900);       // 比較慢，不採用
  assert.equal(c.offset, 3_590);
});

const row = (uid, state, o = {}) => ({ uid, state, pos: 1, km: 0, splits: [null, null], cut: [], total: null, t0: null, int: null, gap: null, ...o });

test('計時：完賽停住、騎乘中從自己的起點算、退賽和待發沒有', () => {
  assert.equal(R.elapsedOf(row('1', 'FIN', { total: 90_000, t0: 5 }), 1e9, 5), 90_000);
  assert.equal(R.elapsedOf(row('1', 'RUN', { t0: 1_000 }), 4_500, null), 3_500);
  assert.equal(R.elapsedOf(row('1', 'WAIT'), 4_500, 4_000), 500);
  assert.equal(R.elapsedOf(row('1', 'WAIT'), 4_500, null), null);
  assert.equal(R.elapsedOf(row('1', 'DNF', { t0: 1 }), 4_500, 1), null);
});

test('分段顏色：紫看後端記的全場最快，補記的不上色也不算進平均', () => {
  const rows = [row('1', 'RUN', { splits: [100, null] }), row('2', 'RUN', { splits: [100, null] }), row('3', 'RUN', { splits: [160, null] }), row('4', 'RUN', { splits: [1, null], cut: [1] })];
  assert.deepEqual(rows.map((x) => R.sectorTone(rows, { 1: { ms: 100, uid: '1' } }, 0, x)), ['p', 'g', 'y', 'c']);
  assert.equal(R.sectorTone(rows, {}, 1, rows[0]), '');
});

test('排名塔的差距文字', () => {
  assert.equal(R.gapText(row('1', 'RUN'), 'int'), '領先');
  assert.equal(R.gapText(row('1', 'FIN', { total: 60_000 }), 'gap'), '1:00.0');
  assert.equal(R.gapText(row('2', 'RUN', { pos: 2, int: 1_200, gap: 5_600 }), 'int'), '+1.2');
  assert.equal(R.gapText(row('2', 'RUN', { pos: 2, int: 1_200, gap: 5_600 }), 'gap'), '+5.6');
  assert.equal(R.gapText(row('2', 'RUN', { pos: 2, int: 1_200 }), 'int', true), '失聯');
  assert.equal(R.gapText(row('3', 'DNF', { pos: 3 }), 'int'), '退賽');
});

test('前後車與手機小排名塔', () => {
  const rows = ['a', 'b', 'c', 'd', 'e', 'f'].map((u, i) => row(u, i === 5 ? 'DNF' : 'RUN', { pos: i + 1, int: i * 1000 }));
  const n = R.neighbours(rows, 'e');
  assert.deepEqual([n.ahead.row.uid, n.ahead.ms, n.behind], ['d', 4000, null]);
  assert.equal(R.neighbours(rows, 'a').ahead, null);
  assert.equal(R.neighbours(rows, 'zz').me, null);
  assert.deepEqual(R.miniRows(rows, 'e').list.map((x) => x.uid), ['a', 'b', 'c', 'e']);
  assert.equal(R.miniRows(rows, 'e').gapAt, 3);
  assert.deepEqual(R.miniRows(rows, 'd').list.map((x) => x.uid), ['a', 'b', 'c', 'd']);
  assert.equal(R.miniRows(rows, 'd').gapAt, -1);
});

test('定位 1 秒一點：只在起跑到完賽之間', () => {
  const race = { mode: 'race', marks: [{ km: 1 }] }, tt = { mode: 'tt', marks: [{ km: 1 }] };
  assert.equal(R.wantsFastGps(race, row('1', 'WAIT'), 'grid', 1), false);
  assert.equal(R.wantsFastGps(race, row('1', 'WAIT'), 'lights', 1), true);
  assert.equal(R.wantsFastGps(race, row('1', 'RUN'), 'run', 1), true);
  assert.equal(R.wantsFastGps(race, row('1', 'FIN', { total: 5 }), 'run', 1), false);
  assert.equal(R.wantsFastGps(tt, row('1', 'WAIT', { km: 0.8 }), 'run', 1), true);
  assert.equal(R.wantsFastGps(tt, row('1', 'WAIT', { km: 0.2 }), 'run', 1), false);
  assert.equal(R.wantsFastGps(null, null, 'run', 1), false);
});

test('設定頁：點不能超過前後的點，新的點放在最長那段中間', () => {
  const m = [{ km: 1 }, { km: 4 }, { km: 9 }];
  assert.equal(R.clampMark(m, 1, 0.5, 10), 1.05);
  assert.equal(R.clampMark(m, 1, 12, 10), 8.95);
  assert.equal(R.clampMark(m, 0, -3, 10), 0.03);
  assert.equal(R.clampMark(m, 2, 99, 10), 9.97);
  assert.deepEqual(R.newMarkAt(m), { index: 2, km: 6.5 });
  assert.equal(R.newMarkAt(Array.from({ length: 7 }, (_, i) => ({ km: i }))), null);
  assert.equal(R.newMarkAt([{ km: 1 }, { km: 1.06 }]), null);
});

test('畫面外的頭像：四個方向貼在對的邊，永遠在可用範圍裡，疊到面板會讓開', () => {
  const area = { left: 8, right: 382, top: 120, bottom: 700 }, c = { x: 195, y: 500 };
  assert.deepEqual(edgeSpot(c, 0, area), { x: 195, y: 143 });
  assert.equal(edgeSpot(c, 90, area).x, 359);
  assert.equal(edgeSpot(c, -90, area).x, 31);
  assert.equal(Math.round(edgeSpot(c, 180, area).y), 677);
  for (let r = -180; r < 180; r += 7) for (const from of [c, { x: -400, y: 60 }, { x: 900, y: 1200 }]) {
    const p = edgeSpot(from, r, area);
    assert.ok(p.x >= 31 - 1e-6 && p.x <= 359 + 1e-6 && p.y >= 143 - 1e-6 && p.y <= 677 + 1e-6, `${r} 度跑出去了`);
  }
  const tower = { left: 8, right: 170, top: 130, bottom: 260 };
  assert.ok(edgeSpot({ x: 90, y: 500 }, 0, area, [tower]).y - 23 >= 260);
});

test('畫面外的判斷：平面沒有鏡頭後面；傾斜 60 度時，太後面的人算在鏡頭後面', () => {
  assert.equal(inFrontOf(1e6, 0, 1200), true);
  assert.equal(inFrontOf(1300, 60, 1200), true);    // 1300 × 0.866 = 1126 < 1140
  assert.equal(inFrontOf(1400, 60, 1200), false);
  assert.equal(inFrontOf(-5000, 80, 1200), true);   // 前面的人
});

test('折線工具：沿線位置與投影互為反函數', () => {
  const p = pathOf({ coords: [[121, 24], [121, 24.01], [121.01, 24.01]] });
  for (const s of [0, 300, 1112, 1500, p.total]) assert.ok(Math.abs(p.project(p.at(s)).s - s) < 1, `${s}`);
});
