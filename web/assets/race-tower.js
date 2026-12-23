// 排名塔（競速頁 race.js、回放 replay.js 共用）：標題列（可拖動、切換差距跟誰比）＋每位車手一列。
// 資料格式是 app/race.py standings 的 rows、best；回放的由 race-replay.js 算出同樣的格式。樣式在 race.css 的 .tw。
import { $, $$, esc, put } from '/assets/common.js';
import { draggable } from '/assets/drag.js';
import { gapText, sectorTone } from '/assets/race-core.js';

// user(uid)＝暱稱和顏色、me＝自己（標亮）、onPick＝點了某一列、posKey＝拖過的位置記在哪（兩頁版面不同，分開記）
export function raceTower(box, { user, me = null, onPick, posKey }) {
  box.innerHTML = '<div class="tw-head"><span class="r-title">排名</span><div class="sw" role="group" aria-label="差距跟誰比"><button type="button" data-k="int" aria-pressed="true">前車</button><button type="button" data-k="gap" aria-pressed="false">第一名</button></div></div><div class="tw-rows"></div>';
  const sw = $('.sw', box), list = $('.tw-rows', box);
  const rowEls = new Map(), seen = new Map(), upTill = new Map();
  let gapKey = 'int', last = null;
  sw.onclick = (e) => {
    const b = e.target.closest('button'); if (!b) return;
    gapKey = b.dataset.k;
    $$('button', sw).forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    if (last) render(last);
  };
  list.onclick = (e) => { const b = e.target.closest('.r-row'); if (b) onPick(b.dataset.uid); };

  // 每位車手一列只建一次，名次變了只改 --i：滑動動畫不會被打斷，點下去也一定點得到
  // n＝幾段、live＝開始比了沒、sel＝鏡頭跟著誰、lost(uid)＝失聯、flash＝名次上升要不要閃綠底（回放拖時間軸時不閃）
  function render(d) {
    last = d;
    const { rows, best, n, mode, live, sel = null, lost = () => false, flash = true } = d;
    list.style.setProperty('--n', rows.length);
    sw.hidden = mode === 'tt';   // 計時賽只跟第一名比
    rows.forEach((x, i) => {
      let el = rowEls.get(x.uid);
      if (!el || el.dataset.n !== String(n)) {
        el?.remove();
        el = document.createElement('button'); el.type = 'button'; el.dataset.uid = x.uid; el.dataset.n = n;
        el.innerHTML = `<span class="pos num"></span><i class="bar"></i><span class="nm"></span><span class="gap num"></span><span class="spd num"></span><span class="secs">${'<i class="r-sec"></i>'.repeat(n)}</span>`;
        list.append(el); rowEls.set(x.uid, el);
      }
      const u = user(x.uid);
      if (flash && live && seen.get(x.uid) > x.pos) upTill.set(x.uid, Date.now() + 1500);
      seen.set(x.uid, live ? x.pos : null);
      el.style.setProperty('--i', i); el.style.setProperty('--c', u.color);
      el.className = `r-row ${x.uid === me ? 'me' : ''} ${x.state === 'DNF' ? 'dnf' : ''} ${upTill.get(x.uid) > Date.now() ? 'up' : ''} ${sel === x.uid ? 'sel' : ''}`;
      const [pos, , nm, gap, spd, secs] = el.children;
      put(pos, live ? String(x.pos) : '–');
      put(nm, `${esc(u.nickname)}${x.pen ? ` <span class="r-badge pen">+${x.pen}</span>` : ''}${x.total != null ? ' <span class="r-badge fin">完賽</span>' : ''}`);
      put(gap, live ? gapText(x, mode === 'tt' ? 'gap' : gapKey, lost(x.uid)) : '');
      put(spd, x.state === 'RUN' && x.spd != null ? String(x.spd) : '');
      [...secs.children].forEach((s, k) => { s.className = `r-sec ${sectorTone(rows, best, k, x)}`; });
    });
    for (const [uid, el] of rowEls) if (!rows.some((x) => x.uid === uid)) { el.remove(); rowEls.delete(uid); }
  }
  const drag = draggable(box, $('.tw-head', box), posKey);
  return { render, get moved() { return drag.moved; } };
}
