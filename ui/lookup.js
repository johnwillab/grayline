// Who someone is: the public license record, how far away they are, and what your log knows about them.
import {S, h, get, act, btn, field, toast, dlg, dist, dir, ago, $, meters} from '/core.js'; import {dialSpots} from '/app.js'; import {edit} from '/view_log.js';
export const CALL = /^(?=.*\d)(?=.*[A-Z])[A-Z0-9/]{3,14}$/;                      // looks like a whole callsign
const away = r => !!r.home && r.home !== r.call, town = r => (r.town || '').replace(/ (\d{5}|[A-Z]\d[A-Z] ?\d[A-Z]\d).*$/i, '');
// The short version, for one line: name, place and distance, and when you last worked them.
export const who = r => [r.found && r.name, r.found && !away(r) ? town(r) : r.country, r.km ? `${dist(r)} ${dir(r.deg)}` : ''].filter(Boolean).join(', ');
export const past = r => r.times ? `Worked ${r.times === 1 ? 'once' : r.times + ' times'}, last on ${meters(r.before[0].band)} ${r.before[0].mode}, ${ago(Date.parse(r.before[0].ts) / 1e3)}` : 'Not in your log yet';

export async function lookup(c) { c = c.trim().toUpperCase(); if (!CALL.test(c)) return toast('That doesn\'t look like a callsign.');
  // Your log and the map answer at once. A name from the license records can take a second, and fills in when it comes.
  const full = get('lookup', {call: c}); let r = await Promise.race([full.catch(() => 0), new Promise(done => setTimeout(done, 150))]);
  if (!r) try { r = {...await get('station', {call: c}), wait: true}; } catch (e) { return toast(e.message); }
  const hf = document.body.dataset.side === 'hf', spot = hf && dialSpots.list.find(s => s.call === r.call), g = h('input', {value: S.cfg.known[r.call] || '', placeholder: 'DN36qt', style: 'width:110px'}), name = h('div.stack'), place = h('p'), leave = f => () => { $('dlg').close(); f(); };
  const fill = () => {
    const same = r.at && r.at.length > 4 && r.at.toUpperCase() === S.cfg.grid.toUpperCase(), from = {'their license address': 'worked out from their license address', 'you set it': 'which you set'}[r.at_from] || r.at_from;
    const where = same ? `In your own grid square, ${r.at}` : r.at ? `${dist(r)} ${dir(r.deg)} (${r.deg}°). Grid ${r.at}, ${from}` : r.km != null ? `${dist(r)} ${dir(r.deg)}, measured to the middle of ${r.country}. Their grid isn't known` : r.wait ? '' : `The distance isn't known${away(r) ? ' until they give a grid' : ': there\'s no grid or address on file'}`;
    const none = r.wait ? 'Looking up their name...' : r.down ? 'The license records can\'t be reached right now.' : r.listed ? 'There\'s no license record for this callsign.' : `Names come from the US and Canadian license records${r.country ? `, which don't cover ${r.country}` : ''}. Their QRZ page may say who they are.`;
    name.replaceChildren(r.found ? h('p', {}, h('b', {style: 'font-size:21px'}, r.name), h('br'), `${r.town}. ${r.class ? r.class + ' class.' : ''}`) : h('p' + (r.wait ? '.mute' : ''), {}, none), away(r) && r.found ? h('p.mute', {}, `That's the record for ${r.home}. They may be away from home.`) : '');
    place.textContent = [r.country, where && where[0].toUpperCase() + where.slice(1)].filter(Boolean).map(x => x + '. ').join(''); };
  fill(); dlg(r.call, h('div.stack', {style: 'min-width:min(440px,80vw)'}, name, place,
    spot ? h('p.notice', {}, `On the air now: ${(spot.khz / 1e3).toFixed(4)} MHz ${spot.mode}${spot.park ? `, ${spot.park} ${spot.name || ''}` : ''}`) : '',
    r.times ? h('div', {}, h('h3', {}, `Worked ${r.times === 1 ? 'once' : r.times + ' times'}`), h('table', {}, h('tbody', {}, r.before.map(x => h('tr', {}, h('td.num', {}, x.ts.slice(0, 16).replace('T', ' ')), h('td', {}, `${meters(x.band)} ${x.mode}`), h('td', {}, [x.rst_sent, x.rst_rcvd].filter(Boolean).join(' / ')), h('td.mute', {}, x.park || x.comment))))), hf && r.times > r.before.length ? btn(`See all ${r.times} in the log`, leave(() => dispatchEvent(new CustomEvent('goto', {detail: ['Log', {q: r.home}]}))), 'plain') : '') : h('p.mute', {}, 'Not in your log yet.'),
    h('div.row', {}, spot && btn('Tune in', leave(() => dispatchEvent(new CustomEvent('contact', {detail: [spot]}))), 'go'), btn('Log a contact', () => edit({call: r.call, name: r.name, ...(away(r) ? {} : {state: r.state, grid: r.grid}), ...(spot ? {freq: spot.khz / 1e3, mode: spot.mode, park: spot.park} : {})})), h('a', {href: `https://www.qrz.com/db/${encodeURIComponent(r.home || r.call)}`, target: '_blank', rel: 'noopener noreferrer'}, 'Their QRZ page')),
    h('details', {}, h('summary', {}, 'Correct where they are'), h('div.stack', {}, h('p.mute.small', {}, 'A license address can be a post office box or an old home. If you know better, set their grid here and the app will use it everywhere.'), h('div.row', {}, field('Their grid', g), btn('Save', async b => { if (await act('settings', {changes: {known: {...S.cfg.known, [r.call]: g.value.trim()}}}, b)) lookup(c); }))))));
  if (r.wait) { Object.assign(r, {wait: false}, await full.catch(() => ({down: true}))); fill(); } }
