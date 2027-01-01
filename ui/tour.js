// The tutorial: one short card at a time, pointing at the real thing. It never presses anything for you.
import {S, $, h, btn, keep, bestBand, meters} from '/core.js'; import {on, fieldOn, shown} from '/features.js';
const show = p => dispatchEvent(new CustomEvent('goto', {detail: [p]})), nav = n => document.querySelector(`#nav [data-n="${n}"]`), main = q => () => $('main').querySelector(q);
const HF = [
  [null, 'A two-minute tour', () => `Grayline shows what your radio is doing and does the hard parts of each mode for you. Nothing in this tour transmits.${S.radio ? '' : ' Your radio isn\'t connected right now, so some readings are empty.'}`, 'Station'],
  ['#stop', 'Stop is always here', () => 'This ends any transmission right away. The Esc key does the same, on every page.'],
  ['.tune', 'Your frequency', () => S.manual ? 'This is where your radio should be. When it changes, turn the dial to match and press I\'ve set it.' : 'Scroll on a digit to tune, or click its top or bottom half. The line below shows the mode and power.'],
  ['#quick:not([hidden])', 'Radio controls', () => 'Power and the other controls you need for what you\'re doing. The list changes between Winlink, digital and voice. Choose controls lets you pick what each one shows.'],
  ['#lamp', 'On the air or not', () => 'Green means receiving. It turns coral and says On the air whenever you transmit.'],
  ['#dial', 'The band', () => S.cfg.license === 'none' ? 'Each mark is a station someone has reported. Click one to listen to it.' : 'The colored bars are where your license lets you send. Grayline won\'t transmit outside them. Each mark is a station: click one to tune to it.'],
  ['#nav', 'The pages', () => 'The Log keeps every contact. Every setting for both sides is in Settings, where you can also turn off parts you don\'t use.'],
  [main('.big'), 'The gold button', () => `Gold is always the main thing to do on a page. This one listens to FT8${bestBand() ? ` on ${meters(bestBand())}` : ''}, the easiest place to start. Listening never transmits.`, 'Station', 'ft8'],
  ['#ptabs', 'Making a contact', () => 'On the Digital page, press Start on a band, wait about 15 seconds, then click someone who is calling CQ. Grayline trades the reports and logs it. The tabs here switch to the other modes.', 'Digital', 'ft8'],
  [main('.scroll'), 'People on the air', () => 'Tune in opens a panel for that person with everything you need: their distance, what to say and a log button.', 'Spots'],
  ['#foot', 'What it\'s doing', () => 'Anything in progress shows here with the time left. Activity opens the full list, including why something didn\'t work.'],
  ['#find', 'Go anywhere', () => 'Type a callsign, a frequency, a grid square or a command. The / key opens it, and ? lists every shortcut.'],
  ['#off', 'When you finish', () => S.can_off === false ? 'This saves your day and puts the radio\'s settings back the way they were.' : 'This saves your day, puts the radio\'s settings back the way they were, and turns it off.'],
  ['#sides', 'The other side', () => 'Field is for VHF and UHF: APRS, running a net and emergency work. It has its own short tour.', 'Station', 'field']];
const FIELD = [
  [null, 'The VHF, UHF and field side', () => 'This side is for local radio: APRS, nets and deployments. The logs, scripts and forms work without a radio or the internet.', 'Overview'],
  ['#fhead > button', 'Connect your radio', () => 'Choose your radio or TNC in Settings first. After that, one press connects it.', 'Overview', 'aprs'],
  [() => nav('APRS'), 'APRS', () => 'See stations on a map and trade short messages. Your position is only sent when you press the button for it.', 'APRS'],
  [() => nav('Net control'), 'Run a net', () => 'Type a callsign to check someone in. Grayline keeps the list, the script and the clock. You do the talking.', 'Net control'],
  [() => nav('Deployment'), 'Deployments', () => 'Checklists, who is at which post, and ready-to-read reports for each job.', 'Deployment'],
  [() => nav('Meshtastic'), 'Meshtastic', () => 'Plug in a Meshtastic device and press Find my devices. Then send messages, see who is nearby and change its settings from here.', 'Meshtastic'],
  [() => nav('Records'), 'Records', () => 'Past nets and deployments, with ICS forms you can print or save.', 'Records'],
  ['#fhead .stopb', 'Stop sending', () => 'Cancels a timed beacon and any message still being repeated. Esc works too.', 'Overview']];

export const tourDue = side => S.cfg.setup && !(S.cfg.toured || []).includes(side) && !$('tour');
const seen = side => { if (!(S.cfg.toured || []).includes(side)) keep('toured', [...(S.cfg.toured || []), side]); };

export function startTour(side) {
  $('tour')?.remove(); const L = (side === 'field' ? FIELD : HF).filter(([, , , page, needs]) => (!page || shown(side, page)) && (!needs || (needs === 'field' ? fieldOn() : on(needs)))), hole = h('div.hole'), card = h('div.card', {role: 'dialog', ariaLabel: 'Tour', tabIndex: -1}), box = h('div', {id: 'tour'}, hole, card); let i = 0, target; document.body.append(box);
  const end = () => { removeEventListener('resize', place); removeEventListener('keydown', key, true); clearInterval(watch); box.remove(); seen(side); };
  const find = q => { const e = typeof q === 'function' ? q() : q && document.querySelector(q); return e && e.getClientRects().length ? e : null; };
  function place() { if (document.body.dataset.side !== side) return end(); target = find(L[i][0]); const r = target?.getBoundingClientRect(), W = innerWidth, H = innerHeight, c = card.getBoundingClientRect(), m = 16; box.classList.toggle('middle', !r); if (!r) { hole.style.cssText = ''; card.style.cssText = `left:${(W - c.width) / 2}px;top:${(H - c.height) / 2}px`; return; }
    const t = Math.max(4, r.top - 6), l = Math.max(4, r.left - 6), w = Math.min(W - 4, r.right + 6) - l, b = Math.min(H - 4, r.bottom + 6); hole.style.cssText = `left:${l}px;top:${t}px;width:${w}px;height:${b - t}px`;
    let x = Math.max(m, Math.min(W - c.width - m, l + w / 2 - c.width / 2)), y = b + 14 + c.height < H ? b + 14 : t - 14 - c.height; if (y < m) { y = Math.max(m, Math.min(H - c.height - m, t)); x = l + w + 14 + c.width < W ? l + w + 14 : Math.max(m, l - 14 - c.width); } card.style.cssText = `left:${x}px;top:${y}px`; }
  const go = j => { if (j >= L.length) return end(); i = j; const [, name, say, page] = L[i]; if (page) show(page); card.replaceChildren(h('h2', {}, name), h('p', {}, say()), h('div.row', {}, h('span.mute.small', {}, `${i + 1} of ${L.length}`), h('span.grow'), btn('Skip the tour', end, 'plain'), i ? btn('Back', () => go(i - 1)) : '', btn(i === L.length - 1 ? 'Finish' : 'Next', () => go(i + 1), 'go'))); place(); card.focus({preventScroll: true}); };
  const key = e => { if (e.key === 'Escape' || e.ctrlKey || e.metaKey) return; const f = {ArrowRight: () => go(i + 1), ArrowLeft: () => i && go(i - 1)}[e.key]; if (f) f(); if (e.key === 'Enter' && !e.target.closest?.('button')) go(i + 1); if (f || !['Tab', 'Enter', ' '].includes(e.key)) { e.preventDefault(); e.stopImmediatePropagation(); } }; // Esc still reaches the app, because it stops transmitting
  addEventListener('resize', place); addEventListener('keydown', key, true); const watch = setInterval(place, 400); go(0);
}
