// 畫面外的人：頭像圓圈貼在畫面邊緣，小箭頭指向他的方向，點一下看他在哪。導航模式（nav.js）和競速戰情室（race.js）共用。
import { esc, initialOf } from '/assets/common.js';
import { hav, brg, toRad } from '/assets/path.js';

const SIZE = 46;     // 圓圈加箭頭佔的大小
const ARROW = '<svg viewBox="0 0 16 16"><path d="M8 1l6 13-6-3.5L2 14z" fill="currentColor"/></svg>';

// 目前看得到的面板位置（給 blocks 用）：收起來的、透明的不算
export const visibleRects = (selectors) => selectors.map((q) => document.querySelector(q))
  .filter((el) => el && !el.classList.contains('nv-hidden') && getComputedStyle(el).display !== 'none' && getComputedStyle(el).opacity !== '0')
  .map((el) => el.getBoundingClientRect()).filter((r) => r.width && r.height);

// 圓圈要放在哪：從 from（畫面座標）往 rel 度（0＝畫面正上方）的方向，走到 area 的邊；疊到面板就讓開。純計算，有測試
export function edgeSpot(from, rel, area, blocks = [], size = SIZE) {
  const h = size / 2, dx = Math.sin(toRad(rel)), dy = -Math.cos(toRad(rel));
  const x0 = Math.max(area.left + h, Math.min(area.right - h, from.x)), y0 = Math.max(area.top + h, Math.min(area.bottom - h, from.y));
  const tx = dx > 1e-3 ? (area.right - h - x0) / dx : dx < -1e-3 ? (area.left + h - x0) / dx : Infinity;
  const ty = dy > 1e-3 ? (area.bottom - h - y0) / dy : dy < -1e-3 ? (area.top + h - y0) / dy : Infinity;
  const t = Math.max(0, Math.min(tx, ty)), x = x0 + dx * t;
  let y = y0 + dy * t;
  // 疊到按鈕就往上推到它上面；畫面上半部的面板（工具列、排名塔）推到下面
  for (let k = 0; k < 4; k++) {
    const hit = blocks.find((r) => x + h > r.left - 4 && x - h < r.right + 4 && y + h > r.top - 4 && y - h < r.bottom + 4);
    if (!hit) break;
    y = hit.top < (area.top + area.bottom) / 2 && hit.bottom < innerHeight / 2 ? hit.bottom + h + 6 : hit.top - h - 6;
  }
  return { x, y };
}

// 傾斜時在鏡頭後面的人，投影出來的位置是反的，可能剛好落在畫面裡：先看他是不是在鏡頭前面。
// 鏡頭離畫面中心 d 像素、傾斜 θ：從中心往後 g 像素的地面點，要 g × sinθ < d 才在鏡頭前面
export const inFrontOf = (backPx, pitch, d) => backPx * Math.sin(toRad(pitch)) < d * 0.95;
function inFront(map) {
  const c = map.getCenter(), o = [c.lng, c.lat], b = map.getBearing(), pitch = map.getPitch();
  const mpp = (40075016.7 * Math.cos(toRad(c.lat))) / (512 * 2 ** map.getZoom()), d = 1.5 * map.getContainer().clientHeight;   // MapLibre 視角 36.87°：距離＝1.5 倍高
  return (pos) => inFrontOf((-Math.cos(toRad(brg(o, pos) - b)) * hav(o, pos)) / mpp, pitch, d);
}

// box：放圓圈的容器（.nv-edges）。每一格呼叫 update：
//   origin 鏡頭看著誰的位置、items [{ uid, name, color, pos, state: 'ok'|'sos'|'lost', tag }]、area 可用範圍、blocks 要讓開的面板
export function edgeBadges(box, { onPick }) {
  const els = new Map();
  const drop = (uid) => { els.get(uid)?.remove(); els.delete(uid); };
  function make(it) {
    const el = document.createElement('button');
    el.type = 'button'; el.className = 'nv-edge';
    el.innerHTML = `<div class="nv-av" style="background:${esc(it.color)}">${esc(initialOf(it.name))}</div>${ARROW}<em></em>`;
    el.setAttribute('aria-label', `${it.name}，在畫面外，點一下看他在哪`);
    el.onclick = () => onPick(it.uid);
    box.append(el); els.set(it.uid, el);
    return el;
  }
  function update({ map, origin, items, area, blocks = [] }) {
    const from = map.project(origin), bearing = map.getBearing(), seen = new Set(), see = inFront(map);
    for (const it of items) {
      seen.add(it.uid);
      const p = map.project(it.pos), rel = ((brg(origin, it.pos) - bearing + 540) % 360) - 180;
      const inside = see(it.pos) && p.x > area.left + 12 && p.x < area.right - 12 && p.y > area.top + 40 && p.y < area.bottom;
      let el = els.get(it.uid);
      if (inside) { if (el) el.style.display = 'none'; continue; }
      el ||= make(it);
      el.style.display = '';
      el.classList.toggle('sos', it.state === 'sos');
      el.firstChild.className = `nv-av ${it.state === 'sos' ? 'av-sos' : it.state === 'lost' ? 'av-lost' : ''}`;
      if (el.lastChild.textContent !== (it.tag || '')) el.lastChild.textContent = it.tag || '';
      const { x, y } = edgeSpot(from, rel, area, blocks);
      el.style.transform = `translate(${Math.round(x - 17)}px,${Math.round(y - 17)}px)`;
      const a = ((rel % 360) + 360) % 360;
      el.classList.toggle('tag-l', a > 80 && a < 180);   // 箭頭指右下：名次換到左下，不要蓋住箭頭
      el.querySelector('svg').style.transform = `rotate(${Math.round(rel)}deg) translateY(-22px)`;
    }
    for (const uid of [...els.keys()]) if (!seen.has(uid)) drop(uid);
  }
  return { update, clear: () => [...els.keys()].forEach(drop) };
}
