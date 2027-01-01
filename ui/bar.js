// The radio controls under the frequency. Each kind of operating has its own short list, and you can choose what is in it.
import {S, A, $, h, act, btn, keep, dlg} from '/core.js';
const DIGITAL = ['winlink', 'digital', 'morse'];      // these start at the saved digital power, so that is what the slider changes
const KINDS = {winlink: ['Winlink', ['power']], digital: ['digital modes', ['power', 'rf']], morse: ['automatic Morse', ['power', 'rf', 'af']],
  ssb: ['voice (SSB)', ['power', 'dnr', 'nb', 'autonotch', 'af']], cw: ['Morse by hand', ['power', 'dnr', 'narrow', 'keyspeed', 'af']], fm: ['FM', ['power', 'squelch', 'af']], am: ['AM', ['power', 'nb', 'af']]};
const LEVEL = {dnr: 'dnr_level', nb: 'nb_level', notch: 'notch_hz', proc: 'proc_level', monitor: 'monitor_level'};      // shown beside the switch while it's on
const HURTS = ['dnr', 'autonotch', 'notch', 'narrow', 'shift', 'mic', 'proc', 'clar', 'split', 'keyspeed', 'pitch'];      // no use to a digital signal, or harmful to it
export function kind(page) { const a = S.activity, m = S.mode || ''; if (a === 'winlink') return 'winlink'; if (a === 'cw') return 'morse'; if (a && a !== 'idle') return 'digital';
  if (page === 'Winlink') return 'winlink'; if (page === 'Digital') return $('ptabs').querySelector('[aria-pressed=true]')?.value === 'morse' ? 'morse' : 'digital';
  return /SB$/.test(m) ? 'ssb' : /^CW/.test(m) ? 'cw' : /^FM/.test(m) ? 'fm' : /^AM/.test(m) ? 'am' : 'digital'; }
const can = (k, c) => c === 'power' ? S.has?.power !== false : !!A.controls?.[c] && S.controls[c] != null && !(DIGITAL.includes(k) && HURTS.includes(c)) && !Object.values(LEVEL).includes(c);
const picked = k => S.cfg.bar?.[k] || KINDS[k][1];
const running = () => S.activity && S.activity !== 'idle';
// What the power slider means here: the saved power for digital work, or the radio's own for voice.
const power = k => DIGITAL.includes(k) ? {name: k === 'winlink' ? 'Winlink power' : 'Digital power', hi: S.cfg.digital_top, get: () => running() ? S.power ?? S.cfg.power_digital : S.cfg.power_digital, title: 'Used by Winlink and every digital mode, now and next time',
    put: async w => { await keep('power_digital', w); if (running() || /^DATA/.test(S.mode)) await act('power', {watts: w}); }}
  : {name: 'Power', hi: S.cfg.rig.watts, get: () => S.power ?? S.cfg.power_voice, title: 'The radio\'s power now, and the next time you press Talk', put: async w => { await keep('power_voice', w); await act('power', {watts: w}); }};
function slide(label, lo, hi, step, say, get, put, title) { const out = h('output'), el = h('input', {type: 'range', min: lo, max: hi, step, ariaLabel: label}), show = () => out.textContent = say(+el.value); let held = 0;
  el.oninput = () => { held = Date.now(); show(); }; el.onchange = async () => { held = Infinity; await put(+el.value); held = 0; el.blur(); };
  return [h('label.q', {title: title || label}, label && h('span', {}, label), el, out), () => { if (Date.now() - held < 3000 || held === Infinity) return; const v = get(); if (v != null) { el.value = v; show(); } }]; }
const set = (c, v) => act('control', {name: c, value: v}).then(r => { if (r) S.controls[c] = r.value; });
function range(c, label = A.controls[c].label) { const d = A.controls[c], sc = d.scale || 1; return slide(label, d.lo, d.hi, d.step || 1, v => `${v * sc + (d.offset || 0)}${d.unit ? ' ' + d.unit : ''}`, () => S.controls[c], v => set(c, v), d.label); }
function one(k, c) { if (c === 'power') { const p = power(k); return slide(p.name, S.rig === 'FT-891' ? 5 : 1, p.hi, 1, v => v + ' W', p.get, p.put, p.title); }
  const d = A.controls[c]; if (!d.opts) return range(c); const o = Object.keys(d.opts);
  if (o.length > 2) { const el = h('select', {ariaLabel: d.label, onchange: () => set(c, el.value).then(() => el.blur())}, o.map(v => h('option', {value: v}, d.opts[v]))); return [h('label.q', {}, h('span', {}, d.label), el), () => { if (el !== document.activeElement) el.value = S.controls[c]; }]; }
  const b = h('button', {type: 'button', onclick: () => set(c, S.controls[c] === o[1] ? o[0] : o[1]).then(tick)}, d.label), lv = LEVEL[c] && A.controls[LEVEL[c]] && S.controls[LEVEL[c]] != null ? range(LEVEL[c], '') : null;
  return [h('div.q', {}, b, lv?.[0]), () => { const on = S.controls[c] === o[1]; b.setAttribute('aria-pressed', on); if (lv) { lv[0].hidden = !on; lv[1](); } }]; }
function choose(k) { const all = ['power', ...Object.keys(A.controls)].filter(c => can(k, c)), box = h('div.feats'), draw = () => box.replaceChildren(...all.map(c => h('label.feat', {}, h('input', {type: 'checkbox', checked: picked(k).includes(c), onchange: e => save(all.filter(x => x === c ? e.target.checked : picked(k).includes(x)))}), h('span', {}, h('b', {}, c === 'power' ? 'Power' : A.controls[c].label)))));
  const save = L => { const b = {...S.cfg.bar}; if (L) b[k] = L; else delete b[k]; keep('bar', b); draw(); tick(); }; draw();
  dlg(`Controls for ${KINDS[k][0]}`, h('div.stack', {}, h('p.mute', {}, `These show at the top whenever you're using ${KINDS[k][0]}. Every other kind of operating keeps its own list.${DIGITAL.includes(k) ? ' Controls that would spoil a digital signal, like noise reduction, aren\'t offered.' : ''}`), box, h('div.row', {}, btn('Use the usual ones', () => save(null))))); }
let key = '', parts = [], page = '';
export function tick(now = page) { page = typeof now === 'string' ? now : page; const el = $('quick'), ok = S.radio && !S.manual && !S.lost && A.controls; el.hidden = !ok; if (!ok) { key = ''; return; }
  const k = kind(page), L = picked(k).filter(c => can(k, c)), n = [k, L, S.cfg.digital_top, S.cfg.rig.watts, S.gen].join();
  if (n !== key) { key = n; parts = L.map(c => one(k, c)); el.replaceChildren(...parts.map(p => p[0]), btn('Choose controls', () => choose(k), 'plain')); }
  for (const p of parts) p[1](); for (const e of el.querySelectorAll('input,select,.q button')) e.disabled = !!S.tx; }
