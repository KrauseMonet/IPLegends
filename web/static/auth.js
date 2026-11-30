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
    el.innerHTML = `${adminLink}${passLink}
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
