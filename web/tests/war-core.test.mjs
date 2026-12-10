// 戰情室共用邏輯（war-core.js）：騎士狀態詞、抵達判斷、路線投影
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { riderStatus, arrivedAt, isOff, routeKm, recentSpeed, trailsGeo } from '/assets/war-core.js';

const now = () => Date.now();

test('騎士狀態詞（UX-29）：抵達優先於訊號弱，很久沒回報寫停止回報', () => {
  assert.deepEqual(riderStatus({ status: 'done' }, false, 'info'), ['已結束', 'muted']);
  assert.deepEqual(riderStatus({ status: 'lost' }, false, 'info'), ['失聯', 'crit']);
  assert.deepEqual(riderStatus({}, false, 'info'), ['尚未回報', 'muted']);
  assert.deepEqual(riderStatus({ lat: 25, seen: now() - 60_000, speed: 10 }, true, 'info'), ['已抵達終點', 'ok']);   // 安靜 30 秒以上
  assert.deepEqual(riderStatus({ lat: 25, seen: now(), speed: 1 }, true, 'info'), ['已抵達終點', 'ok']);           // 剛回報但停著
  assert.deepEqual(riderStatus({ lat: 25, seen: now(), speed: 10 }, true, 'info'), ['騎乘中', 'ok']);              // 還在動
  assert.deepEqual(riderStatus({ lat: 25, status: 'lost', seen: now() - 120_000 }, false, 'info'), ['失聯（2 分前）', 'crit']);
  assert.deepEqual(riderStatus({ lat: 25, seen: now() - 11 * 60_000 }, false, 'info'), ['停止回報（11 分前）', 'muted']);
  assert.deepEqual(riderStatus({ lat: 25, seen: now() - 40_000, speed: 10 }, false, 'info'), ['訊號弱', 'warn']);
  assert.deepEqual(riderStatus({ lat: 25, seen: now(), speed: 1 }, false, 'info'), ['停車', 'info']);
  assert.deepEqual(riderStatus({ lat: 25, seen: now(), speed: 1 }, false, ''), ['停車', '']);
});

test('不在線：比狀態詞開頭（後面可能帶時間）', () => {
  for (const s of ['已結束', '失聯（2 分前）', '尚未回報', '停止回報（11 分前）', '已抵達終點']) assert.equal(isOff(s), true, s);
  for (const s of ['騎乘中', '停車', '訊號弱']) assert.equal(isOff(s), false, s);
});

test('抵達：離終點 300 公尺內', () => {
  const route = { cum_km: [0, 5, 10] };
  assert.equal(arrivedAt(route, { km: 9.7 }), true);
  assert.equal(arrivedAt(route, { km: 9.69 }), false);
  assert.equal(arrivedAt(route, undefined), false);
  assert.equal(arrivedAt(null, { km: 10 }), false);
  assert.equal(arrivedAt(route, { km: '' }), false);
});

test('路線投影：投到最近的線段，沒有路線回 null', () => {
  // 東西向直線 0.01 度一段（約 1 km）
  const route = { coords: [[121.0, 25], [121.01, 25], [121.02, 25]], cum_km: [0, 1, 2] };
  const r9 = (x) => Math.round(x * 1e9) / 1e9;   // 經緯度相減的浮點誤差（0.49999999999929）
  assert.equal(routeKm(route, 121.0, 25), 0);
  assert.equal(r9(routeKm(route, 121.005, 25.001)), 0.5);
  assert.equal(r9(routeKm(route, 121.015, 24.999)), 1.5);
  assert.equal(routeKm(route, 121.05, 25), 2);     // 超出終點夾在終點
  assert.equal(routeKm(route, 120.9, 25), 0);      // 起點前夾在起點
  assert.equal(routeKm(null, 121, 25), null);
  assert.equal(routeKm({ coords: [] }, 121, 25), null);
});

test('近期速度：10 分鐘內動態點 ≥ 3 個用它們平均，否則用整趟平均', () => {
  const t = now();
  assert.equal(recentSpeed({ recent: [{ at: t, kmh: 30 }, { at: t, kmh: 40 }, { at: t, kmh: 50 }], u: { stats: { avg_kmh: 9 } } }), 40);
  assert.equal(recentSpeed({ recent: [{ at: t, kmh: 30 }, { at: t, kmh: 2 }, { at: t - 11 * 60_000, kmh: 50 }], u: { stats: { avg_kmh: 9 } } }), 9);
  assert.equal(recentSpeed({ recent: [], u: {} }), null);
});

test('軌跡 GeoJSON：少於兩點不畫，目前位置接在尾巴', () => {
  const members = new Map([
    ['a', { u: { color: '#f00' }, trail: [[1, 1], [2, 2]], pos: [3, 3] }],
    ['b', { u: { color: '#0f0' }, trail: [[1, 1]], pos: null }],
  ]);
  const g = trailsGeo(members);
  assert.equal(g.features.length, 1);
  assert.deepEqual(g.features[0].geometry.coordinates, [[1, 1], [2, 2], [3, 3]]);
  assert.equal(g.features[0].properties.color, '#f00');
});
