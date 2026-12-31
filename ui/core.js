// Shared helpers: talking to the app, building elements, small dialogs.
export const T = new URLSearchParams(location.search).get('t'); history.replaceState(null, '', '/');
export const S = {cfg: {}, tasks: [], events: [], controls: {}}; export const A = {}; // live state, and fixed facts
export const $ = i => document.getElementById(i);
export function h(tag, p = {}, ...kids) {
  const [t, ...c] = tag.split('.'), e = document.createElement(t || 'div'); if (c.length) e.className = c.join(' ');
  for (const [k, v] of Object.entries(p || {})) { if (v == null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (k in e && !['list', 'style', 'form'].includes(k)) e[k] = v; else e.setAttribute(k, v); }
  e.append(...kids.flat(9).filter(x => x != null && x !== false)); return e; }
let tt; export function toast(m) { const t = $('toast'); t.textContent = m; t.hidden = false; clearTimeout(tt); tt = setTimeout(() => t.hidden = true, 6500); }
export async function get(p, q) { const r = await fetch('/api/' + p + (q ? '?' + new URLSearchParams(q) : ''), {headers: {'X-Token': T}}), j = await r.json(); if (!r.ok) throw Error(j.error); return j; }
export async function blob(p, q) { const r = await fetch('/api/' + p + '?' + new URLSearchParams(q || {}), {headers: {'X-Token': T}}); if (!r.ok) throw Error((await r.json()).error); return URL.createObjectURL(await r.blob()); }
export async function act(a, b = {}, btn) { if (btn) btn.disabled = true;
  try { const r = await fetch('/api/' + a, {method: 'POST', headers: {'X-Token': T}, body: JSON.stringify(b)}), j = await r.json(); if (!r.ok) throw Error(j.error); poll(); return j; }
  catch (e) { toast(e.message); } finally { if (btn) btn.disabled = false; } }
let since = 0, busy = 0; export const hooks = new Set();
export async function poll() { if (busy) return; busy = 1; try { const s = await get('state', {since}); for (const e of s.events) since = Math.max(since, e.n); Object.assign(S, s); S.lost = 0; } catch (e) { S.lost = 1; S.events = []; } busy = 0; for (const f of hooks) try { f(); } catch (e) { console.error(e); } }
export const keep = (k, v) => { S.cfg[k] = v; return act('settings', {changes: {[k]: v}}); }; // remembered between launches
export const btn = (text, f, cls = '') => h('button' + (cls ? '.' + cls : ''), {type: 'button', onclick: e => f(e.currentTarget)}, text);
export const field = (label, el) => h('label.f', {}, label, el);
export function seg(opts, cur, f) { const box = h('div.seg', {role: 'group'}); box.set = v => { for (const b of box.children) b.setAttribute('aria-pressed', b.value === String(v)); };
  box.append(...Object.entries(opts).map(([k, v]) => h('button', {type: 'button', value: k, onclick: () => { box.set(k); f(k); }}, v))); box.set(cur); return box; }
// The tabs of a page sit beside its title, not in the page.
export function pageTabs(opts, cur, f) { const s = seg(opts, cur, f); s.className = 'tabs'; $('ptabs').replaceChildren(s); return s; }
// Things you need now and then, behind one button.
export function menu(name, ...items) { const d = h('details.menu', {}, h('summary', {}, name), h('div', {onclick: () => d.open = false}, items)); d.addEventListener('toggle', () => { const x = d.lastChild; x.style.cssText = ''; if (d.open && x.getBoundingClientRect().left < $('main').getBoundingClientRect().left + 8) x.style.cssText = 'left:0;right:auto'; }); d.addEventListener('focusout', () => setTimeout(() => d.contains(document.activeElement) || d.matches(':hover') || (d.open = false), 0)); return d; }
// The facts that depend on Setup and on which radio is connected.
export const facts = async () => Object.assign(A, await get('about'));
export const bandOf = f => Object.keys(A.edges || {}).find(b => f >= A.edges[b][0] && f <= A.edges[b][1]) || '';
export const meters = b => b.endsWith('cm') ? b.slice(0, -2) + ' cm' : b.slice(0, -1) + ' m';
export const listed = L => L.length < 2 ? L.join('') : L.slice(0, -1).join(', ') + ' and ' + L.at(-1);
// High bands in daylight, low bands otherwise: the same rule the band conditions explain.
const DAY = ['20m', '15m', '17m', '10m', '12m', '40m', '30m', '80m', '160m', '6m', '2m', '70cm'], NIGHT = ['40m', '80m', '30m', '160m', '20m', '17m', '15m', '12m', '10m', '6m', '2m', '70cm'];
export const daylight = () => A.home ? sunAlt(...A.home) > 5 : true;
export const bestBand = (from = Object.keys(A.dials?.FT8 || {})) => (daylight() ? DAY : NIGHT).find(b => from.includes(b)) || from[0] || '';
export function dlg(title, body, wide) { const d = $('dlg'); d.className = wide ? 'wide' : ''; d.replaceChildren(h('div.stack', {}, h('div.row.between', {}, h('h2', {}, title), btn('Close', () => d.close())), body)); if (!d.open) d.showModal(); return d; }
export function ask(title, text, yes, f) { dlg(title, h('div.stack', {}, h('p', {}, text), h('div.row', {}, btn(yes, () => { $('dlg').close(); f(); }, 'go')))); }
// What the log calls the mode in use. Blank when only you can know, as with a data mode that another program runs.
export const logMode = (m = S.mode || '') => S.activity === 'ft8' ? S.slot_mode : S.activity === 'text' ? S.txt.mode : S.activity === 'cw' ? 'CW' : /SB$/.test(m) ? 'SSB' : (/^(CW|RTTY|FM|AM)/.exec(m) || [''])[0];
export const isVoice = m => /^(SSB|USB|LSB|AM|FM)\b/i.test(m), report = m => isVoice(m) ? '59' : !m || /^(FT|JT|JS|Q65|MSK|FST)/i.test(m) ? '' : '599'; // the usual report, where there is one
// For long work: call it often. When it returns something, wait for that, and the page can answer clicks in between.
const later = [], line = new MessageChannel; line.port1.onmessage = () => later.shift()?.();
export function breather(ms = 8) { let t = performance.now(); return () => performance.now() - t < ms ? null : new Promise(r => { later.push(() => { t = performance.now(); r(); }); line.port2.postMessage(0); }); }
export const hz = f => (f / 1e6).toFixed(4); // Takes a distance in km, or a station. Without a real grid it says "about".
export const dist = o => { const km = o != null && typeof o === 'object' ? o.km : o; return km == null ? '' : (o.exact === false ? 'about ' : '') + (S.cfg.units === 'km' ? `${km.toLocaleString()} km` : `${Math.round(km * .6214).toLocaleString()} mi`); };
export function toGrid(lat, lon, n = 6) { lon = Math.min(359.999999, Math.max(0, lon + 180)); lat = Math.min(179.999999, Math.max(0, lat + 90)); const L = v => String.fromCharCode(65 + Math.floor(v)); return (L(lon / 20) + L(lat / 10) + Math.floor(lon % 20 / 2) + Math.floor(lat % 10) + L(lon % 2 * 12).toLowerCase() + L(lat % 1 * 24).toLowerCase() + Math.floor(lon * 12 % 1 * 10) + Math.floor(lat * 24 % 1 * 10)).slice(0, n); }
export function fromGrid(g) { g = g.trim().toUpperCase(); if (!/^[A-R]{2}(\d\d([A-X]{2}(\d\d)?)?)?$/.test(g)) return null; const c = i => g.charCodeAt(i) - 65; let lon = c(0) * 20 - 180, lat = c(1) * 10 - 90, w = 20, t = 10; if (g.length > 2) { lon += g[2] * 2; lat += +g[3]; w = 2; t = 1; } if (g.length > 4) { lon += c(4) / 12; lat += c(5) / 24; w = 1 / 12; t = 1 / 24; } if (g.length > 6) { lon += g[6] / 120; lat += g[7] / 240; w = 1 / 120; t = 1 / 240; } return {lat: lat + t / 2, lon: lon + w / 2, w, t}; }
export function pathTo(a, b) { const r = Math.PI / 180, p = a[0] * r, q = b[0] * r, d = (b[1] - a[1]) * r, s = Math.sin((q - p) / 2) ** 2 + Math.cos(p) * Math.cos(q) * Math.sin(d / 2) ** 2; return {km: Math.round(12742 * Math.asin(Math.min(1, Math.sqrt(s)))), deg: Math.round((Math.atan2(Math.sin(d) * Math.cos(q), Math.cos(p) * Math.sin(q) - Math.sin(p) * Math.cos(q) * Math.cos(d)) / r + 360) % 360)}; }
export async function copy(t) { try { await navigator.clipboard.writeText(t); } catch { const a = h('textarea', {value: t, style: 'position:fixed;opacity:0'}); document.body.append(a); a.select(); document.execCommand('copy'); a.remove(); } toast(`Copied ${t}.`); }
const pt = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']; export const dir = d => d == null ? '' : pt[Math.round(d / 45) % 8];
export const utc = t => new Date(t * 1000).toISOString().slice(11, 19); export const ago = t => { const s = Date.now() / 1000 - t; return s < 90 ? 'just now' : s < 5400 ? Math.round(s / 60) + ' min ago' : s < 129600 ? Math.round(s / 3600) + ' h ago' : new Date(t * 1000).toLocaleDateString(); };
export const span = s => s < 0.5 ? 'almost done' : s < 90 ? `${Math.round(s)} second${Math.round(s) === 1 ? '' : 's'} left` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s left`;
export const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
export function toCanvas(c, height) { const d = devicePixelRatio || 1, w = c.clientWidth; if (c.width !== Math.round(w * d) || c.height !== Math.round(height * d)) { c.width = Math.round(w * d); c.height = Math.round(height * d); } const x = c.getContext('2d'); x.setTransform(d, 0, 0, d, 0, 0); return [x, w, height]; }
export function sunAt(date = new Date()) { const d = date / 864e5 - 10957.5, g = (357.529 + .98560028 * d) * Math.PI / 180, q = 280.459 + .98564736 * d, L = (q + 1.915 * Math.sin(g) + .02 * Math.sin(2 * g)) * Math.PI / 180, e = .40909, dec = Math.asin(Math.sin(e) * Math.sin(L)), ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L)), gmst = (18.697374558 + 24.06570982441908 * d) % 24 * 15; return {lat: dec * 180 / Math.PI, lon: ((ra * 180 / Math.PI - gmst) % 360 + 540) % 360 - 180}; }
export function sunAlt(lat, lon, date) { const s = sunAt(date), r = Math.PI / 180; return Math.asin(Math.sin(lat * r) * Math.sin(s.lat * r) + Math.cos(lat * r) * Math.cos(s.lat * r) * Math.cos((lon - s.lon) * r)) / r; }
export const canvasText = (x, s, a, b, col, font = '13px Overpass', al = 'center') => { x.fillStyle = col; x.font = font; x.textAlign = al; x.fillText(s, a, b); };
