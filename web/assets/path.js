// 折線與方位的共用工具（導航模式、競速）。座標都是 [經度, 緯度]，距離是公尺。
export const toRad = (d) => (d * Math.PI) / 180;
const toDeg = (r) => (r * 180) / Math.PI;
export const hav = (a, b) => { const dLat = toRad(b[1] - a[1]), dLon = toRad(b[0] - a[0]); const s = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a[1])) * Math.cos(toRad(b[1])) * Math.sin(dLon / 2) ** 2; return 6371000 * 2 * Math.asin(Math.sqrt(s)); };
export const brg = (a, b) => { const y = Math.sin(toRad(b[0] - a[0])) * Math.cos(toRad(b[1])); const x = Math.cos(toRad(a[1])) * Math.sin(toRad(b[1])) - Math.sin(toRad(a[1])) * Math.cos(toRad(b[1])) * Math.cos(toRad(b[0] - a[0])); return (toDeg(Math.atan2(y, x)) + 360) % 360; };
// 折線工具：沿線位置、投影（跟後端 worker 同一種算法：先在上次的附近找）
const PATHS = new WeakMap();
export function pathOf(r) {
  let p = PATHS.get(r); if (p) return p;
  const sh = r.coords, c = [0];
  for (let i = 1; i < sh.length; i++) c.push(c[i - 1] + hav(sh[i - 1], sh[i]));
  const total = c[c.length - 1];
  const sg = (x) => { let lo = 0, hi = c.length - 1; while (hi - lo > 1) { const m = (lo + hi) >> 1; if (c[m] <= x) lo = m; else hi = m; } return lo; };
  const at = (x) => { x = Math.max(0, Math.min(total, x)); const i = sg(x), j = Math.min(i + 1, sh.length - 1), L = c[j] - c[i] || 1, t = (x - c[i]) / L; return [sh[i][0] + (sh[j][0] - sh[i][0]) * t, sh[i][1] + (sh[j][1] - sh[i][1]) * t]; };
  const project = (pt, hint) => {
    const kx = 111320 * Math.cos(toRad(pt[1])), ky = 110540;
    const scan = (lo, hi) => { let b = [Infinity, 0, 0]; for (let i = Math.max(0, lo); i < Math.min(sh.length - 1, hi); i++) {
      const ax = (sh[i][0] - pt[0]) * kx, ay = (sh[i][1] - pt[1]) * ky, dx = (sh[i + 1][0] - pt[0]) * kx - ax, dy = (sh[i + 1][1] - pt[1]) * ky - ay;
      const L2 = dx * dx + dy * dy, t = L2 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / L2)) : 0, px = ax + t * dx, py = ay + t * dy, d = px * px + py * py;
      if (d < b[0]) b = [d, i, t]; } return b; };
    let b = hint != null ? scan(hint - 60, hint + 160) : [Infinity, 0, 0];
    if (b[0] > 300 * 300) b = scan(0, sh.length);
    return { s: c[b[1]] + (c[b[1] + 1] - c[b[1]]) * b[2], off: Math.sqrt(b[0]), i: b[1] };
  };
  // 後端的 km 是用完整形狀算的、這裡的座標有抽稀：用比例換算，轉彎位置才對得上
  const scale = r.cum_km?.length ? total / Math.max(1, r.cum_km.at(-1) * 1000) : 1;
  p = { route: r, shape: sh, cum: c, total, at, project, scale };
  PATHS.set(r, p);
  return p;
}
