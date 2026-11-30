// [A337] The sponsor slot on the daily puzzles, and the enquiry form on /sponsor.
//
// A page marks where the slot goes with `data-sponsor="line"` (under the title) or
// `data-sponsor="card"` (on the result screen) and `data-page` naming itself. One request,
// edge-cached for a minute, says who is presenting today; nothing else on the page waits
// for it, and a failure leaves the slot empty rather than showing an error.
//
// A view is reported ONCE a day per page per browser, remembered here, so the sponsor's
// figure means "browsers that saw it today", not page loads. The button goes through our
// own redirect (/go/sponsor/<id>?from=<page>), which counts the click; the page is never
// told the sponsor's link.

const SP_SEEN_PREFIX = 'iplegends_sponsor_seen_';
const SP_JSON = {'Content-Type': 'application/json'};

function spDay(){ return new Date().toISOString().slice(0, 10); }    // UTC, as the server counts

function spGo(s, page){
  return `/go/sponsor/${encodeURIComponent(s.id)}?from=${encodeURIComponent(page)}`;
}

function spVars(s){
  return `--sp:${esc(s.colour)};--sp-deep:${esc(s.deep)};--sp-ink:${esc(s.ink)};--sp-on:${esc(s.on)}`;
}

function spLogo(s, size){
  return s.logo ? `<img class="sp-logo" src="${esc(s.logo)}" alt="" width="${size}" height="${size}" loading="lazy">` : '';
}

function spHouse(){
  return `<a class="sp-house" href="/sponsor">Your brand here? Sponsor Fine Leg XI</a>`;
}

function spLineHtml(s, page){
  if (!s) return spHouse();
  return `<span class="sp-tag">Sponsor</span><span class="sp-by">Today's puzzles presented by</span>
    <a class="sp-name" href="${spGo(s, page)}" rel="sponsored noopener" target="_blank"
       style="${spVars(s)}">${spLogo(s, 22)}<b>${esc(s.name)}</b></a>`;
}

function spCardHtml(s, page){
  if (!s) return `<div class="sp-card-house">${spHouse()}</div>`;
  return `<div class="sp-card" style="${spVars(s)}">
    <span class="sp-tag">Sponsor</span>
    <div class="sp-card-body">${spLogo(s, 52)}
      <div><div class="sp-card-name">${esc(s.name)}</div>
        ${s.tagline ? `<div class="sp-card-line">${esc(s.tagline)}</div>` : ''}</div></div>
    <a class="sp-cta" href="${spGo(s, page)}" rel="sponsored noopener" target="_blank">${esc(s.cta)}</a>
  </div>`;
}

// Once a day per page per browser. Yesterday's keys are cleared as we go.
function spSeen(s, pages){
  const day = spDay();
  try {
    for (let i = localStorage.length - 1; i >= 0; i--){
      const k = localStorage.key(i);
      if (k && k.startsWith(SP_SEEN_PREFIX) && !k.endsWith('_' + day)) localStorage.removeItem(k);
    }
  } catch(e){}
  pages.forEach(page => {
    const key = `${SP_SEEN_PREFIX}${s.id}_${page}_${day}`;
    try { if (localStorage.getItem(key)) return; localStorage.setItem(key, '1'); } catch(e){ return; }
    fetch('/api/sponsor/seen', {method: 'POST', headers: SP_JSON, keepalive: true,
      body: JSON.stringify({booking: s.id, page})}).catch(() => {});
  });
}

async function spLoad(){
  const els = [...document.querySelectorAll('[data-sponsor]')];
  if (!els.length) return;
  let s = null;
  try { s = (await api('/api/sponsor')).sponsor; } catch(e){ return; }
  els.forEach(el => {
    const page = el.dataset.page;
    el.innerHTML = el.dataset.sponsor === 'card' ? spCardHtml(s, page) : spLineHtml(s, page);
    el.classList.add('sp-on');
  });
  if (s) spSeen(s, [...new Set(els.filter(el => el.dataset.sponsor === 'line').map(el => el.dataset.page))]);
}

// --- the enquiry form on /sponsor --------------------------------------------------------

async function spEnquire(ev){
  ev.preventDefault();
  const f = ev.target, btn = document.getElementById('spSend'), note = document.getElementById('spNote');
  const body = {};
  ['name', 'brand', 'email', 'website', 'message', 'fax'].forEach(k => { body[k] = (f.elements[k].value || '').trim(); });
  await busyClick(btn, 'Sending…', async () => {
    try {
      await api('/api/sponsor/enquiry', {method: 'POST', headers: SP_JSON, body: JSON.stringify(body)});
      f.querySelectorAll('input, textarea, button').forEach(x => { x.disabled = true; });
      note.textContent = 'Thanks. We will reply to ' + body.email + ' within a few days.';
      note.classList.add('sp-sent');
    } catch(e){
      slip(e.message || 'That did not send. Try again, or email us.');
    }
  });
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', spLoad);
  else spLoad();
}
