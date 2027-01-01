// Setup: the first thing a new person sees, and where anyone changes radios. Nothing is kept until Save, and only one test here transmits.
import {S, A, $, h, get, act, btn, field, toast, poll, facts, fromGrid, toGrid, meters} from '/core.js'; import {worldMap} from '/map.js'; import {chooser as features, FEATURES} from '/features.js';
const ALL = [['use', 'What you use'], ['you', 'You'], ['radio', 'Radio'], ['sound', 'Sound and transmit'], ['bands', 'Bands and power'], ['extras', 'Extras'], ['check', 'Try it']];
const WHERE = {ft891: ['Yaesu FT-891', 'Connected by its own USB cable. Grayline has a driver made for this radio.'], hamlib: ['Another radio, by cable', 'Icom, Kenwood, Yaesu, Elecraft, Xiegu and about 300 more, by USB or serial.'], network: ['A radio another program shares', 'flrig or rigctld, on this computer or your network.'],
  manual: ['A radio with no control cable', 'You turn the dial yourself. Grayline does the sound and the timing.'], none: ['No HF radio', 'Spots, the log, Winlink over the internet, and the VHF and field side.']};
const KEY = {cat: ['By command', 'Through the same cable that controls the radio. Right for most radios with one USB cable.'], rts: ['A serial port\'s RTS line', 'Digirig and many other interfaces.'], dtr: ['A serial port\'s DTR line', 'Some home-made and older cables.'], cm108: ['The sound adapter\'s own pin', 'DRA boards, Digirig Lite and the AIOC cable.'],
  vox: ['VOX: the radio hears sound and transmits', 'SignaLink does this by itself. With a plain audio cable, turn VOX on at the radio.'], none: ['Don\'t transmit', 'Listening only.']};
// With the HF side off there's no radio, sound or band to ask about.
const uses = k => !C.off.includes(k), steps = () => ALL.filter(([k]) => uses('hf') || !['radio', 'sound', 'bands'].includes(k));
let I, models, C, step, done, first, live;

export async function openSetup(isFirst = false) {
  first = isFirst; const c = S.cfg; C = structuredClone({mycall: c.mycall, grid: c.grid, name: c.name, qth: c.qth, state: c.state, license: c.license, region: c.region, bands: c.bands, digital_top: c.digital_top, group: c.group, rig: c.rig, off: c.off || []}); models = null; step = first ? 'hello' : 'use';
  const box = $('setup'); box.hidden = false; box.replaceChildren(h('p.mute', {}, 'Looking at what\'s plugged in.')); await look();
  return new Promise(f => { done = () => { clearInterval(live); box.hidden = true; box.replaceChildren(); f(); }; draw(); });
}
async function look() { try { I = await get('setup'); } catch (e) { toast(e.message); I ||= {ports: [], sounds: {in: [], out: []}, cm108: [], engines: [], licenses: {}, regions: {}, bands: []}; } }

const R = (name, el, more) => h('label.set', {}, h('span', {}, name, more ? h('small', {}, more) : ''), el);
const text = (o, k, p = {}) => h('input', {value: o[k] ?? '', autocomplete: 'off', spellcheck: false, ...p, oninput: e => { o[k] = p.type === 'number' ? +e.target.value : e.target.value; p.after?.(); }});
const pick = (o, k, opts, f) => h('select', {onchange: e => { o[k] = typeof o[k] === 'number' ? +e.target.value : e.target.value; f?.(); }}, opts.map(([v, n]) => h('option', {value: v, selected: String(o[k]) === String(v)}, n)));
const cards = (o, k, opts, f) => h('div.choices', {role: 'radiogroup'}, Object.entries(opts).map(([v, [n, t]]) => h('button.choice', {type: 'button', role: 'radio', ariaChecked: String(o[k] === v), onclick: () => { o[k] = v; f?.(v); draw(); }}, h('b', {}, n), h('span', {}, t))));
const P = (t, ...k) => h('section.panel.stack', {}, t ? h('h2', {}, t) : '', ...k);

function draw() {
  clearInterval(live); const box = $('setup'); if (step === 'hello') return box.replaceChildren(hello());
  const STEPS = steps(), i = STEPS.findIndex(s => s[0] === step), body = PAGES[step](), msg = h('p.bad', {role: 'alert'});
  const on = async b => { if (step === 'extras') return save(b, msg); if (step === 'check') return done(); const w = wrong(step); if (w) return msg.textContent = w; move(i + 1); };
  box.replaceChildren(h('div.setupin', {}, h('header.row', {}, h('img', {src: '/grayline.svg', alt: '', width: 44, height: 44}), h('h1', {}, 'Setup'), h('span.grow'), first || step === 'check' ? '' : btn('Close without saving', () => done())),
    h('ol.steps', {style: `--n:${STEPS.length}`}, STEPS.map(([k, n], j) => h('li', {class: ''}, h('button', {type: 'button', ariaCurrent: k === step ? 'step' : null, className: j < i ? 'past' : '', disabled: k === 'check' ? step !== 'check' : step === 'check', onclick: () => { const w = j > i && STEPS.slice(0, j).map(s => wrong(s[0])).find(Boolean); w ? msg.textContent = w : move(j); }}, `${j + 1}. ${n}`)))),
    h('div.stack', {}, body), h('footer.row', {}, step === 'check' ? btn('Change something', () => move(1)) : i ? btn('Back', () => move(i - 1)) : first ? btn('Back', () => { step = 'hello'; draw(); }) : '', msg, h('span.grow'), btn(step === 'check' ? (first ? 'Open Grayline' : 'Done') : step === 'extras' ? 'Save and connect' : 'Next', on, 'go'))));
}
const move = j => { step = steps()[j][0]; draw(); $('setup').scrollTop = 0; };

// What's missing on a page, in plain words. The app checks everything again when it saves.
function wrong(k) {
  const r = C.rig;
  if (k === 'use') return !uses('hf') && !Object.keys(FEATURES).some(f => FEATURES[f][2] === 'field' && uses(f)) ? 'Leave at least one part on.' : '';
  if (k === 'you') return !C.license ? 'Choose your license.' : !C.mycall.trim() && C.license !== 'none' ? 'Enter your callsign.' : !fromGrid(C.grid) || C.grid.trim().length < 4 ? 'Click the map to set your grid square.' : '';
  if (k === 'radio') return !r.kind ? 'Choose how your radio is connected.' : ['hamlib', 'network'].includes(r.kind) && !r.model ? 'Choose your radio.' : ['ft891', 'hamlib'].includes(r.kind) && !r.port ? 'Choose the port your radio is on.' : r.kind === 'network' && !r.host ? 'Enter the other program\'s address.' : '';
  if (k === 'sound') return r.kind === 'none' ? '' : !r.ptt ? 'Choose how the computer makes the radio transmit.' : ['rts', 'dtr', 'cm108'].includes(r.ptt) && !r.ptt_port ? 'Choose the port that makes the radio transmit.' : !r.in || !r.out ? 'Choose both sound devices.' : '';
  if (k === 'bands') return r.kind !== 'none' && !C.bands.length ? 'Choose at least one band.' : '';
  return '';
}

function hello() { return h('div.hello', {}, h('img', {src: '/grayline.svg', alt: '', width: 96, height: 96}), h('h1', {}, 'Welcome to Grayline'),
  h('p', {}, 'Grayline runs your ham station from one window: FT8, Morse, Winlink mail, voice, pictures, the log, APRS and nets on VHF, and Meshtastic.'), h('p', {}, 'Setup takes about five minutes, and less if you only use some of it. Have your radio on and plugged in if you can. Grayline never transmits unless you press something that says so, and Stop is always at the top right.'),
  h('div.row', {}, btn('Set up my station', () => move(0), 'go'), btn('Try it with a pretend radio', b => act('practice', {}, b).then(r => r && toast('A practice window is opening. Nothing in it reaches a real radio.'))))); }

const PAGES = {
  use() { return [P('What will you use?', h('p.mute', {}, 'Turn off what you don\'t want to see. You can change this any time in Settings.'), ...features(C, draw))]; },
  you() {
    if (!uses('hf') && !uses('aprs')) C.license ||= 'none';           // no ham radio in use, so no license is needed
    const g = text(C, 'grid', {placeholder: 'FN31pr', style: 'width:120px', after: () => { const p = fromGrid(C.grid); if (p && C.grid.length > 3) map.home([p.lat, p.lon]); }}), p = fromGrid(C.grid || ''), map = worldMap(p && C.grid.length > 3 ? [p.lat, p.lon] : null, 250, null, (la, lo) => { C.grid = g.value = toGrid(la, lo); map.home([la, lo]); guess(la, lo); });
    const region = pick(C, 'region', Object.entries(I.regions)), guess = (la, lo) => { C.region = lo < -25 ? 2 : lo > 60 && la < 45 || lo > 145 ? 3 : 1; region.value = C.region; };
    const call = text(C, 'mycall', {placeholder: 'W1AW', style: 'width:130px;text-transform:uppercase'}), find = btn('Fill in from the US records', async b => { b.disabled = true; try { const r = await get('lookup', {call: C.mycall}); if (!r.found) toast('Not in the US license records. Fill in the rest by hand.'); else { const lic = {Technician: 'T', General: 'G', Advanced: 'A', Extra: 'E', 'Amateur Extra': 'E'}[r.class]; Object.assign(C, {name: C.name || (r.name || '').split(/[ ,]/)[0], state: r.state || C.state, grid: r.grid || C.grid, qth: C.qth || r.town?.replace(/ [\d-]{5,}$/, '') || '', license: lic || C.license, region: 2}); draw(); toast('Filled in. Check the grid: it comes from your license address.'); } } catch (e) { toast(e.message); } b.disabled = false; });
    return [P('Who you are', h('div.set', {}, h('span', {}, 'Callsign', h('small', {}, 'The lookup asks a public website about this callsign')), h('span.row', {}, call, find)), R('License', pick(C, 'license', [['', 'Choose'], ...Object.entries(I.licenses)]), 'Grayline won\'t transmit outside what it allows'), R('First name', text(C, 'name', {style: 'width:200px'}), 'Used in greetings and keyboard contacts'), R('Town and state or country', text(C, 'qth', {style: 'width:260px'}), 'Sent when someone asks where you are')),
      P('Where you are', h('p.mute', {}, 'Click your spot on the map. Drag to move it and scroll to zoom.'), map, h('div.row', {}, field('Grid square', g), field('Part of the world', region), field('US state, for weather warnings', text(C, 'state', {maxLength: 2, style: 'width:70px;text-transform:uppercase'}))))];
  },
  radio() {
    const r = C.rig, out = [P('How is your HF radio connected?', cards(r, 'kind', WHERE, k => { if (k === S.cfg.rig.kind) return Object.assign(r, structuredClone(S.cfg.rig)); r.model = k === 'network' ? 4 : 0; r.name = k === 'ft891' ? 'Yaesu FT-891' : k === 'manual' ? 'radio' : ''; r.port = k === 'ft891' ? 'auto' : ''; r.host = k === 'network' ? 'localhost:12345' : ''; r.ptt = {ft891: 'rts', hamlib: 'cat', network: 'cat', manual: 'vox', none: 'none'}[k]; r.ptt_port = k === 'ft891' ? 'auto' : ''; r.baud = 0; r.civ = ''; r.mixer = 0; }))];
    if (r.kind === 'network') { r.name ||= 'shared radio'; out.push(P('The other program', R('Program', pick(r, 'model', [[4, 'flrig'], [2, 'rigctld, or a program that acts like it']], () => { r.host = r.model === 4 ? 'localhost:12345' : 'localhost:4532'; draw(); })), R('Address', text(r, 'host', {style: 'width:230px'}), 'Use localhost if it runs on this computer'), tester())); }
    if (r.kind === 'manual') out.push(P('Your radio', R('What radio is it?', text(r, 'name', {style: 'width:230px'}), 'Used in messages'), h('p', {}, 'When Grayline needs a new frequency, it shows it at the top and waits until you say the dial is set. It can\'t read your power, meters or settings.')));
    if (r.kind === 'ft891') out.push(P('The radio\'s port', port(r, 'port', true), tester()));
    if (r.kind === 'hamlib') out.push(P('Your radio', chooser()), P('Its port', port(r, 'port'), R('Speed', pick(r, 'baud', [[0, 'Find it for me'], ...[4800, 9600, 19200, 38400, 57600, 115200].map(b => [b, b])]), 'Must match the radio\'s own menu'), /icom|xiegu/i.test(r.name) ? R('CI-V address', text(r, 'civ', {placeholder: 'Usual', style: 'width:90px'}), 'Only if you changed it in the radio') : '', tester()));
    return out;
  },
  sound() {
    const r = C.rig; if (r.kind === 'none') return [P('Nothing to do here', h('p', {}, 'With no HF radio there\'s no sound or transmitting to set up.'))];
    for (const w of ['in', 'out']) if (!r[w]) { const usb = I.sounds[w].find(d => /usb/i.test(d.name)); r[w] = usb?.id || ''; } // a radio or interface shows up as a USB sound device
    const L = w => pick(r, w, [['', 'Choose'], ...I.sounds[w].map(d => [d.id, d.name]), ...(r[w] && !I.sounds[w].some(d => d.id === r[w]) ? [[r[w], `${r[w].replace(/^plughw:CARD=|,DEV=0$/g, '')} (not plugged in)`]] : [])]), heard = h('p', {role: 'status'});
    const keys = Object.fromEntries(Object.entries(KEY).filter(([k]) => !(k === 'cat' && ['ft891', 'manual'].includes(r.kind)) && !(k === 'cm108' && !I.cm108.length && r.ptt !== k)));
    return [P('Sound', h('p.mute', {}, 'A radio with USB sound, or a sound interface, shows up as a USB device. Sound from the radio comes in; sound to transmit goes out.'), R('From the radio', L('in')), R('To the radio', L('out')), h('div.row', {}, btn('Listen for 3 seconds', async b => { heard.textContent = 'Listening.'; const x = await act('setup_listen', {device: r.in}, b); heard.className = x && x.db > -75 ? 'good' : 'warn'; heard.textContent = !x ? '' : x.db < -75 ? 'Silence. Check the cable and the radio\'s USB or data output level, or choose another device.' : x.db > -8 ? 'Very loud. Turn the radio\'s output level down a little.' : 'Sound is coming in. If it\'s hiss from the radio, this is the right one.'; }), btn('Look again', async () => { await look(); draw(); }), heard)),
      P('How does the computer make the radio transmit?', cards(r, 'ptt', keys, k => { r.ptt_port = r.kind === 'ft891' && k === 'rts' ? 'auto' : k === 'cm108' ? I.cm108[0]?.device || '' : ''; }), ['rts', 'dtr'].includes(r.ptt) ? port(r, 'ptt_port', r.kind === 'ft891') : r.ptt === 'cm108' ? R('Sound adapter', pick(r, 'ptt_port', I.cm108.map(c => [c.device, c.text]))) : '',
        r.ptt === 'cat' ? R('Mode for digital', pick(r, 'data', [['auto', 'The radio\'s own data mode'], ['usb', 'Plain USB']]), 'Choose plain USB if your radio has no data mode, or sends nothing in it') : '', h('p.mute', {}, 'You can test this at the end, after everything is saved.'))];
  },
  bands() {
    const r = C.rig, U = {T: ['80m', '40m', '15m', '10m', '6m', '2m', '70cm']}[C.license], can = I.bands.filter(b => !U || U.includes(b)); C.bands = C.bands.filter(b => can.includes(b));
    return [P('Which bands does your antenna cover?', h('p.mute', {}, 'Grayline only offers these, and never transmits on the others.'), h('div.picks', {}, can.map(b => h('label.c', {}, h('input', {type: 'checkbox', checked: C.bands.includes(b), onchange: e => { C.bands = I.bands.filter(x => x === b ? e.target.checked : C.bands.includes(x)); }}), meters(b)))), C.license === 'T' ? h('p.mute', {}, 'Technicians may only use Morse on 80, 40 and 15 meters.') : ''),
      r.kind === 'none' ? '' : P('Power', R('The most your radio can do, watts', text(r, 'watts', {type: 'number', min: 1, max: 1500, style: 'width:95px'})), R('The most for digital, watts', text(C, 'digital_top', {type: 'number', min: 1, max: 1500, style: 'width:95px'}), 'Digital signals are full power the whole time. Half the radio\'s power or less keeps it cool, and stay under what your tuner and antenna can take')),
      P('', h('p.mute', {}, C.license === 'other' ? 'Grayline knows the widest band edges for your part of the world, not your country\'s own rules. You are responsible for staying inside those.' : 'Grayline follows the US segments for your license. It leaves out 60 meters, which has its own channel and power rules.'))];
  },
  extras() {
    const engines = I.engines.filter(e => uses('hf') || e.name === 'Poppler' && uses('binder')), missing = engines.filter(e => !e.ok);
    return [!uses('hf') || !uses('winlink') ? '' : P('Winlink mail', I.own_pat && I.own_pat === C.mycall.trim().toUpperCase() ? h('p', {}, 'You already use Pat, so its password and settings are used as they are.') : R('Winlink password', h('input', {type: 'password', autocomplete: 'off', value: C.winlink || '', placeholder: I.winlink ? 'Saved. Type to replace it' : 'Leave empty to skip', style: 'width:240px', oninput: e => C.winlink = e.target.value}), 'Kept on this computer. No account yet? Send your first message and Winlink makes one')),
      P('Your group', R('Club or emergency group', text(C, 'group', {placeholder: 'ARES, RACES, club name', style: 'width:230px'}), 'Fills in the agency box on field forms')),
      !engines.length ? '' : P('Helper programs', h('p', {}, missing.length ? 'Grayline uses these free programs. Everything else works without the missing ones.' : 'Everything is installed.'), h('div', {}, engines.map(e => h('div.set', {}, h('span', {}, `${e.name}`, h('small', {}, e.for)), e.ok ? h('span.good', {}, 'Installed') : h('span.row', {}, h('span.warn', {}, 'Missing'), !I.windows && e.package ? h('code', {}, `sudo apt install ${e.package}`) : h('a', {href: e.link, target: '_blank', rel: 'noopener noreferrer'}, 'Get it'))))), missing.length ? h('div', {}, btn('Look again', async () => { await look(); draw(); })) : ''),
      uses('aprs') ? P('VHF and UHF', h('p', {}, 'Choose your VHF or UHF radio in Settings after this. Any radio or TNC that speaks KISS will do, by Bluetooth, USB or network.')) : '',
      uses('mesh') ? P('Meshtastic', h('p', {}, 'After this, open Meshtastic on the field side and press Find my devices.')) : ''].filter(Boolean);
  },
  check() {
    const a = h('div.set'), b = h('div.set'), c = h('div.set'), r = S.cfg.rig, says = h('p', {role: 'status'}), row = (el, name, ok, t) => el.replaceChildren(h('span', {}, name), h('span.' + (ok === null ? 'mute' : ok ? 'good' : 'warn'), {}, t));
    const key = btn('Transmit for one second', async e => { says.className = ''; says.textContent = 'Transmitting.'; const x = await act('setup_key', {}, e); says.className = x ? 'good' : 'bad'; says.textContent = !x ? 'It didn\'t work. The reason is at the bottom of the screen.' : x.seen === false ? 'The command went out, but the radio didn\'t say it was transmitting. Did its transmit light come on?' : x.seen ? 'The radio transmitted and stopped. Keying works.' : 'Done. Did the radio\'s transmit light come on for a second?'; });
    const hf = !(S.cfg.off || []).includes('hf'), t = () => { a.hidden = c.hidden = !hf; row(a, r.kind === 'none' || S.manual ? 'HF radio' : S.rig, r.kind === 'none' ? null : S.radio, r.kind === 'none' ? 'None' : S.radio ? (S.manual ? 'Ready. You turn the dial' : `Connected, ${(S.freq / 1e6).toFixed(4)} MHz ${S.mode}`) : S.radio_msg || 'Looking for the radio'); row(b, 'Callsign and grid', true, [S.cfg.mycall || 'Listening only', S.cfg.grid].join(', ')); row(c, 'Bands', S.cfg.bands.length ? true : null, S.cfg.bands.map(meters).join(', ') || 'None'); key.disabled = !S.radio; }; t(); live = setInterval(t, 500);
    return [P('Saved', a, b, c), !hf || r.kind === 'none' || r.ptt === 'none' || S.cfg.license === 'none' ? '' : P('Test transmitting', h('p', {}, 'This makes the radio transmit for one second with no sound, so almost nothing goes out. Connect an antenna or dummy load first, and put the radio in USB or its data mode.'), h('div.row', {}, key, says)),
      first ? P('What\'s next', h('p', {}, 'A short tour starts when you open Grayline. You can skip it, and see it again from Settings.')) : ''];
  }};

function port(o, k, auto) { const L = I.ports, known = L.some(p => p.stable === o[k]); return h('div.stack', {}, R('Port', pick(o, k, [['', 'Choose'], ...(auto ? [['auto', 'Find it for me']] : []), ...L.map(p => [p.stable, `${p.device.replace('/dev/', '')}. ${p.about || p.text}`]), ...(o[k] && o[k] !== 'auto' && !known ? [[o[k], `${o[k].split('/').pop().slice(0, 50)} (not plugged in)`]] : [])], draw), L.length ? 'If two look alike, unplug the radio and press Look again to see which one goes' : 'No serial or USB ports found. Plug the radio in, turn it on, then look again'), h('div', {}, btn('Look again', async () => { await look(); draw(); }))); }

function chooser() {
  const r = C.rig, q = h('input', {type: 'search', placeholder: 'Type the model, like 7300', style: 'width:100%', ariaLabel: 'Find your radio', oninput: () => list()}), out = h('div.scroll.rigs', {}), now = h('p', {}, r.model ? h('b', {}, r.name) : 'Nothing chosen yet.');
  const squash = s => s.toLowerCase().replace(/[^a-z0-9]/g, ''), list = () => { const k = squash(q.value), hit = (models || []).filter(m => !k || squash(m.make + m.model).includes(k)).slice(0, 80); out.replaceChildren(...(hit.length ? hit.map(m => h('button', {type: 'button', ariaPressed: String(m.id === r.model), onclick: () => { r.model = m.id; r.name = `${m.make} ${m.model}`.trim(); draw(); }}, h('span', {}, `${m.make} ${m.model}`), m.status === 'Stable' ? '' : h('small.mute', {}, m.status))) : [h('p.mute', {}, models ? models.length ? 'Nothing matches. Try a close relative, or choose no control cable.' : 'Hamlib isn\'t installed, so the list is empty. The Extras page says how to get it.' : 'Loading the list.')])); };
  if (models) list(); else { list(); get('models').then(x => { models = x.models; const seen = I.ports.map(p => /^IC-/.test(p.about) && models.find(m => squash(m.model) === squash(p.about))).find(Boolean); if (seen && !r.model) { r.model = seen.id; r.name = `${seen.make} ${seen.model}`; now.replaceChildren(h('b', {}, r.name), ' was found on a port.'); } list(); }).catch(e => toast(e.message)); }
  return h('div.stack', {}, now, q, out);
}

function tester() { const r = C.rig, out = h('p', {role: 'status'}); return h('div.row', {}, btn('Test the connection', async b => { const w = wrong('radio'); if (w) return out.textContent = w; out.className = 'mute'; out.textContent = r.kind === 'hamlib' && !r.baud ? 'Trying each speed. This can take a minute.' : 'Asking the radio.';
  const x = await act('setup_test', {rig: r, bauds: r.kind === 'hamlib' && !r.baud ? [115200, 38400, 19200, 9600, 4800, 57600] : []}, b); if (!x) return out.textContent = ''; if (x.ok && r.kind === 'hamlib' && x.baud) r.baud = x.baud; out.className = x.ok ? 'good' : 'bad'; out.textContent = x.ok ? `It works. The radio is on ${(x.freq / 1e6).toFixed(4)} MHz, ${x.mode}${x.baud && r.kind === 'hamlib' ? `, at speed ${x.baud}` : ''}.${x.power == null ? ' Its power can\'t be read from here.' : ''}` : x.why; }), h('span.mute.small', {}, 'Only reads. Never transmits.'), out); }

async function save(b, msg) { if (!uses('hf')) { C.rig.kind ||= 'none'; } const STEPS = steps(), j = STEPS.findIndex(s => wrong(s[0])); if (j >= 0) { const w = wrong(STEPS[j][0]); move(j); return toast(w); }
  const r = await act('setup_save', {...C, region: +C.region}, b); if (!r) return; delete C.winlink; await facts(); await poll(); move(steps().length - 1); }
