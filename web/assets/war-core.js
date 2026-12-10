// 戰情室共用邏輯：war.js（電腦、手機橫向）和 war-m.js（手機直拿）原本各寫一份、逐字相同的部分。
// 這裡只放「資料進、結果出」的函式（行程狀態 S、地圖由呼叫端傳進來），版面與鏡頭各自留在原檔。
import { ago, isWeak, api } from '/assets/common.js';

export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
export const numeric = (v) => v != null && v !== '' && Number.isFinite(+v);
const seenAt = (s) => +s.seen || +s.ts || 0;

// 騎到終點前 300 公尺內就算抵達
export function arrivedAt(route, prog) {
  const total = route?.cum_km?.at(-1);
  return numeric(prog?.km) && numeric(total) && +prog.km >= total - 0.3;
}

// 狀態詞分開寫（UX-29）：已經騎到終點、只是沒按結束的人不要叫「訊號弱」；很久沒回報寫「停止回報（N 分前）」
// parkedCls：停車時的樣式（電腦版 'info'、手機版 ''）
export function riderStatus(s, arrived, parkedCls) {
  if (s.status === 'done') return ['已結束', 'muted'];
  if (!numeric(s.lat)) return [s.status === 'lost' ? '失聯' : '尚未回報', s.status === 'lost' ? 'crit' : 'muted'];
  const quiet = Date.now() - seenAt(s) > 30000;
  if (arrived && (quiet || (+s.speed || 0) * 3.6 < 5)) return ['已抵達終點', 'ok'];
  if (s.status === 'lost') return [seenAt(s) ? `失聯（${ago(seenAt(s))}）` : '失聯', 'crit'];
  if (Date.now() - seenAt(s) > 10 * 60_000) return [`停止回報（${ago(seenAt(s))}）`, 'muted'];
  if (isWeak(s)) return ['訊號弱', 'warn'];
  return (+s.speed || 0) * 3.6 < 5 ? ['停車', parkedCls] : ['騎乘中', 'ok'];
}

// 「不在線」：失聯、已結束、尚未回報、停止回報、已抵達（狀態詞後面可能帶時間，只比開頭）
const OFF = ['已結束', '失聯', '尚未回報', '停止回報', '已抵達'];
export const isOff = (st) => OFF.some((w) => st.startsWith(w));

// 位置投影到路線上，回傳離起點幾公里（沒有路線回 null）
export function routeKm(route, lon, lat) {
  if (!route?.coords?.length) return null;
  const coords = route.coords, cum = route.cum_km, kx = Math.cos(lat * Math.PI / 180);
  let best = Infinity, km = 0;
  for (let i = 0; i < coords.length - 1; i++) {
    const a = coords[i], b = coords[i + 1], dx = (b[0] - a[0]) * kx, dy = b[1] - a[1];
    const t = clamp((((lon - a[0]) * kx * dx) + (lat - a[1]) * dy) / (dx * dx + dy * dy || 1), 0, 1);
    const dd = ((lon - a[0]) * kx - dx * t) ** 2 + (lat - a[1] - dy * t) ** 2;
    if (dd < best) { best = dd; km = cum[i] + (cum[i + 1] - cum[i]) * t; }
  }
  return km;
}

// 最近 10 分鐘有在動（≥ 5 km/h）的點夠多就用它們的平均速度，不然用整趟平均
export function recentSpeed(m) {
  const fresh = m.recent.filter((x) => Date.now() - x.at < 10 * 60_000 && x.kmh >= 5);
  if (fresh.length >= 3) return fresh.reduce((a, x) => a + x.kmh, 0) / fresh.length;
  return +m.u.stats?.avg_kmh || null;
}

export const routeGeo = (route) => ({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: route?.coords || [] } });
export const trailsGeo = (members) => ({ type: 'FeatureCollection', features: [...members.values()].filter((m) => m.trail.length > 1).map((m) => ({
  type: 'Feature', properties: { color: m.u.color }, geometry: { type: 'LineString', coordinates: m.pos ? [...m.trail, m.pos] : m.trail } })) });

// 換底圖後重新加上路線與軌跡圖層
export function addRouteLayers(map, route, members) {
  if (!map.getSource('route')) map.addSource('route', { type: 'geojson', data: routeGeo(route) });
  if (!map.getLayer('route')) map.addLayer({ id: 'route', type: 'line', source: 'route', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': '#3d9bff', 'line-width': 6, 'line-opacity': 0.85 } });
  if (!map.getSource('trails')) map.addSource('trails', { type: 'geojson', data: trailsGeo(members) });
  if (!map.getLayer('trails')) map.addLayer({ id: 'trails', type: 'line', source: 'trails', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': ['get', 'color'], 'line-width': 4 } });
}

// 沿途天氣與路況：路線每 4 公里取一點（加上終點），用預估時速算到達時間。
// 回傳 {weather, traffic, weatherError, trafficError}，兩個查詢各自失敗不影響另一個
export async function fetchConditions(route) {
  const samples = [], c = route.coords, cum = route.cum_km;
  let next = 0;
  c.forEach((point, i) => { if (cum[i] >= next) { samples.push([point[0], point[1], cum[i]]); next += 4; } });
  const last = c.length - 1;
  if (samples.at(-1)?.[2] !== cum[last]) samples.push([c[last][0], c[last][1], cum[last]]);
  const kmh = Math.max(5, Math.min(150, +route.summary?.km / (+route.summary?.min / 60) || 40));
  const results = await Promise.allSettled(['weather', 'roadevent'].map((kind) => api('/api/poi/along', { method: 'POST', body: { kind, samples, radius_m: kind === 'weather' ? 800 : 500, kmh } })));
  return {
    weather: results[0].status === 'fulfilled' ? results[0].value : [],
    traffic: results[1].status === 'fulfilled' ? results[1].value : [],
    weatherError: results[0].status === 'rejected' ? results[0].reason.message : '',
    trafficError: results[1].status === 'rejected' ? results[1].reason.message : '',
  };
}
