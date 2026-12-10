// 網頁定位送出佇列：先補舊點再送新點、斷線保留、5xx 重試、4xx 丟掉、Traccar 正在回報時標記 dup（2567a29）
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { gpsQueue } from '/assets/gpsqueue.js';

let calls, replies;
const tick = () => new Promise((r) => setTimeout(r, 0));
beforeEach(() => {
  localStorage.clear();
  calls = []; replies = [];
  globalThis.fetch = async (url, opts) => {
    const body = JSON.parse(opts.body);
    calls.push(body.points.map((p) => p.ts));
    const r = replies.shift() ?? { status: 200, body: { accepted: body.points.length, dup: 0 } };
    if (r.throw) throw new TypeError('network');
    return { status: r.status, ok: r.status >= 200 && r.status < 300, json: async () => r.body ?? {} };
  };
});

const settle = async () => { for (let i = 0; i < 20; i++) await tick(); };

test('送成功就清空佇列，localStorage 也清掉', async () => {
  const q = gpsQueue('u');
  q.push({ ts: 1 });
  await settle();
  assert.deepEqual(calls, [[1]]);
  assert.equal(q.pending, 0);
  assert.equal(localStorage.getItem('qiji:gpsq:u'), '[]');
});

test('沒網路時點留在佇列（也留在 localStorage），恢復後照時間順序一起補傳', async () => {
  const states = [];
  const q = gpsQueue('u', { onChange: (s) => states.push(s) });
  replies.push({ throw: true });
  q.push({ ts: 1 });
  await settle();
  assert.equal(q.pending, 1);
  assert.equal(states.at(-1).error, '連不到伺服器');
  q.push({ ts: 2 });   // 這次 pump 還在 RETRY 計時中，但 push 會立刻再試一次
  await settle();
  assert.deepEqual(calls, [[1], [1, 2]]);
  assert.equal(q.pending, 0);
  assert.equal(states.at(-1).error, '');
});

test('重新整理後從 localStorage 接著補傳，舊點在新點前面', async () => {
  localStorage.setItem('qiji:gpsq:u', JSON.stringify([{ ts: 1 }, { ts: 2 }]));
  replies.push({ status: 503 });   // 開頁時第一次補傳失敗
  const q = gpsQueue('u');
  await settle();
  q.push({ ts: 3 });
  await settle();
  assert.deepEqual(calls, [[1, 2], [1, 2, 3]]);
  assert.equal(q.pending, 0);
});

test('5xx／429／408 保留重送；其他 4xx 丟掉那批，不卡住後面的點', async () => {
  for (const status of [500, 429, 408]) {
    localStorage.clear(); calls = []; replies = [{ status }];
    const q = gpsQueue('u');
    q.push({ ts: 1 });
    await settle();
    assert.equal(q.pending, 1, String(status));
  }
  localStorage.clear(); calls = []; replies = [{ status: 422 }];
  const states = [];
  const q = gpsQueue('u', { onChange: (s) => states.push(s) });
  q.push({ ts: 1 });
  await settle();
  assert.equal(q.pending, 0);
  assert.equal(states.at(-1).error, '有 1 筆被拒收（422）');
});

test('401 保留點並提示重新登入', async () => {
  replies.push({ status: 401 });
  const states = [];
  const q = gpsQueue('u', { onChange: (s) => states.push(s) });
  q.push({ ts: 1 });
  await settle();
  assert.equal(q.pending, 1);
  assert.equal(states.at(-1).error, '登入已過期，請重新登入（位置先留在手機上）');
});

test('一批最多 200 點，依序送完', async () => {
  localStorage.setItem('qiji:gpsq:u', JSON.stringify(Array.from({ length: 450 }, (_, i) => ({ ts: i }))));
  const q = gpsQueue('u');
  await settle();
  assert.deepEqual(calls.map((c) => [c[0], c.length]), [[0, 200], [200, 200], [400, 50]]);
  assert.equal(q.pending, 0);
});

test('超過 5000 點丟最舊的', async () => {
  replies = Array.from({ length: 6000 }, () => ({ throw: true }));
  const q = gpsQueue('u');
  for (let i = 0; i < 5003; i++) q.push({ ts: i });
  await settle();
  const kept = JSON.parse(localStorage.getItem('qiji:gpsq:u'));
  assert.equal(kept.length, 5000);
  assert.equal(kept[0].ts, 3);
  assert.equal(kept.at(-1).ts, 5002);
});

test('整批都被後端當重複（Traccar 正在回報）就標 dup，之後有收就取消（2567a29）', async () => {
  const states = [];
  const q = gpsQueue('u', { onChange: (s) => states.push(s) });
  replies.push({ status: 200, body: { accepted: 1, dup: 1 } });
  q.push({ ts: 1 });
  await settle();
  assert.equal(states.at(-1).dup, true);
  replies.push({ status: 200, body: { accepted: 1, dup: 0 } });
  q.push({ ts: 2 });
  await settle();
  assert.equal(states.at(-1).dup, false);
  assert.equal(states.at(-1).sent, 2);
});

test('壞掉的 localStorage 內容不會讓頁面掛掉', async () => {
  localStorage.setItem('qiji:gpsq:u', '{壞掉');
  assert.equal(gpsQueue('u').pending, 0);
  localStorage.setItem('qiji:gpsq:u', '{"a":1}');
  assert.equal(gpsQueue('u').pending, 0);
});
