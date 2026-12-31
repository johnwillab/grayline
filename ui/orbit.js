// The cover picture: Earth from orbit as it is lit right now, turned so the gray line, the edge between day and night, is always in view.
// Real coastlines, sun position and city positions. The clouds are made up.
import {sunAt, breather} from '/core.js';
const W = 1600, H = 420, CX = 905, CY = 742, R = 690, r = Math.PI / 180;
const mix = (a, b, t) => a + (b - a) * t, mix3 = (a, b, t) => [mix(a[0], b[0], t), mix(a[1], b[1], t), mix(a[2], b[2], t)], clamp = (v, a = 0, b = 1) => v < a ? a : v > b ? b : v, step = (a, b, v) => { const t = clamp((v - a) / (b - a)); return t * t * (3 - 2 * t); };
const hash = (x, y) => { let n = Math.imul(x, 374761393) ^ Math.imul(y, 668265263); n = Math.imul(n ^ (n >>> 13), 1274126177); return ((n ^ (n >>> 16)) >>> 0) / 4294967296; };
const hash3 = (x, y, z) => hash(x + Math.imul(z, 7919), y - Math.imul(z, 104729));
const noise = (x, y, z) => { const i = Math.floor(x), j = Math.floor(y), k = Math.floor(z), a = x - i, b = y - j, c = z - k, u = a * a * (3 - 2 * a), v = b * b * (3 - 2 * b), w = c * c * (3 - 2 * c), P = q => mix(mix(hash3(i, j, q), hash3(i + 1, j, q), u), mix(hash3(i, j + 1, q), hash3(i + 1, j + 1, q), u), v); return mix(P(k), P(k + 1), w); };
const fbm = (x, y, z, n) => { let v = 0, a = .5; for (let o = 0; o < n; o++) { v += a * noise(x, y, z); x = x * 2.07 + 3.1; y = y * 2.07 + 1.7; z = z * 2.07 + 5.3; a *= .5; } return v; };
// latitude, longitude, brightness
const CITY = `40.7 -74 9|42.4 -71.1 5|39.9 -75.2 5|38.9 -77 6|33.7 -84.4 5|25.8 -80.2 5|28 -82.4 4|28.5 -81.4 3|35.2 -80.8 3|36.1 -86.8 3|41.9 -87.6 8|42.3 -83 5|41.5 -81.7 3|40.4 -80 3|40 -83 3|39.1 -84.5 3|39.8 -86.2 3|38.6 -90.2 4|45 -93.3 4|43 -87.9 3|39.1 -94.6 3|41.3 -96 2|32.8 -96.8 7|29.8 -95.4 6|29.4 -98.5 4|30.3 -97.7 3|30 -90.1 3|35.5 -97.5 3|36.2 -95.9 2|35.1 -90 3|39.7 -105 4|40.8 -111.9 3|33.4 -112 5|32.2 -110.9 2|35.1 -106.6 2|31.8 -106.5 3|36.2 -115.1 4|34 -118.2 9|32.7 -117.1 4|37.8 -122.3 6|38.6 -121.5 3|45.5 -122.7 3|47.6 -122.3 4|43.6 -116.2 2|47.7 -117.4 1|45.8 -108.5 1|46.9 -114 1|46.9 -96.8 1|43.5 -96.7 1|49.3 -123.1 4|51 -114.1 3|53.5 -113.5 3|50.4 -104.6 1|52.1 -106.7 1|49.9 -97.1 2|43.7 -79.4 6|45.5 -73.6 5|45.4 -75.7 3|46.8 -71.2 2|44.6 -63.6 1|61.2 -149.9 2|21.3 -157.9 2|19.4 -99.1 9|20.7 -103.3 5|25.7 -100.3 5|21 -89.6 2|32.5 -117 2|14.6 -90.5 3|13.7 -89.2 2|9.9 -84.1 2|9 -79.5 2|23.1 -82.4 3|18.5 -69.9 3|18.5 -66.1 3|10.5 -66.9 4|4.7 -74.1 6|6.2 -75.6 4|-.2 -78.5 3|-12 -77 6|51.5 -.1 9|53.5 -2.2 5|52.5 -1.9 4|55.9 -4.2 3|53.3 -6.3 3|48.9 2.3 9|45.8 4.8 3|43.3 5.4 3|50.8 4.4 5|52.4 4.9 5|51.4 6.9 6|53.6 10 4|52.5 13.4 5|48.1 11.6 4|50.1 8.7 4|47.4 8.5 3|45.5 9.2 6|41.9 12.5 5|40.9 14.3 4|40.4 -3.7 6|41.4 2.2 5|38.7 -9.1 4|37.4 -6 2|55.7 12.6 3|59.3 18.1 3|59.9 10.8 2|60.2 24.9 3|59.9 30.3 6|55.8 37.6 9|56.8 60.6 3|55 82.9 3|56.3 44 2|53.2 50.1 2|52.2 21 4|50.1 14.4 3|48.2 16.4 4|47.5 19 3|44.4 26.1 4|50.5 30.5 4|50 36.2 2|42.7 23.3 2|44.8 20.5 2|38 23.7 4|41 29 9|39.9 32.9 5|38.4 27.1 3|33.6 -7.6 4|36.8 3.1 4|36.8 10.2 3|32.9 13.2 2|30 31.2 9|31.2 29.9 4|32.1 34.8 4|33.5 36.3 3|33.3 44.4 5|35.7 51.4 7|24.7 46.7 6|21.5 39.2 4|25.2 55.3 5|29.4 48 3|25.3 51.5 3|41.3 69.2 3|43.2 76.9 2|31.5 74.3 6|24.9 67 7|33.7 73.1 3|28.6 77.2 9|19.1 72.9 8|23 72.6 5|22.6 88.4 7|23.8 90.4 7|17.4 78.5 5|13 77.6 5|13.1 80.3 5|6.5 3.4 6|9.1 7.5 2|15.6 32.5 3|9 38.7 3|14.7 -17.4 2|5.6 -.2 3|13.8 100.5 7|21 105.8 4|10.8 106.7 5|14.6 121 7|3.1 101.7 4|1.3 103.8 5|22.3 114.2 8|23.1 113.3 8|25 121.5 6|31.2 121.5 9|30.6 114.3 5|30.7 104.1 5|29.6 106.5 5|34.3 108.9 4|39.9 116.4 9|39.1 117.2 5|38.9 121.6 3|41.8 123.4 4|45.8 126.5 4|36.1 120.4 4|37.6 127 9|35.2 129 4|39 125.8 1|35.7 139.7 9|34.7 135.5 7|35.2 136.9 5|33.6 130.4 4|43.1 141.4 3|38.3 140.9 2|43.1 131.9 2|52.3 104.3 2|48.5 135.1 1|47.9 106.9 1|64.1 -21.9 1|69.6 18.9 .6`.split('|').map(c => c.split(' ').map(Number));

let mask; const MW = 2048, MH = 1024;
async function land() { if (mask) return mask; const w = await (await fetch('/world.json')).json(), c = document.createElement('canvas'); c.width = MW; c.height = MH; const x = c.getContext('2d', {willReadFrequently: true}); x.fillStyle = '#fff'; x.beginPath();
  for (const ring of w.land) ring.forEach(([lo, la], i) => x[i ? 'lineTo' : 'moveTo']((lo + 180) / 360 * MW, (90 - la) / 180 * MH)); x.fill('evenodd');
  const d = x.getImageData(0, 0, MW, MH).data; mask = new Uint8Array(MW * MH); for (let i = 0; i < mask.length; i++) mask[i] = d[i * 4 + 3]; return mask; }
const isLand = (lat, lon) => { const u = ((lon + 180) / 360 * MW + MW) % MW - .5, v = clamp((90 - lat) / 180 * MH - .5, 0, MH - 1.01), i = Math.floor(u), j = Math.floor(v), a = u - i, b = v - j, g = (p, q) => mask[q * MW + (p + MW) % MW]; return mix(mix(g(i, j), g(i + 1, j), a), mix(g(i, j + 1), g(i + 1, j + 1), a), b) / 255; };

// Where to look from: halfway between home and the nearest gray line at home's latitude, so both are in the picture.
export function view(home, date) { const s = sunAt(date), h0 = Math.acos(clamp(-Math.tan(home[0] * r) * Math.tan(s.lat * r), -1, 1)) / r, off = (home[1] - s.lon + 540) % 360 - 180, edge = off < 0 ? -h0 : h0; return {s, lon: home[1] + clamp((edge - off) * .5, -48, 48), lat: 4}; }

// k is the size to paint at, 1 for all 1600 by 420 points. It pauses often, so the page never stops answering.
export async function orbit(canvas, home, date, k = 1) {
  await land(); const {s, lon, lat} = view(home, date), w = canvas.width = Math.round(W * k), hh = canvas.height = Math.round(H * k), rest = breather(), x = canvas.getContext('2d', {willReadFrequently: true}), sl = Math.sin(lat * r), cl = Math.cos(lat * r);
  const put = (la, lo) => { const d = (lo - lon) * r, a = Math.cos(la * r), X = a * Math.sin(d), Y = cl * Math.sin(la * r) - sl * a * Math.cos(d), Z = sl * Math.sin(la * r) + cl * a * Math.cos(d); return [X, Y, Z]; };
  const sun = put(s.lat, s.lon);
  x.fillStyle = '#04070f'; x.fillRect(0, 0, w, hh); x.setTransform(w / W, 0, 0, hh / H, 0, 0);
  for (let i = 0; i < 620; i++) { const a = hash(i, 1) * W, b = hash(i, 2) * H, m = hash(i, 3) ** 5; x.fillStyle = `rgba(${mix(200, 255, hash(i, 4))},225,${mix(255, 205, hash(i, 4))},${.16 + m * .8})`; x.beginPath(); x.arc(a, b, .5 + m * 1.1, 0, 7); x.fill(); }
  const im = x.getImageData(0, 0, w, hh), P = im.data;
  for (let j = 0; j < hh; j++) { const p = rest(); if (p) await p; for (let i = 0; i < w; i++) { const X = ((i + .5) * W / w - CX) / R, Y = (CY - (j + .5) * H / hh) / R, q = X * X + Y * Y, o = (j * w + i) * 4;
    if (q > 1.13) continue; const rad = Math.sqrt(q);
    if (rad > 1 - 1 / R / k) { const lit = (X * sun[0] + Y * sun[1]) / rad, day = step(-.22, .35, lit), dusk = Math.exp(-(((lit + .04) / .13) ** 2)), high = Math.max(0, rad - 1), f = Math.exp(-high * 62) * (.1 + .95 * day) + Math.exp(-high * 24) * .22 * day, c = mix3([92, 164, 255], [255, 150, 86], dusk * .75); for (let k = 0; k < 3; k++) P[o + k] = Math.min(255, P[o + k] + c[k] * f); if (rad >= 1) continue; }
    const Z = Math.sqrt(1 - q), up = Y * cl + Z * sl, fwd = Z * cl - Y * sl, la = Math.asin(clamp(up, -1, 1)) / r, lo = lon + Math.atan2(X, fwd) / r, L = (lo + 540) % 360 - 180;
    const c0 = Math.cos(la * r), wx = c0 * Math.cos(L * r), wy = c0 * Math.sin(L * r), wz = up, n = fbm(wx * 9, wy * 9, wz * 9, 4), g = step(.35, .65, isLand(la + (n - .47) * .7, L));
    // ground
    const A = Math.abs(la), dry = step(12, 20, A) * (1 - step(32, 42, A)) * step(.36, .56, n + .06) * (1 - step(-103, -94, L) * (1 - step(-60, -40, L))) * (1 - step(100, 112, L)), line = la > 0 ? 56 + s.lat * .45 : 62, snow = step(line - 4, line + 9, A + (n - .47) * 30);
    let gnd = mix3([58, 88, 50], [92, 96, 58], step(.35, .62, n)); gnd = mix3(gnd, [186, 152, 104], dry * .85); gnd = mix3(gnd, [226, 234, 242], snow);
    let sea = mix3([10, 40, 82], [20, 74, 116], n); sea = mix3(sea, [212, 226, 238], step(72, 80, la + (n - .47) * 20) * .85); let c = mix3(sea, gnd, g);
    // light
    const lit = X * sun[0] + Y * sun[1] + Z * sun[2], day = step(-.06, .3, lit), dusk = Math.exp(-(((lit - .07) / .075) ** 2)), warp = fbm(wx * 3 + 7, wy * 3, wz * 3, 3) * 2.2, cl2 = fbm(wx * 4.2 + warp, wy * 4.2 + warp * .7, wz * 9 - warp, 5), cloud = step(.5, .7, cl2) * .86;
    const hx = sun[0], hy = sun[1], hz = sun[2] + 1, hl = Math.hypot(hx, hy, hz), spec = Math.max(0, (X * hx + Y * hy + Z * hz) / hl) ** 70 * (1 - g) * (1 - cloud) * day;
    c = mix3(c, [246, 249, 252], cloud); const power = .16 + .98 * Math.sqrt(Math.max(0, lit)); c = c.map(v => v * power * day); { const v = (c[0] + c[1] + c[2]) / 3 + 14 + cloud * 60, w = dusk * .8; c = mix3(c, [v * 1.75, v * 1.02, v * .62], w); }
    for (let k = 0; k < 3; k++) c[k] += [255, 232, 190][k] * spec * .55;
    const night = 1 - day, nb = mix3(mix3([5, 11, 25], [15, 24, 40], g), [30, 40, 60], cloud * .5); for (let k = 0; k < 3; k++) c[k] += nb[k] * night;
    // air, thicker toward the edge
    const rim = (1 - Z) ** 3.2, air = mix3([96, 164, 250], [255, 158, 98], dusk * .6), e = rim * (.09 + .85 * step(-.18, .3, lit)); const edge = clamp((1 - rad) * R * k);
    for (let k = 0; k < 3; k++) P[o + k] = mix(P[o + k], clamp(mix(c[k], air[k], e), 0, 255), edge || .5); } }
  x.putImageData(im, 0, 0);
  // City lights: a cluster of small lights for each, fading in as the sun goes down there.
  x.globalCompositeOperation = 'lighter';
  CITY.forEach(([la, lo, b], n) => { const p = put(la, lo); if (p[2] < .06) return; const lit = p[0] * sun[0] + p[1] * sun[1] + p[2] * sun[2], dark = 1 - step(-.12, .04, lit); if (dark < .02) return; const X = CX + p[0] * R, Y = CY - p[1] * R; if (Y > H + 20) return;
    const rr = 3 + b * 1.5, gl = x.createRadialGradient(X, Y, 0, X, Y, rr); gl.addColorStop(0, `rgba(255,206,130,${.5 * dark * Math.min(1, .35 + b / 9)})`); gl.addColorStop(1, 'rgba(255,170,80,0)'); x.fillStyle = gl; x.fillRect(X - rr, Y - rr, rr * 2, rr * 2);
    for (let i = 0; i < 6 + b * 9; i++) { const a = hash(n, i) * 6.283, d = hash(i, n + 500) ** 1.7 * (4 + b * 3.4), v = hash(n + 9, i + 3); x.fillStyle = `rgba(255,${190 + v * 50},${120 + v * 80},${dark * (.25 + v * .6)})`; x.fillRect(X + Math.cos(a) * d, Y + Math.sin(a) * d * (.35 + .65 * p[2]), 1 + v * .6, 1 + v * .6); } });
  x.globalCompositeOperation = 'source-over';
  // Home, where the radio waves start.
  const m = put(...home), X = CX + m[0] * R, Y = CY - m[1] * R, gl = x.createRadialGradient(X, Y, 0, X, Y, 26); gl.addColorStop(0, 'rgba(255,96,78,.75)'); gl.addColorStop(1, 'rgba(255,96,78,0)'); x.fillStyle = gl; x.fillRect(X - 26, Y - 26, 52, 52); x.beginPath(); x.arc(X, Y, 5, 0, 7); x.fillStyle = '#ff5a48'; x.fill(); x.lineWidth = 2; x.strokeStyle = '#fff'; x.stroke();
  // Shade under the greeting, so it reads over daylight too.
  const sh = x.createRadialGradient(170, 400, 40, 170, 400, 620); sh.addColorStop(0, 'rgba(4,8,18,.72)'); sh.addColorStop(1, 'rgba(4,8,18,0)'); x.fillStyle = sh; x.fillRect(0, 0, 900, H);
  return {left: X / W * 100 + '%', top: Y / H * 100 + '%'}; }
