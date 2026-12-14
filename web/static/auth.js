// Shared sign-in/register UI, loaded by every page (home, draft, season, rooms, room,
// profile) -- a sibling to common.js/reveal.js in the same "duplicate small markup,
// share the logic in one file" pattern the multi-page split already established. Login
// state is genuinely global (the session cookie rides every request automatically), so
// unlike DRAFT_MODE there is nothing to carry between pages on navigation -- each page's
// own boot() just calls loadMe() once.
//
// Never a login wall: nothing here blocks or gates ordinary play. Being logged in is
// purely additive elsewhere (a room's own name field pre-fills, a completed game gets
// saved) -- this file's own job is only the sign-in/register control and the modal.

let ME = null;

async function loadMe(){
  ME = await api('/api/auth/me');
  renderAuthArea();
  syncKitToAccount();
  // [A151] A page showing your kit repaints: the account's copy wins over this browser's.
  document.dispatchEvent(new Event('kitchange'));
  // [A330] A page that shows something only to a pass holder redraws once it knows who you are.
  document.dispatchEvent(new Event('meloaded'));
  notifAfterMe();
  return ME;
}

function renderAuthArea(){
  const el = $('#authArea');
  if (!el) return;
  if (ME && ME.account_id){
    // Signed in: an identity chip that says where it GOES. "Hi, name" was a greeting, not
    // a destination -- nothing about it suggested a career page sat behind it.
    const initial = (ME.username[0] || '?').toUpperCase();
    // [A154] Admins get a way into the console. Only a signpost: /api/admin/* checks
    // again on every request, so hiding or showing this decides nothing.
    const adminLink = ME.is_admin
      ? '<a href="/admin" class="auth-admin" title="Admin console">Admin</a>' : '';
    // [A330] A way to the passes for everyone signed in; a holder reads it as "Your pass".
    const passLink = `<a href="/premium" class="auth-admin auth-passlink" title="${ME.premium ? 'Your pass' : 'Get a pass'}" aria-label="${ME.premium ? 'Your pass' : 'Get a pass'}">★<span class="auth-passlink-text"> ${ME.premium ? 'Your pass' : 'Pass'}</span></a>`;
    el.innerHTML = `${adminLink}${passLink}${notifBellHtml()}
      <a href="/profile" class="auth-me" title="Your player card">
        <span class="auth-avatar">${initial}</span>
        <span class="auth-me-text">
          <b>${esc(ME.username)}${ME.premium ? '<span class="auth-pass" title="' + esc(ME.premium.name) + '">★</span>' : ''}</b>
          <em>Player card →</em>
        </span>
      </a>
      <button class="auth-out" onclick="submitLogout(this)">Sign out</button>`;
  } else {
    // Signed out: a real button carrying its own reason. "Sign in" alone states a
    // mechanism and no benefit, which is a poor trade to ask of someone who can already
    // play the entire game without an account.
    el.innerHTML = `
      <button class="auth-cta" onclick="openAuthModal()">
        <span class="auth-cta-main">Sign in</span>
        <span class="auth-cta-sub">Save your career</span>
      </button>`;
  }
}

// The modal's chrome is built here rather than added to ten copies of the markup -- the
// same "duplicate small markup, share the logic" split the page split already uses, except
// here the markup is big enough that duplicating it would guarantee drift.
const AUTH_COPY = {
  login: ['Welcome back', 'Your card, your caps and every game you have saved.'],
  register: ['Save your career', 'Runs, wickets, titles and both caps -- kept across every game you play.'],
  inbox: ['Check your inbox', 'Confirm your email to finish signing in.'],
  forgot: ['Forgot your password?', "We'll email you a link to choose a new one."],
};

// [A343] The details typed into Sign in or Register, kept so "Send again" and "Wrong
// address?" can prove they know the password without asking for it twice.
let AUTH_PENDING = null;

function ensureAuthChrome(){
  const frame = document.querySelector('#authOverlay .scorecard-frame');
  if (!frame || frame.querySelector('.auth-hero')) return;
  const hero = document.createElement('div');
  hero.className = 'auth-hero';
  hero.innerHTML = `<div class="auth-hero-eyebrow">Fine Leg XI</div>
    <div class="auth-hero-title" id="authHeroTitle"></div>
    <div class="auth-hero-sub" id="authHeroSub"></div>`;
  frame.insertBefore(hero, frame.firstChild);
  // Everything that was already in the frame becomes the body, so the hero can sit flush
  // against the top edge while the form keeps its own padding.
  const body = document.createElement('div');
  body.className = 'auth-body';
  while (hero.nextSibling) body.appendChild(hero.nextSibling);
  frame.appendChild(body);
  const perks = document.createElement('ul');
  perks.className = 'auth-perks';
  perks.innerHTML = ['Every completed game saved to your card',
                     'Your Orange Cap and Purple Cap, all-time',
                     'Your name filled in automatically in rooms']
                     .map(t => `<li>${t}</li>`).join('');
  body.appendChild(perks);
}

function setAuthCopy(tab){
  const [title, sub] = AUTH_COPY[tab] || AUTH_COPY.register;
  const t = $('#authHeroTitle'), u = $('#authHeroSub');
  if (t) t.textContent = title;
  if (u) u.textContent = sub;
}

function openAuthModal(tab){
  ensureAuthChrome();
  pickAuthTab(tab || 'register');   // registering is the point of the prompt, so lead with it
  $('#authError').textContent = '';
  $('#authOverlay').classList.remove('hide');
}

function closeAuthModal(e){
  if (e && e.target !== e.currentTarget) return;   // a click inside the frame stays open
  $('#authOverlay').classList.add('hide');
}

function pickAuthTab(tab){
  document.querySelectorAll('#authTabs .room-choice')
    .forEach(b => b.classList.toggle('sel', b.dataset.tab === tab));
  $('#authTabs').classList.toggle('hide', tab === 'inbox' || tab === 'forgot');
  $('#authLoginPanel').classList.toggle('hide', tab !== 'login');
  $('#authRegisterPanel').classList.toggle('hide', tab !== 'register');
  const inbox = $('#authInboxPanel'), forgot = $('#authForgotPanel');
  if (inbox) inbox.classList.toggle('hide', tab !== 'inbox');
  if (forgot) forgot.classList.toggle('hide', tab !== 'forgot');
  const perks = document.querySelector('#authOverlay .auth-perks');   // a reason to sign up,
  if (perks) perks.classList.toggle('hide', tab === 'inbox' || tab === 'forgot');   // not to reset
  $('#authError').textContent = '';
  setAuthCopy(tab);
}

// [A343] An email went out; say where, and offer to send it again or fix the address.
function showInbox(message, identifier, password){
  AUTH_PENDING = {identifier, password};
  $('#authInboxLead').textContent = message;
  $('#authFixEmail').classList.add('hide');
  pickAuthTab('inbox');
}

function showForgot(){
  const typed = $('#authLoginIdentifier').value.trim();
  $('#authForgotIdentifier').value = typed;
  $('#authForgotNote').textContent = '';
  pickAuthTab('forgot');
}

function toggleFixEmail(){
  $('#authFixEmail').classList.toggle('hide');
  $('#authFixEmailInput').focus();
}

async function submitResend(ctrl){
  if (!AUTH_PENDING) return;
  await busyClick(ctrl, 'Sending…', async () => {
    try {
      const r = await api('/api/auth/resend', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(AUTH_PENDING)});
      $('#authError').textContent = '';
      $('#authInboxLead').textContent = `Sent again to ${r.email}. Follow the link in it to sign in.`;
    } catch(e){ $('#authError').textContent = e.message; }
  });
}

async function submitFixEmail(ctrl){
  if (!AUTH_PENDING) return;
  const email = $('#authFixEmailInput').value.trim();
  if (!email){ $('#authError').textContent = 'Enter your email.'; return; }
  await busyClick(ctrl, 'Sending…', async () => {
    try {
      const r = await api('/api/auth/email', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({...AUTH_PENDING, email})});
      // The address changed, so signing in by the old one no longer would.
      if (AUTH_PENDING.identifier.includes('@')) AUTH_PENDING.identifier = email;
      $('#authError').textContent = '';
      $('#authFixEmail').classList.add('hide');
      $('#authInboxLead').textContent = `Sent to ${r.email}. Follow the link in it to sign in.`;
    } catch(e){ $('#authError').textContent = e.message; }
  });
}

async function submitForgot(ctrl){
  const identifier = $('#authForgotIdentifier').value.trim();
  if (!identifier){ $('#authError').textContent = 'Enter your username or email.'; return; }
  await busyClick(ctrl, 'Sending…', async () => {
    try {
      await api('/api/auth/forgot', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({identifier})});
      $('#authError').textContent = '';
      // Worded the same whether or not the account exists: the server will not say.
      $('#authForgotNote').textContent = "If that matches an account, a reset link is on its way. It works for an hour.";
    } catch(e){ $('#authError').textContent = e.message; }
  });
}

async function submitLogin(ctrl){
  const identifier = $('#authLoginIdentifier').value.trim();
  const password = $('#authLoginPassword').value;
  if (!identifier || !password){ $('#authError').textContent = 'Enter your details.'; return; }
  await busyClick(ctrl, 'Signing in…', async () => {
    try {
      ME = await api('/api/auth/login', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({identifier, password})});
      // [A314] The login answer carries no pass or admin flag; /me does, so the page knows
      // what this account may choose without a reload.
      try { ME = await api('/api/auth/me'); } catch(e){ /* the login stands; /me is a nicety */ }
      renderAuthArea();
      syncKitToAccount();
      document.dispatchEvent(new Event('kitchange'));
      document.dispatchEvent(new Event('signedin'));     // a page that was waiting on who you are
      $('#authOverlay').classList.add('hide');
    } catch(e){
      // [A343] Right password, unconfirmed email: the server has sent a link and says where.
      if (e.status === 403) showInbox(e.message, identifier, password);
      else $('#authError').textContent = e.message;
    }
  });
}

async function submitRegister(ctrl){
  const username = $('#authRegisterUsername').value.trim();
  const email = $('#authRegisterEmail').value.trim();
  const password = $('#authRegisterPassword').value;
  if (!username || !email || !password){
    $('#authError').textContent = 'Fill in every field.'; return;
  }
  await busyClick(ctrl, 'Creating account…', async () => {
    try {
      // [A343] Registering signs nobody in: it emails a link, and following it does.
      const r = await api('/api/auth/register', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({username, email, password})});
      showInbox(`We've sent a link to ${r.email}. Follow it to confirm your email and sign in.`,
                username, password);
    } catch(e){ $('#authError').textContent = e.message; }
  });
}

async function submitLogout(ctrl){
  await busyClick(ctrl, null, async () => {
    try { await api('/api/auth/logout', {method:'POST'}); } catch(e){ /* clear locally regardless */ }
    ME = {account_id: null, username: null};
    renderAuthArea();
    document.dispatchEvent(new Event('kitchange'));
  });
}

// [A343] The confirmation link usually opens in a new tab and signs THAT tab in. When the
// player comes back to this one, notice the shared cookie and carry on where they were --
// close the dialog and tell the page, exactly as signing in here would have.
document.addEventListener('visibilitychange', async () => {
  if (document.visibilityState !== 'visible' || !AUTH_PENDING) return;
  try {
    await loadMe();
    if (ME && ME.account_id){
      AUTH_PENDING = null;
      document.dispatchEvent(new Event('signedin'));
      const overlay = $('#authOverlay');
      if (overlay) overlay.classList.add('hide');
    }
  } catch(e){ /* still signed out; the dialog stays */ }
});


/* --- notifications [A382] ---------------------------------------------------------------
   The bell beside the player card. The count arrives with GET /api/auth/me, which every
   page already calls, so the bell costs no request until it is opened. Follows and pass
   decisions come from the server (web/notifications.py); the newest announcement comes
   from the static feed, read here, because the function does not carry the site's static
   files. Which announcement you have seen is kept on this device. */

const NOTIF_NEWS_KEY = 'iplegends_notif_news_v1';
const NOTIF_NEWS_DAYS = 14;         // an announcement older than this is not news
const NOTIF_REFRESH_MS = 3 * 60 * 1000;
const NOTIF_KINDS = [['follow', 'Follows'], ['pass', 'Passes'], ['news', "What's new"]];
let NOTIF_NEWS = null;              // the newest announcement, once read
let NOTIF_NEWS_ASKED = false;
let NOTIF_OPEN = false;
let NOTIF_FEED = null;
let NOTIF_ME_AT = 0;

function notifNewsUnread(){
  if (!NOTIF_NEWS || !ME || !ME.account_id) return false;
  if ((ME.notif_off || []).includes('news')) return false;
  let seen = null;
  try { seen = localStorage.getItem(NOTIF_NEWS_KEY); } catch(e){}
  return seen !== NOTIF_NEWS.slug;
}

function notifCount(){
  if (!ME || !ME.account_id) return 0;
  return (ME.notif_unread || 0) + (notifNewsUnread() ? 1 : 0);
}

function notifBellHtml(){
  const n = notifCount();
  const label = n ? `Notifications, ${n} unread` : 'Notifications';
  return `<button class="auth-bell${n ? ' has-new' : ''}" type="button" onclick="toggleNotif(event)"
      aria-label="${label}" title="${label}" aria-haspopup="dialog" aria-expanded="${NOTIF_OPEN}">
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="none"
      stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"
      d="M6 16V11a6 6 0 0 1 12 0v5l1.6 2H4.4L6 16zM10 20.5a2.2 2.2 0 0 0 4 0"/></svg>
    ${n ? `<span class="auth-bell-n">${n > 9 ? '9+' : n}</span>` : ''}</button>`;
}

function notifRedrawBell(){
  const b = document.querySelector('#authArea .auth-bell');
  if (!b) return;
  const t = document.createElement('div');
  t.innerHTML = notifBellHtml();
  b.replaceWith(t.firstElementChild);
}

async function notifLoadNews(){
  if (NOTIF_NEWS_ASKED) return;
  NOTIF_NEWS_ASKED = true;
  try {
    const r = await fetch('/announcements/latest.json');
    const posts = (await r.json()).posts || [];
    const p = posts[0];
    if (p && (Date.now() - Date.parse(p.date + 'T00:00:00Z')) < NOTIF_NEWS_DAYS * 864e5) NOTIF_NEWS = p;
  } catch(e){ /* no news is fine */ }
  notifRedrawBell();
}

function notifAfterMe(){
  NOTIF_ME_AT = Date.now();
  if (ME && ME.account_id && !(ME.notif_off || []).includes('news')) notifLoadNews();
}

// The count is refreshed when the player comes back to the tab, and now and then while
// they are on it -- without loadMe's page-wide events, since nothing else has changed.
async function notifRefresh(){
  if (!ME || !ME.account_id || document.visibilityState !== 'visible') return;
  if (Date.now() - NOTIF_ME_AT < 60 * 1000) return;
  NOTIF_ME_AT = Date.now();
  try {
    const m = await api('/api/auth/me');
    if (!m.account_id || m.account_id !== ME.account_id) return;
    ME.notif_unread = m.notif_unread; ME.notif_off = m.notif_off;
    notifRedrawBell();
  } catch(e){ /* try again later */ }
}
document.addEventListener('visibilitychange', notifRefresh);
setInterval(notifRefresh, NOTIF_REFRESH_MS);

function notifAgo(iso){
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return Math.floor(s / 60) + 'm ago';
  if (s < 86400) return Math.floor(s / 3600) + 'h ago';
  return Math.floor(s / 86400) + 'd ago';
}

function notifAvatar(it){
  if (it.kind === 'follow'){
    if (it.kit && typeof kitBadge === 'function' && typeof META !== 'undefined' && META) return kitBadge(it.kit, 'notif-kit');
    return `<span class="notif-av">${esc((it.username || '?')[0].toUpperCase())}</span>`;
  }
  return `<span class="notif-av notif-av-${it.kind}">${it.kind === 'pass' ? '★' : '✦'}</span>`;
}

function notifItemHtml(it, i){
  const action = it.kind === 'follow' && !it.you_follow
    ? `<button class="act notif-act" onclick="notifFollowBack(event, this, ${i})">Follow back</button>` : '';
  return `<li class="notif-item${it.unread ? ' unread' : ''}">
    <a class="notif-link" href="${esc(it.link)}">${notifAvatar(it)}
      <span class="notif-body"><span class="notif-text">${esc(it.text)}</span>
      <span class="notif-when">${it.when}</span></span></a>${action}</li>`;
}

function notifPanelHtml(){
  const items = [];
  if (NOTIF_NEWS && !(ME.notif_off || []).includes('news')){
    items.push({kind: 'news', link: NOTIF_NEWS.path, unread: notifNewsUnread(),
                text: `New: ${NOTIF_NEWS.title}`, when: NOTIF_NEWS.date, at: NOTIF_NEWS.date + 'T00:00:00Z'});
  }
  // A kind muted while the panel is open goes at once, not on the next fetch.
  for (const it of (NOTIF_FEED ? NOTIF_FEED.items : []))
    if (!(ME.notif_off || []).includes(it.kind)) items.push({...it, when: notifAgo(it.at)});
  items.sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  NOTIF_SHOWN = items;
  const off = ME.notif_off || [];
  const list = NOTIF_FEED === null ? '<p class="notif-empty">Loading…</p>'
    : items.length ? `<ul class="notif-list">${items.map(notifItemHtml).join('')}</ul>`
    : `<p class="notif-empty">Nothing yet. When someone follows you, it shows up here.
        <a href="/profile#social">Find players to follow</a></p>`;
  return `<div class="notif-head"><b>Notifications</b>
      <button class="notif-x" type="button" onclick="closeNotif()" aria-label="Close">×</button></div>
    ${list}
    <details class="notif-prefs"><summary>Choose what to show</summary>
      ${NOTIF_KINDS.map(([k, label]) => `<label><input type="checkbox" ${off.includes(k) ? '' : 'checked'}
        onchange="notifMute('${k}', !this.checked)"> ${label}</label>`).join('')}</details>`;
}
let NOTIF_SHOWN = [];

function notifPanel(){
  let p = document.getElementById('notifPanel');
  if (!p){
    p = document.createElement('div');
    p.id = 'notifPanel';
    p.className = 'notif-panel hide';
    p.setAttribute('role', 'dialog');
    p.setAttribute('aria-label', 'Notifications');
    document.body.appendChild(p);
  }
  return p;
}

function notifPlace(){
  const p = notifPanel(), b = document.querySelector('#authArea .auth-bell');
  if (!b || window.innerWidth <= 560){ p.style.top = ''; p.style.right = ''; return; }
  const r = b.getBoundingClientRect();
  p.style.top = (r.bottom + 10) + 'px';
  p.style.right = Math.max(10, window.innerWidth - r.right - 8) + 'px';
}

async function toggleNotif(e){
  if (e) e.stopPropagation();
  if (NOTIF_OPEN){ closeNotif(); return; }
  NOTIF_OPEN = true;
  const p = notifPanel();
  NOTIF_FEED = null;
  p.innerHTML = notifPanelHtml();
  notifPlace();
  p.classList.remove('hide');
  notifRedrawBell();
  try {
    NOTIF_FEED = await api('/api/notifications');
    if (!NOTIF_OPEN) return;
    ME.notif_off = NOTIF_FEED.off;
    p.innerHTML = notifPanelHtml();
    // Looking IS reading: the badge clears once the list is on screen, and the items keep
    // their unread mark until the panel is closed so the player can see which were new.
    if ((ME.notif_unread || 0) > 0) api('/api/notifications/seen', {method: 'POST'}).catch(() => {});
    ME.notif_unread = 0;
    if (NOTIF_NEWS) { try { localStorage.setItem(NOTIF_NEWS_KEY, NOTIF_NEWS.slug); } catch(err){} }
    notifRedrawBell();
  } catch(err){
    if (NOTIF_OPEN) p.innerHTML = `<div class="notif-head"><b>Notifications</b>
      <button class="notif-x" type="button" onclick="closeNotif()" aria-label="Close">×</button></div>
      <p class="notif-empty">${esc(err.message || "Couldn't load your notifications.")}</p>`;
  }
}

function closeNotif(){
  NOTIF_OPEN = false;
  const p = document.getElementById('notifPanel');
  if (p) p.classList.add('hide');
  notifRedrawBell();
}

async function notifFollowBack(e, btn, i){
  e.preventDefault(); e.stopPropagation();
  const it = NOTIF_SHOWN[i];
  if (!it) return;
  btn.disabled = true;
  try {
    await api(`/api/players/${encodeURIComponent(it.username)}/follow`, {method: 'POST'});
    // the shown copy and the fetched item both, so a redraw keeps "Following"
    for (const f of (NOTIF_FEED ? NOTIF_FEED.items : [])) if (f.username === it.username) f.you_follow = true;
    it.you_follow = true;
    btn.replaceWith(Object.assign(document.createElement('span'), {className: 'notif-done', textContent: 'Following'}));
  } catch(err){ btn.disabled = false; if (typeof slip === 'function') slip(err.message); }
}

async function notifMute(kind, muted){
  try {
    const r = await api('/api/notifications/mute', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({kind, muted})});
    ME.notif_off = r.off;
    if (kind === 'news' && !muted) notifLoadNews();
    // the server leaves a muted kind out of the list, so turning one back on asks again
    if (kind !== 'news' && !muted && NOTIF_OPEN){
      try { NOTIF_FEED = await api('/api/notifications'); } catch(err){ /* keep what is shown */ }
    }
    const p = document.getElementById('notifPanel');
    if (p && NOTIF_OPEN){ const open = p.querySelector('details')?.open; p.innerHTML = notifPanelHtml();
      if (open) p.querySelector('details').open = true; }
    notifRedrawBell();
  } catch(err){ if (typeof slip === 'function') slip(err.message); }
}

document.addEventListener('click', (e) => {
  if (!NOTIF_OPEN) return;
  const p = document.getElementById('notifPanel');
  if (p && !p.contains(e.target)) closeNotif();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && NOTIF_OPEN) closeNotif(); });
window.addEventListener('resize', () => { if (NOTIF_OPEN) notifPlace(); });

/* [A382] A small Follow button for a username wherever names are listed (the boards).
   Whom you already follow is asked once a page, so the boards stay cached for everyone. */
let FOLLOWING = null;
function followingLoad(){
  if (!ME || !ME.account_id) return Promise.resolve(null);
  if (!FOLLOWING) FOLLOWING = api('/api/me/following')
    .then(r => new Set((r.following || []).map(u => u.toLowerCase())))
    .catch(() => { FOLLOWING = null; return null; });
  return FOLLOWING;
}

// Synchronous, for drawing: empty until followingLoad() has resolved.
let FOLLOWING_SET = null;
document.addEventListener('meloaded', () => { followingLoad()?.then(s => { FOLLOWING_SET = s; }); });

function followMiniHtml(username){
  if (!ME || !ME.account_id || !FOLLOWING_SET || !username) return '';
  if (username.toLowerCase() === (ME.username || '').toLowerCase()) return '';
  if (FOLLOWING_SET.has(username.toLowerCase())) return '';
  return `<button class="follow-mini" type="button" title="Follow ${esc(username)}"
    onclick="followMini(event, this, ${esc(JSON.stringify(username))})">+ Follow</button>`;
}

async function followMini(e, btn, username){
  e.preventDefault(); e.stopPropagation();
  btn.disabled = true;
  try {
    await api(`/api/players/${encodeURIComponent(username)}/follow`, {method: 'POST'});
    if (FOLLOWING_SET) FOLLOWING_SET.add(username.toLowerCase());
    document.querySelectorAll('.follow-mini').forEach(b => {
      if (b.getAttribute('onclick').includes(JSON.stringify(username))) b.replaceWith(
        Object.assign(document.createElement('span'), {className: 'follow-mini on', textContent: 'Following'}));
    });
  } catch(err){ btn.disabled = false; if (typeof slip === 'function') slip(err.message); }
}
