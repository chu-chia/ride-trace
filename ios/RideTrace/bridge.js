// App 在每一頁載入前放進去：網頁看到 window.qijiApp 就知道自己在 App 裡（web/assets/native.js）。
(() => {
  const call = (cmd, args = {}) => window.webkit.messageHandlers.qiji.postMessage({ cmd, ...args });
  Object.defineProperty(window, 'qijiApp', { value: Object.freeze({ call }) });
  // 規劃頁「從我的位置出發」：用 App 的定位權限，不要再跳一次「網站想取得你的位置」
  navigator.geolocation.getCurrentPosition = (ok, fail) => {
    call('locate').then((p) => {
      if (p.denied) fail?.({ code: 1, message: '沒有定位權限' });
      else if (p.latitude == null) fail?.({ code: 2, message: '暫時抓不到位置' });
      else ok({ coords: p, timestamp: p.timestamp });
    });
  };
})();
