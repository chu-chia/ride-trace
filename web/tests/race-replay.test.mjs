// 回放排名塔的計算（web/assets/race-replay.js）：任何時間點的名次、差距、分段，播到最後等於正式成績
import test from 'node:test';
import assert from 'node:assert/strict';
const { raceReplay, kmAt, timeAt } = await import('/assets/race-replay.js');

const GO = 1_700_000_000_000, S = 1000;
const MARKS = [{ km: 1 }, { km: 3 }, { km: 5 }];   // 起點線、S1、終點線
const curve = (...pts) => pts.map(([s, km]) => [GO + s * S, km]);
const cross = (...c) => c.map(([i, s, ms, cut = false]) => [i, GO + s * S, ms, cut]);
const rider = (uid, x) => ({ uid, t0: GO, total: null, pen: 0, cross: [], curve: [], out: null, ...x });
const race = (riders, mode = 'race', start = GO) => raceReplay({ mode, marks: MARKS, start, riders });
const uids = (r) => r.rows.map((x) => x.uid);
const of = (r, uid) => r.rows.find((x) => x.uid === uid);

// 1 號：100 秒到 S1、200 秒完賽。2 號：前半較慢（125 秒到 S1）、後半較快（205 秒完賽）
const ONE = rider('1', { total: 200_000, cross: cross([1, 100, 100_000], [2, 200, 100_000]), curve: curve([0, 1], [100, 3], [200, 5]) });
const TWO = rider('2', { total: 205_000, cross: cross([1, 125, 125_000], [2, 205, 80_000]), curve: curve([0, 1], [125, 3], [205, 5]) });

test('曲線：時間和里程互相內插，沒騎到的里程沒有時間', () => {
  const c = curve([0, 1], [100, 3], [130, 3], [200, 5]);
  assert.equal(kmAt(c, GO + 50 * S), 2);
  assert.equal(kmAt(c, GO - 5 * S), 1);
  assert.equal(kmAt(c, GO + 999 * S), 5);
  assert.equal(timeAt(c, 2), GO + 50 * S);
  assert.equal(timeAt(c, 3), GO + 130 * S);      // 停在 3 公里：算離開的時間，跟後端的 ZSET 查法一樣
  assert.equal(timeAt(c, 5.1), null);
  assert.equal(kmAt([], GO), null);
  assert.equal(timeAt([], 1), null);
});

test('起跑前全部待發，不會先洩漏名次', () => {
  const r = race([TWO, ONE]).at(GO - 1);
  assert.deepEqual(r.rows.map((x) => [x.uid, x.state, x.total, x.int, x.gap]), [['2', 'WAIT', null, null, null], ['1', 'WAIT', null, null, null]]);
  assert.deepEqual(r.best, {});
});

test('同時出發：差距＝晚幾秒騎到同一個地方，分段和全場最快到了才出現', () => {
  const R = race([TWO, ONE]);
  const a = R.at(GO + 50 * S);                   // 1 號在 2.0 km、2 號在 1.8 km（1 號 40 秒時經過）
  assert.deepEqual(uids(a), ['1', '2']);
  assert.deepEqual([of(a, '2').int, of(a, '2').gap, of(a, '1').gap], [10_000, 10_000, null]);
  assert.deepEqual(of(a, '1').splits, [null, null]);
  const b = R.at(GO + 130 * S);
  assert.deepEqual([of(b, '1').splits, of(b, '2').splits], [[100_000, null], [125_000, null]]);
  assert.deepEqual(b.best, { 1: { ms: 100_000, uid: '1' } });
});

test('播到最後就是正式成績，第 2 段最快換人', () => {
  const R = race([TWO, ONE]), r = R.at(R.end);
  assert.equal(R.end, GO + 205 * S);
  assert.deepEqual(r.rows.map((x) => [x.pos, x.uid, x.state, x.total, x.int, x.gap]), [[1, '1', 'FIN', 200_000, null, null], [2, '2', 'FIN', 205_000, 5000, 5000]]);
  assert.deepEqual(r.best, { 1: { ms: 100_000, uid: '1' }, 2: { ms: 80_000, uid: '2' } });
});

test('偷跑罰秒：先過線的人加完罰秒排後面', () => {
  const pen = { ...ONE, pen: 10, total: 210_000 };
  const R = race([pen, TWO]);
  assert.deepEqual(uids(R.at(GO + 202 * S)), ['1', '2']);     // 2 號還沒過線
  assert.deepEqual(R.at(R.end).rows.map((x) => [x.uid, x.total, x.pen, x.gap]), [['2', 205_000, 0, null], ['1', 210_000, 10, 5000]]);
});

test('並排抖動 8 公尺內不換位；跳到某個時間和一路播過去的名次一樣', () => {
  const a = rider('1', { curve: curve([0, 1], [10, 1.2], [20, 1.4], [60, 2]) });
  const b = rider('2', { curve: curve([0, 1], [10, 1.195], [20, 1.406], [30, 1.6], [60, 2.3]) });   // 20 秒時領先 6 m，不換；之後才真的超過
  const R = race([a, b]);
  assert.deepEqual(uids(R.at(GO + 20 * S)), ['1', '2']);
  assert.deepEqual([of(R.at(GO + 20 * S), '2').int], [0]);                                          // 前車還沒到我這裡：差距 0
  assert.deepEqual(uids(R.at(GO + 30 * S)), ['2', '1']);
  assert.deepEqual(uids(R.at(GO + 20 * S)), ['1', '2']);                                            // 往回拖也一樣
});

test('退賽：離開的時間之後排到最後，里程停在那裡', () => {
  const quit = rider('3', { curve: curve([0, 1], [40, 2]), out: GO + 40 * S });
  const none = rider('4', { t0: null, out: GO });
  const R = race([none, quit, ONE]);
  assert.deepEqual(R.at(GO + 30 * S).rows.map((x) => [x.uid, x.state]), [['3', 'RUN'], ['1', 'RUN'], ['4', 'DNF']]);
  const r = R.at(GO + 100 * S);
  assert.deepEqual(r.rows.map((x) => [x.uid, x.state, x.pos]), [['1', 'RUN', 1], ['3', 'DNF', 2], ['4', 'DNF', 3]]);
  assert.equal(of(r, '3').km, 2);
});

test('沒有沿路線通過（補記）的分段照樣顯示，但不算全場最快', () => {
  const x = { ...ONE, cross: cross([1, 100, 100_000, true], [2, 200, 100_000]) };
  const r = race([x]).at(GO + 100 * S);
  assert.deepEqual([r.rows[0].splits, r.rows[0].cut, r.best], [[100_000, null], [1], {}]);
});

test('計時賽：不管誰先出發，比同一個地方的用時', () => {
  // 1 號 0 秒出發、200 秒騎完；2 號 60 秒才出發，但比較快（160 秒騎完）
  const late = rider('2', { t0: GO + 60 * S, total: 160_000, cross: cross([1, 140, 80_000], [2, 220, 80_000]), curve: curve([60, 1], [140, 3], [220, 5]) });
  const R = race([ONE, late], 'tt');
  assert.deepEqual(R.at(GO + 30 * S).rows.map((x) => [x.uid, x.state]), [['1', 'RUN'], ['2', 'WAIT']]);
  const mid = R.at(GO + 100 * S);                // 2 號騎 40 秒到 2.0 km；1 號到那裡用了 50 秒
  assert.deepEqual(mid.rows.map((x) => [x.uid, x.gap]), [['2', null], ['1', 10_000]]);
  assert.deepEqual(R.at(R.end).rows.map((x) => [x.uid, x.total, x.gap]), [['2', 160_000, null], ['1', 200_000, 40_000]]);
});
