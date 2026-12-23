// iPhone App（ios/）：在 App 裡打開網頁時，App 會先放好 window.qijiApp。瀏覽器裡 native 是 null，一切照舊。
// 定位、補傳、通知由 App 做（切到背景時網頁會被 iOS 暫停），網頁只負責按開始、停止和顯示狀態。
// 狀態：{tracking, uid, trip, fixed, pending, sent, error, dup, acc, denied, reduced, notify: 'granted'|'denied'|'ask'}
export const native = globalThis.qijiApp ?? null;
if (native) document.documentElement.classList.add('in-app');   // app.css：data-web-only／data-app-only 靠它切換

/** App 每次狀態有變就通知；回到畫面上時也會補一次 */
export function onNative(fn) {
  if (native) addEventListener('qiji:native', (e) => fn(e.detail));
}

// 通知卡（取代 Web Push 那張）：App 自己跳通知，不用訂閱
export function notifyCard(notify) {
  const say = {
    granted: ['騎乘中鎖螢幕、切到別的 App，下面這些事會跳通知。沒有在回報位置時不會跳。', 'testNotify', '5 秒後送一則測試'],
    denied: ['通知被關掉了，隊友按 SOS 你不會知道。', 'settings', '到設定打開'],
    ask: ['還沒允許通知，隊友按 SOS 你不會知道。', 'askNotify', '允許通知'],
  }[notify] ?? ['', '', ''];
  return { text: say[0], cmd: say[1], button: say[2], ok: notify === 'granted' };
}
