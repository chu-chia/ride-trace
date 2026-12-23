// iPhone App 的橋接：瀏覽器裡不能有任何影響；App 裡的通知卡文字與按鈕
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { native, onNative, notifyCard } from '/assets/native.js';

test('瀏覽器裡沒有 qijiApp：native 是 null，也不監聽 App 事件', () => {
  assert.equal(native, null);
  let got = 0;
  onNative(() => { got += 1; });
  globalThis.__fire('qiji:native', { detail: {} });
  assert.equal(got, 0);
});

test('App 裡：狀態事件送得到', async () => {
  globalThis.qijiApp = { call: async () => ({}) };
  const m = await import(new URL('../assets/native.js?in-app', import.meta.url));
  const seen = [];
  m.onNative((s) => seen.push(s));
  globalThis.__fire('qiji:native', { detail: { tracking: true } });
  delete globalThis.qijiApp;
  assert.deepEqual(seen, [{ tracking: true }]);
});

test('通知卡：允許、被關、還沒問，各自對到一個動作', () => {
  assert.deepEqual(['granted', 'denied', 'ask', undefined].map((k) => { const c = notifyCard(k); return [c.cmd, c.ok]; }),
    [['testNotify', true], ['settings', false], ['askNotify', false], ['', false]]);
});
