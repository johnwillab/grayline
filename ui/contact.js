// The contact panel. Pick a person anywhere and it opens here: tune, make the contact, log it, close.
import {bandOf, S, A, $, h, get, act, btn, field, toast, dist, dir, utc, logMode, report} from '/core.js'; import {past} from '/lookup.js';
import {waterfall, MAC, fillMacro} from '/view_digital.js'; import {talk, hand, marks, pickTone} from '/view_morse.js';

let cur, wf, timer;
const SLOT = /^(FT8|FT4|JT9)$/, VOICE = /SSB|USB|LSB|AM|FM/;
const bandAt = khz => { const b = bandOf(khz * 1e3); return A.bands.includes(b) ? b : ''; };
const inside = (seg, hz) => Object.values(A[seg]).some(r => hz >= r[0] && hz <= r[1]);
export const isOpen = () => !!cur;

export function closeContact(stop = true) {
  if (!cur) return;
  if (stop && cur.kind === 'slot' && (S.hunt || []).some(x => x.call === cur.s.call) || stop && S.tx_on && S.qso?.dx === cur.s.call) act('hunt_drop', {call: cur.s.call});
  if (stop && cur.kind === 'morse' && S.tx_on && S.cw.call === cur.s.call) act('cw_drop');
  if (cur.kind === 'voice' && S.recording && S.activity === 'idle') act('recorder', {on: false});
  clearTimeout(timer); wf?.stop(); wf = cur = null; $('side').hidden = true; $('side').replaceChildren();
}

export async function openContact(s, already) {
  closeContact(false);
  const mode = (s.mode || '').toUpperCase(), band = bandAt(s.khz), hz = s.khz * 1e3;
  const text = Object.keys(A.text).find(k => k.toUpperCase() === mode) || (/^PSK/.test(mode) ? 'PSK31' : null);
  let kind = SLOT.test(mode) && A.dials[mode][band] ? 'slot' : mode === 'CW' && band && inside('cw', hz) ? 'morse' : text && band && inside('data', hz) ? 'text' : 'voice';
  const c = cur = {s, kind, mode, band, text, opened: S.now, seen: 0, body: h('div.stack'), about: h('div.stack', {style: 'gap:4px'}), state: h('p.now', {role: 'status'})};
  $('side').replaceChildren(h('div.row.between', {}, h('h1', {}, s.call), btn('Close', () => closeContact())), c.about, c.state, c.body);
  $('side').hidden = false; about(c);
  if (kind === 'slot') slot(c); else if (kind === 'morse') morse(c); else if (kind === 'text') chat(c); else voice(c);
  if (already) return;
  let ok;
  if (kind === 'slot') {
    const std = A.dials[mode][band], dial = hz >= std - 200 && hz <= std + 3100 ? std : Math.round(s.khz) * 1e3;
    ok = await act('ft8_start', {band, mode, dial});
  } else if (kind === 'morse') {
    ok = await act('cw_start', {band, dial: Math.round(hz - 700), call: s.call});
  } else if (kind === 'text') {
    const tone = A.text[text].tone;
    ok = await act('text_start', {mode: text, band, dial: Math.round(hz - tone)});
  } else dispatchEvent(new CustomEvent('tuneto', {detail: [hz, s.mode]})), ok = true;
  if (!ok && cur === c) c.failed = 1;
}

async function about(c) {
  const s = c.s, line = (...x) => x.filter(Boolean).join(', ');
  const NEW = {country: `New country: ${s.country}`, state: 'New state', park: 'New park', grid: 'New grid square'};
  const draw = (r = {}, w = {}) => c.about.replaceChildren(...[
    h('p', {}, line(r.found && r.name, r.found ? r.town : s.country)),
    h('p.mute', {}, line(`${(s.khz / 1e3).toFixed(4)} MHz ${s.mode || ''}`.trim(), w.at ? dist(w) : dist(s), dir(w.at ? w.deg : s.deg), w.at && w.at_from !== 'they sent it' && `grid ${w.at}, ${w.at_from}`)),
    s.park && h('p', {}, `${s.park} ${s.name || ''}${s.loc ? ', ' + s.loc : ''}`),
    s.note && h('p.mute.small', {}, s.note),
    h('div.row', {}, NEW[s.new] && h('span.chip.new', {}, NEW[s.new]), w.before && h('span.chip', {}, past(w)))].filter(Boolean));
  draw();
  const w = await get('station', {call: s.call, grid: s.grid || ''}).catch(() => ({})); if (cur !== c) return;
  c.info = {}; draw({}, w);
  if (w.listed) { c.info = await get('lookup', {call: s.call}).catch(() => ({})); if (cur === c) draw(c.info, s.grid ? w : {...w, ...await get('station', {call: s.call}).catch(() => ({}))}); }
}

// ---- FT8, FT4, JT9
function slot(c) {
  const steps = ['Tuned in', 'Heard', 'Calling', 'Reports', 'Logged'], ol = h('ol.stages', {}, steps.map(x => h('li', {}, x)));
  const go = btn(`Call ${c.s.call}`, b => act('hunt', {call: c.s.call}, b), 'go'), stop = btn('Stop calling', b => act('hunt_drop', {call: c.s.call}, b));
  const heard = h('div.lines'), power = h('p.mute.small', {}, `Sends at ${S.cfg.power_digital} W. The app waits until they are free, calls them, trades reports and logs it.`);
  wf = waterfall(f => act('settings', {changes: {ft8_tone: Math.max(300, Math.min(2600, f))}}), () => [{at: S.cfg.ft8_tone + 25, half: 25, col: '--road'}]);
  c.body.append(ol, h('div.panel.flush', {}, wf), h('div.row', {}, go, stop, btn('Find a clear spot', async b => { const r = await act('clear_spot', {}, b); if (r) toast(`You'll send at ${r.tone} Hz.`); })), power, h('h2', {}, 'Between you two'), heard);
  let last = '';
  c.tick = async () => {
    const on = S.activity === 'ft8', H = (S.hunt || []).find(x => x.call === c.s.call), q = S.qso, mine = q.dx === c.s.call;
    if (on) { const {decodes} = await get('ft8'); if (cur !== c) return; const L = decodes.filter(d => d.call === c.s.call || d.tx && d.text.includes(c.s.call)).slice(-7); if (L.some(d => !d.tx)) c.heard = 1; const k = JSON.stringify(L);
      if (k !== last) { last = k; heard.replaceChildren(...L.map(d => h('div' + (d.tx ? '.tx' : d.to_me ? '.me' : ''), {}, h('span.mute', {}, utc(d.t).slice(0, 8)), h('span', {}, d.text), h('span.mute', {}, d.tx ? 'you' : d.snr + ' dB')))); } }
    if (!heard.childElementCount) heard.replaceChildren(h('p.mute', {}, `Nothing from ${c.s.call} yet.`));
    const at = c.done ? 4 : mine && q.sent && q.state !== 'grid' ? 3 : mine && S.tx_on ? 2 : c.heard ? 1 : on ? 0 : -1;
    [...ol.children].forEach((li, i) => { li.className = i < at || c.done ? 'past' : i === at ? 'here' : ''; });
    go.hidden = !!H || mine && S.tx_on; stop.hidden = !go.hidden; go.disabled = !on;
    c.state.textContent = c.done ? '' : S.tx_error || (c.failed ? 'That couldn\'t be started. See the message at the bottom.' : !on ? 'Setting up the radio' : mine && q.next ? `Sending next: ${q.next}` : H ? H.state + '.' : c.heard ? 'You can hear them. Press Call when you\'re ready.' : `Listening for ${c.s.call}. Results come at the end of each turn.`);
  };
}

// ---- the log form, shared by voice and keyboard contacts
const atHome = c => !c.s.park && !c.s.call.includes('/'); // only then is the address on their license where they are
function form(c, digital) {
  const con = S.cfg.contest || {}, I = (v, w, p = {}) => h('input', {value: v ?? '', style: `width:${w}px`, ...p}), r0 = digital || c.mode === 'CW' ? '599' : report(c.mode || 'SSB'), md = I('', 90), ask = field('Mode', md); ask.hidden = true;
  const f = c.form = {sent: I(r0, 70), rcvd: I(r0, 70), name: I('', 170), state: I(/^US-[A-Z]{2}$/.test(c.s.loc || '') ? c.s.loc.slice(3) : '', 60), comment: I('', 250)};
  if (con.name) { f.exch_sent = I([con.send, con.serial && String(con.next).padStart(3, '0')].filter(Boolean).join(' '), 90); f.exch_rcvd = I('', 90); }
  const N = {sent: 'Report sent', rcvd: 'Report received', name: 'Name', state: 'State', comment: 'Notes', exch_sent: 'Sent in contest', exch_rcvd: 'Received in contest'};
  const save = btn('Log contact', async b => { const cw = c.kind === 'morse', mode = cw ? 'CW' : digital ? S.txt.mode : logMode() || c.s.mode || md.value.trim(); if (!mode) { ask.hidden = false; md.focus(); return toast('Which mode was it? Your radio is set for data, so it can\'t tell.'); }
    const v = Object.fromEntries(Object.entries(f).map(([k, e]) => [k, e.value.trim()]));
    await act('log_add', {...v, call: c.s.call, mhz: cw ? (S.freq + S.cw.tone) / 1e6 : digital ? (S.freq + S.txt.tone) / 1e6 : (S.radio ? S.freq : c.s.khz * 1e3) / 1e6, mode, park: c.s.park || '', grid: c.s.grid || atHome(c) && c.info?.grid || '', contest: con.name || ''}, b);
  }, 'go');
  return h('div.stack', {}, h('div.row', {}, Object.keys(f).map(k => field(N[k], f[k])), ask), h('div.row', {}, save, c.s.src === 'POTA' && btn('Spot them again', b => respot(c, b))));
}
const fillForm = c => { if (c.info?.found && c.form && !c.filled) { c.filled = 1; c.form.name.value ||= c.info.name || ''; if (atHome(c)) c.form.state.value ||= c.info.state || ''; } };
async function respot(c, b) { if (b.dataset.sure) { const r = await act('pota_spot', {call: c.s.call, khz: c.s.khz, park: c.s.park, mode: c.s.mode, note: c.form.comment.value}, b); if (r) { toast('Posted on the POTA site.'); b.hidden = true; } } else { b.dataset.sure = 1; b.textContent = 'Post publicly with my callsign?'; } }

// ---- voice, and anything outside the digital segments
function voice(c) {
  const hz = c.s.khz * 1e3, legal = inside('phone', hz) , rec = btn('Show the sound', async b => { const on = !S.recording; if (await act('recorder', {on}, b)) rec.textContent = on ? 'Hide the sound' : 'Show the sound'; }), keepIt = btn('Keep the last minute', async b => { const r = await act('record_save', {seconds: 60}, b); if (r) toast(`Saved ${r.seconds} seconds to ${r.path}`); });
  const box = h('div.panel.flush', {hidden: true}); wf = waterfall(null, () => []); box.append(wf);
  c.body.append(h('div.row', {}, rec, keepIt), box, h('h2', {}, 'Log it'), form(c));
  c.tick = async () => { box.hidden = keepIt.hidden = !S.recording; fillForm(c);
    const off = S.radio && Math.abs(S.freq - hz) > 1500;
    c.state.textContent = c.done ? '' : !S.radio ? 'The radio isn\'t connected.' : off ? `You've tuned ${((S.freq - hz) / 1e3).toFixed(1)} kHz away from them.` : !legal ? 'Listen only. This is outside your license\'s segments or your antenna\'s bands.' : `Tuned${S.power == null ? '' : ` at ${S.power} W`}. Use the radio\'s microphone, and give your callsign.`; };
}

// ---- Morse, sent and read by the app
function morse(c) {
  const steps = ['Tuned in', 'Heard', 'Calling', 'Reports', 'Logged'], ol = h('ol.stages', {}, steps.map(x => h('li', {}, x))), who = h('input', {value: c.s.call, style: 'width:140px;text-transform:uppercase', ariaLabel: 'Their callsign'});
  const go = btn(`Call ${c.s.call}`, b => act('cw_work', {call: who.value, park: c.s.src === 'POTA' ? c.s.park : ''}, b), 'go'), stop = btn('Stop calling', b => act('cw_drop', {}, b)), chat = talk(230), wrong = h('p.warn', {hidden: true}); who.oninput = () => { go.textContent = `Call ${who.value.toUpperCase()}`; };
  wf = waterfall(pickTone, marks); const f = form(c, true);
  c.body.append(ol, h('div.panel.flush', {}, wf), wrong, h('div.row', {}, go, stop), h('p.mute.small', {}, `Sends at ${S.cfg.power_digital} W and at their speed. The app waits until they're free, calls, trades reports and logs it.`), chat, hand(), h('details', {}, h('summary', {}, 'Log it by hand'), f));
  c.tick = async () => { fillForm(c); const on = S.activity === 'cw', q = S.cw, mine = q.call === c.s.call, {heard, log} = await get('cw'); if (cur !== c) return; chat.show(log.filter(e => e.t > c.opened - 90));
    const row = heard.find(r => Math.abs(r.hz - S.freq - q.tone) < 50); if (row?.call === c.s.call || q.live.includes(c.s.call)) c.heard = 1; wrong.hidden = !(row?.call && row.call !== c.s.call && row.cq); if (!wrong.hidden) wrong.textContent = `This signal sounds like ${row.call}, not ${c.s.call}.`;
    const at = c.done ? 4 : q.state === 'sent' ? 3 : S.tx_on && q.state === 'called' ? 2 : c.heard ? 1 : on ? 0 : -1; [...ol.children].forEach((li, i) => { li.className = i < at || c.done ? 'past' : i === at ? 'here' : ''; });
    go.hidden = S.tx_on; stop.hidden = !S.tx_on; go.disabled = !on;
    c.state.textContent = c.done ? '' : S.tx_error || (c.failed ? 'That couldn\'t be started. See the message at the bottom.' : !on ? 'Setting up the radio' : mine && q.note ? q.note + (/[.]$/.test(q.note) ? '' : '.') : c.heard ? 'The app can read them. Press Call when you\'re ready.' : `Listening for ${c.s.call}. If nothing appears, click their signal in the waterfall.`); };
}

// ---- keyboard modes
function chat(c) {
  const out = h('div.chat', {style: 'height:210px', ariaLabel: 'Conversation'}), inp = h('textarea', {rows: 2, placeholder: 'Type here. Ctrl+Enter sends.'});
  wf = waterfall(f => act('text_tone', {hz: f}), () => [{at: S.txt.tone, half: A.text[S.txt.mode || c.text].half, col: '--road'}]);
  const send = async b => { const r = await act('text_send', {text: inp.value}, b); if (r) { inp.value = ''; toast(`Sending. This takes about ${r.seconds} seconds.`); } }; inp.onkeydown = e => { if (e.key === 'Enter' && e.ctrlKey) send(); };
  const mac = h('div.row', {}, (S.cfg.macros || MAC).filter(q => /\{call\}/.test(q.text)).slice(0, 5).map(q => btn(q.name, () => { inp.value = (inp.value ? inp.value + ' ' : '') + fillMacro(q.text, c.s.call, c.form.sent.value); inp.focus(); })));
  const f = form(c, true); c.body.append(h('div.panel.flush', {}, wf), out, mac, inp, h('div.row', {}, btn('Send', send, 'go')), h('h2', {}, 'Log it'), f);
  let since = S.txt.n + 1, nodes = {};
  c.tick = async () => { fillForm(c); const on = S.activity === 'text';
    c.state.textContent = c.done ? '' : S.tx_error || (c.failed ? 'That couldn\'t be started. See the message at the bottom.' : !on ? 'Setting up the radio' : `Listening in ${S.txt.mode} at ${S.txt.tone} Hz. If you don't see text, click their signal in the waterfall.`);
    const {log} = await get('text', {since}); for (const e of log) { let n = nodes[e.id]; if (!n) out.append(n = nodes[e.id] = h('div.' + e.who, {})); n.textContent = e.text; since = e.id; } if (log.length) out.scrollTop = 1e9; };
}

export function tickContact() {
  const c = cur; if (!c || c.busy) return;
  if (!c.done && S.logged?.call === c.s.call && S.logged.t > c.opened) {
    c.done = 1; const d = h('div.logged', {role: 'status'}, h('b', {}, `${c.s.call} is in your log.`), h('span', {}, 'This closes by itself.')); c.body.replaceChildren(d); wf?.stop(); c.tick = null; c.state.textContent = ''; timer = setTimeout(() => cur === c && closeContact(false), 4500);
  }
  if (c.tick) { c.busy = 1; Promise.resolve(c.tick()).catch(e => console.error(e)).finally(() => c.busy = 0); }
}
