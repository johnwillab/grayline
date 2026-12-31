// The end of the day: one button that saves, puts the radio back, checks it and turns it off.
import {S, $, h, act, btn, dlg, dist} from '/core.js';
let box, leaving, was = '';

export function offButton() { S.want_radio === false ? act('radio_on') : openFinish(false); }
export function openFinish(closing) { leaving = closing; was = ''; box = h('div.stack.finish'); dlg(closing ? 'Before you close' : 'Finish for today', box); draw(); }

function start(off, anyway) { S.fin = {...S.fin, stage: 'working', text: 'Saving today'}; draw(); act('finish', {off, anyway}).then(r => { if (!r) { S.fin.stage = ''; draw(); } }); }
const n = (k, one, many) => `${k} ${k === 1 ? one : many || one + 's'}`;

export function draw() {
  if (!box?.isConnected || !$('dlg').open) return;
  const f = S.fin || {}, t = (S.tasks || []).find(x => x.key === 'save'), key = f.stage + (f.text || '') + S.radio + S.saved_radio;
  if (f.stage === 'working') {
    if (was !== 'working') { was = 'working'; box.replaceChildren(h('p.big'), h('p.mute'), h('div.bar', {role: 'progressbar'}, h('i')), h('p.mute.small', {}, 'Leave the radio plugged in until this finishes.')); }
    box.children[0].textContent = f.text; box.children[1].textContent = t ? t.text : ' '; box.children[2].classList.toggle('idk', !t || t.done == null); box.querySelector('i').style.width = t?.done != null ? t.done * 100 + '%' : ''; return;
  }
  if (was === key) return; was = key;
  if (f.stage === 'done') {
    const s = f.summary, bits = [n(s.contacts, 'contact'), s.heard && `${n(s.heard, 'station')} heard`, s.received && `${n(s.received, 'message')} received`].filter(Boolean).join(', ');
    return box.replaceChildren(h('p.big', {}, f.text), h('p', {}, `Today: ${bits}.${s.far ? ` Farthest was ${s.far.call}, ${dist(s.far)}.` : ''}`),
      f.done.length ? h('details', {}, h('summary', {}, `${n(f.done.length, 'setting')} put back and checked`), h('div.scroll', {style: 'max-height:200px'}, h('table', {}, h('tbody', {}, f.done.map(([a, b, c]) => h('tr', {}, h('td', {}, a), h('td.num', {}, `${b} to ${c}`))))))) : '',
      h('div.row', {}, btn('Close the app', () => act('quit'), 'go'), btn('Start again', () => { act('radio_on'); $('dlg').close(); })));
  }
  if (f.stage === 'problem') return box.replaceChildren(h('p.bad.big', {}, f.text), h('p', {}, 'The saved settings are safe, so you can try again now or next time.'), h('div.row', {}, btn('Try again', () => start(true), 'go'), btn('Turn it off anyway', () => start(true, true)), leaving ? btn('Just close the app', () => act('quit')) : ''));
  const can = S.radio && S.saved_radio;
  box.replaceChildren(h('p', {}, S.manual ? 'This saves today and what you were doing. Turn the radio off yourself.' : can ? `This saves today and what you were doing, puts every radio setting back the way it was when you plugged in, checks them${S.can_off ? ', and turns the radio off' : ''}.` : 'The radio isn\'t connected. Today can still be saved, and the radio\'s own settings stay saved until it\'s plugged in again.'),
    h('div.row', {}, btn(can && S.can_off ? 'Power off' : can && !S.manual ? 'Finish' : 'Save today', () => start(true), 'go'), can && S.can_off ? btn('Put it back but leave it on', () => start(false)) : '', leaving ? btn('Just close the app', () => act('quit')) : ''),
    leaving && can && !S.manual ? h('p.mute.small', {}, 'If you just close, the radio keeps this app\'s settings until you open it again and finish from here.') : '');
}
