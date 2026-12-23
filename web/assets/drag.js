// 可拖動的面板（競速排名塔）：拖 handle 移動，位置記在這台裝置。小於 6 px 當成點擊，面板裡的列照樣點得到。
export function draggable(el, handle = el, key = `qiji:pos:${el.id}`) {
  handle.style.touchAction = 'none';
  handle.style.cursor = 'grab';
  let at = null;   // 使用者拖過的位置；沒拖過就照頁面自己的版面
  try { const p = JSON.parse(localStorage.getItem(key)); if (Array.isArray(p) && p.every(Number.isFinite)) at = p; } catch { /* 私密模式 */ }
  const place = () => {
    if (!at || !el.offsetWidth) return;
    const x = Math.max(0, Math.min(innerWidth - el.offsetWidth, at[0])), y = Math.max(0, Math.min(innerHeight - 40, at[1]));
    el.style.left = `${x}px`; el.style.top = `${y}px`; el.style.right = 'auto'; el.style.bottom = 'auto';
  };
  let sx, sy, ox, oy, id = null, moved = false;
  handle.addEventListener('pointerdown', (e) => {
    if (e.button || e.target.closest('button')) return;
    const r = el.getBoundingClientRect();
    sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top; id = e.pointerId; moved = false;
  });
  addEventListener('pointermove', (e) => {
    if (e.pointerId !== id) return;
    const dx = e.clientX - sx, dy = e.clientY - sy;
    if (!moved && Math.hypot(dx, dy) < 6) return;
    if (!moved) { moved = true; el.classList.add('dragging'); try { handle.setPointerCapture(id); } catch { /* 手指已經放開 */ } }
    at = [ox + dx, oy + dy];
    place();
  });
  const end = (e) => {
    if (e.pointerId !== id) return;
    id = null;
    if (!moved) return;
    el.classList.remove('dragging');
    try { localStorage.setItem(key, JSON.stringify(at.map(Math.round))); } catch { /* 私密模式 */ }
    // 拖完放開時不要觸發點擊。觸控拖完不會有 click，攔截器要自己撤掉，不然會吃掉使用者的下一次點擊
    const swallow = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
    addEventListener('click', swallow, { capture: true, once: true });
    setTimeout(() => removeEventListener('click', swallow, true), 50);
  };
  addEventListener('pointerup', end);
  addEventListener('pointercancel', end);
  addEventListener('resize', place);
  place();
  return { place, get moved() { return !!at; } };
}
