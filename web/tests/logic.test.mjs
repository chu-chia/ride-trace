// 前端純邏輯：修過的 bug 寫成測試（commit 編號寫在測試名稱或註解）
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { initialOf, inkOn, isWeak, speedState, fmtGap, parkedJitter, dur, pad2, esc } from '/assets/common.js';
import { trailChangeDetector } from '/assets/trail-change.js';
import { canGoBack } from '/assets/back.js';

test('頭像字：暱稱第一個字、英文大寫、結尾數字取最後兩位（33d8b37）', () => {
  assert.equal(initialOf('克勞德團長'), '克');
  assert.equal(initialOf('jerry'), 'J');
  assert.equal(initialOf('車手07'), '07');
  assert.equal(initialOf('測試123'), '23');
  assert.equal(initialOf('  阿偉'), '阿');
  assert.equal(initialOf(''), '?');
  assert.equal(initialOf('🏍️騎士'), '🏍');   // 用 Array.from，不會切出半個 surrogate
});

test('代表色上的字色：白字對比 ≥ 3:1 才用白字', () => {
  assert.equal(inkOn('#d9500f'), '#fff');
  assert.equal(inkOn('#000000'), '#fff');
  assert.equal(inkOn('#ffd60a'), '#1d1d1f');
  assert.equal(inkOn('#ffffff'), '#1d1d1f');
  assert.equal(inkOn('壞掉'), '#fff');   // 看不懂的顏色當成黑底
});

test('隊伍狀態：1 km/h 以下停車中、1～5 慢行、5 以上騎乘中（6748400）', () => {
  assert.equal(speedState(0), 'rest');
  assert.equal(speedState(0.99), 'rest');
  assert.equal(speedState(1), 'slow');
  assert.equal(speedState(4), 'slow');   // 以前寫「停車中」
  assert.equal(speedState(4.99), 'slow');
  assert.equal(speedState(5), 'ride');
});

test('訊號弱：停著 3 分鐘、移動中 30 秒沒新點（4421391）', () => {
  const now = Date.now();
  assert.equal(isWeak({ seen: now - 170_000, speed: 0 }), false);
  assert.equal(isWeak({ seen: now - 190_000, speed: 0 }), true);
  assert.equal(isWeak({ seen: now - 25_000, speed: 10 }), false);   // 36 km/h
  assert.equal(isWeak({ seen: now - 35_000, speed: 10 }), true);
  assert.equal(isWeak({ ts: now - 35_000, speed: 1 }), false);      // 沒有 seen 用 ts；3.6 km/h 算停著
});

test('隊友距離文字：30 公尺內「就在你附近」（933c526）', () => {
  assert.equal(fmtGap(0), '就在你附近');
  assert.equal(fmtGap(29.9), '就在你附近');
  assert.equal(fmtGap(-29.9), '就在你附近');
  assert.equal(fmtGap(30), '前 30 公尺');
  assert.equal(fmtGap(-144), '後 140 公尺');
  assert.equal(fmtGap(999), '前 1000 公尺');
  assert.equal(fmtGap(1000), '前 1.0 公里');
  assert.equal(fmtGap(-12_345), '後 12.3 公里');
});

test('停車時圖釘不跳：最近 3 點速度中位數 < 6 km/h 且離錨點 < 30 m（b6e5159、c6e2fc7）', () => {
  const lat = 25.04, lon = 121.56;
  const kx = Math.cos((lat * Math.PI) / 180) * 111320;
  const m = { to: [lon, lat], recent: [{ kmh: 0 }, { kmh: 50 }, { kmh: 1 }] };
  assert.equal(parkedJitter(m, lon + 20 / kx, lat), true);    // 中位數 1，20 m：當成飄移
  assert.equal(parkedJitter(m, lon + 40 / kx, lat), false);   // 40 m：真的移動
  assert.equal(parkedJitter({ ...m, recent: [{ kmh: 0 }, { kmh: 30 }, { kmh: 40 }] }, lon, lat), false);  // 中位數 30
  assert.equal(parkedJitter({ lastTarget: [lon, lat], recent: [{ kmh: 2 }] }, lon, lat + 10 / 110540), true);  // 行程頁用 lastTarget
  assert.equal(parkedJitter({ recent: [{ kmh: 0 }] }, lon, lat), false);   // 沒有錨點
  assert.equal(parkedJitter({ to: [lon, lat], recent: [] }, lon, lat), false);  // 沒有速度
});

test('時間格式', () => {
  assert.equal(dur(0), '0:00');
  assert.equal(dur(-5000), '0:00');
  assert.equal(dur(3_599_999), '0:59');
  assert.equal(dur(3_600_000 * 25 + 60_000), '25:01');
  assert.equal(pad2(7), '07');
  assert.equal(esc('<a href="x">&</a>'), '&lt;a href=&quot;x&quot;&gt;&amp;&lt;/a&gt;');
  assert.equal(esc(null), '');
});

test('軌跡變化偵測：停車時同一份資料不重建，換陣列、加點、改位置、改顏色才重建', () => {
  const changed = trailChangeDetector();
  const trail = [[121.5, 25.0], [121.6, 25.1]];
  const m = { u: { color: '#f00' }, trail, pos: [121.6, 25.1] };
  const members = new Map([['a', m]]);
  assert.equal(changed(members), true);
  assert.equal(changed(members), false);
  trail.push([121.7, 25.2]);
  assert.equal(changed(members), true);
  m.pos = [121.71, 25.2];
  assert.equal(changed(members), true);
  m.u.color = '#0f0';
  assert.equal(changed(members), true);
  m.trail = [...trail];   // 長度、頭尾都一樣但換了一份陣列（重新載入）
  assert.equal(changed(members), true);
  assert.equal(changed(members), false);
  changed.reset();
  assert.equal(changed(members), true);
});

test('返回鈕：上一頁是本站、不是登入頁、不是同一頁才 back', () => {
  history.length = 3;
  __setLocation('/trip?id=1');
  const ref = (u) => { document.referrer = u ? new URL(u, location.origin).href : ''; };
  ref('/'); assert.equal(canGoBack(), true);
  ref('/login'); assert.equal(canGoBack(), false);
  ref('/w/abc'); assert.equal(canGoBack(), false);
  ref('/trip?id=1'); assert.equal(canGoBack(), false);
  ref('/trip?id=2'); assert.equal(canGoBack(), true);
  ref('https://evil.test/'); assert.equal(canGoBack(), false);
  ref(''); assert.equal(canGoBack(), false);
  ref('/war?id=1'); assert.equal(canGoBack((r) => r.pathname === '/plan'), false);
  history.length = 1; ref('/'); assert.equal(canGoBack(), false);
});
