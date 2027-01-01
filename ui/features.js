// The parts of Grayline a person can turn off. The same list is in config.py.
import {S, h} from '/core.js';
export const FEATURES = {hf: ['HF station', 'The HF radio and everything that uses it', 'hf'], ft8: ['FT8, FT4 and JT9', 'Short automatic contacts by computer', 'hf'], text: ['Keyboard chat', 'Typed contacts, like PSK31 and RTTY', 'hf'], morse: ['Morse', 'Automatic or typed Morse code', 'hf'], pictures: ['Pictures', 'Trade pictures by SSTV', 'hf'], wspr: ['Beacons', 'WSPR, to see how far your signal reaches', 'hf'],
  winlink: ['Winlink mail', 'Email by radio or internet', 'hf'], spots: ['Spots', 'Who is on the air right now, and alerts', 'hf'], tools: ['Tools', 'Grid squares, forecasts and quick reference', 'hf'],
  aprs: ['VHF radio and APRS', 'A VHF or UHF radio, positions and short messages', 'field'], nets: ['Net control', 'Check-ins, traffic and net scripts', 'field'], deploy: ['Deployments', 'Field work, checklists and ICS forms', 'field'], binder: ['Binder', 'Your group\'s field guide, searchable', 'field'], mesh: ['Meshtastic', 'Text messages over small LoRa radios. No license needed', 'field']};
export const on = k => { const off = S.cfg.off || []; return !off.includes(k) && (FEATURES[k][2] !== 'hf' || !off.includes('hf')); };
export const fieldOn = () => ['aprs', 'nets', 'deploy', 'binder', 'mesh'].some(on);
export const DIGITAL = {ft8: 'ft8', morse: 'morse', text: 'text', pic: 'pictures', wspr: 'wspr'};
// Which part each page belongs to. Pages that aren't here always show.
const PAGE = {hf: {Digital: () => Object.values(DIGITAL).some(on), Winlink: () => on('winlink'), Spots: () => on('spots'), Tools: () => on('tools')}, field: {'Net control': () => on('nets'), Deployment: () => on('deploy'), APRS: () => on('aprs'), Radio: () => on('aprs'), Channels: () => on('aprs'), Records: () => on('nets') || on('deploy') || on('aprs'), Binder: () => on('binder'), Meshtastic: () => on('mesh')}};
export const shown = (side, page) => PAGE[side]?.[page]?.() ?? true;
// Check boxes for Setup. o.off is the list being edited.
export function chooser(o, redraw) { o.off ||= []; const box = (k, [n, t]) => h('label.feat', {}, h('input', {type: 'checkbox', checked: !o.off.includes(k), onchange: e => { o.off = Object.keys(FEATURES).filter(x => x === k ? !e.target.checked : o.off.includes(x)); redraw(); }}), h('span', {}, h('b', {}, n), h('small', {}, t))), side = s => Object.entries(FEATURES).filter(([k, f]) => f[2] === s && (k === 'hf' || s !== 'hf' || !o.off.includes('hf'))).map(([k, f]) => box(k, f));
  return [h('div.feats', {}, side('hf')), h('h3', {}, 'VHF, UHF, field and mesh'), h('div.feats', {}, side('field'))]; }
