// 前端邏輯測試的共用環境：node --test --import ./web/tests/setup.mjs
// 1. 把網頁裡的絕對路徑 '/assets/x.js' 對到 web/assets/x.js
// 2. 放最小的瀏覽器替身（document、localStorage、location…），讓 common.js 這類有頂層副作用的模組能載入。
//    替身不模擬畫面；要測版面的用 scripts/ci/layout.py（無頭 Chrome）。
import { registerHooks } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const ASSETS = path.resolve(import.meta.dirname, '../assets');
registerHooks({
  resolve(spec, ctx, next) {
    if (spec.startsWith('/assets/')) return { url: pathToFileURL(path.join(ASSETS, spec.slice(8))).href, format: 'module', shortCircuit: true };
    return next(spec, ctx);
  },
  load(url, ctx, next) {
    if (url.startsWith(pathToFileURL(ASSETS).href)) return { ...next(url, ctx), format: 'module' };
    return next(url, ctx);
  },
});

// 什麼都接受的物件：屬性、呼叫都回傳自己（給不關心結果的 DOM 呼叫用）
const sink = new Proxy(function () {}, {
  get: (_t, k) => (k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : k === Symbol.iterator ? [][Symbol.iterator] : sink),
  apply: () => sink,
  construct: () => sink,
  set: () => true,
});

class MemStorage {
  #m = new Map();
  getItem(k) { return this.#m.has(k) ? this.#m.get(k) : null; }
  setItem(k, v) { this.#m.set(k, String(v)); }
  removeItem(k) { this.#m.delete(k); }
  clear() { this.#m.clear(); }
}

const listeners = new Map();
const on = (t, f) => { if (!listeners.has(t)) listeners.set(t, []); listeners.get(t).push(f); };
globalThis.__fire = (t, e = {}) => (listeners.get(t) || []).forEach((f) => f(e));

const loc = new URL('https://ride.test/');
globalThis.location = {
  get href() { return loc.href; }, get origin() { return loc.origin; }, get pathname() { return loc.pathname; },
  get search() { return loc.search; }, replace: (u) => { globalThis.__replaced = u; }, assign: () => {},
};
globalThis.__setLocation = (u) => { const n = new URL(u, loc); loc.href = n.href; };
globalThis.history = { length: 1, back: () => { globalThis.__back = true; } };

const doc = new Proxy({
  referrer: '', readyState: 'complete', visibilityState: 'visible', activeElement: null,
  addEventListener: on, removeEventListener: () => {},
  querySelector: () => null, querySelectorAll: () => [],
  createElement: () => sink, createElementNS: () => sink,
  documentElement: sink, body: sink, head: sink,
}, { get: (t, k) => (k in t ? t[k] : sink), set: (t, k, v) => { t[k] = v; return true; } });
globalThis.document = doc;
globalThis.window = globalThis;
globalThis.addEventListener = on;
globalThis.removeEventListener = () => {};
globalThis.localStorage = new MemStorage();
globalThis.sessionStorage = new MemStorage();
globalThis.matchMedia = () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} });
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
globalThis.innerWidth = 390; globalThis.innerHeight = 844;
globalThis.requestAnimationFrame = (f) => setTimeout(() => f(performance.now()), 16);
globalThis.cancelAnimationFrame = clearTimeout;
for (const k of ['ResizeObserver', 'MutationObserver', 'IntersectionObserver']) globalThis[k] = class { observe() {} unobserve() {} disconnect() {} };
Object.defineProperty(globalThis, 'navigator', { value: { onLine: true, userAgent: 'node', maxTouchPoints: 0 }, configurable: true });
globalThis.isSecureContext = false;
globalThis.screen = sink;
globalThis.visualViewport = sink;
globalThis.devicePixelRatio = 2;
