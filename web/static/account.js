// [A343] The page an emailed link opens: /verify confirms an email, /reset sets a new
// password. The secret rides in the address's #fragment, which a browser never sends to any
// server (not ours in a log line, not a third party in a Referer), and it is cleared from
// the address bar as soon as it has been read, so it cannot linger in history.

const JSON_HEADERS = {'Content-Type': 'application/json'};
const ACCT_MODE = location.pathname.replace(/\/+$/, '') === '/reset' ? 'reset' : 'verify';

function acctToken(){
  const m = location.hash.match(/(?:^#|&)t=([A-Za-z0-9_-]+)/);
  return m ? m[1] : '';
}

function acctSay(title, html){
  $('#acctTitle').textContent = title;
  $('#acctBody').innerHTML = html;
}

const ACCT_HOME = '<div class="actions" style="margin-top:18px"><a class="act lead" href="/">Go to Fine Leg XI</a></div>';

async function acctVerify(token){
  acctSay('Confirming your email…', '<p class="adm-empty">One moment.</p>');
  try {
    const me = await api('/api/auth/verify', {method: 'POST', headers: JSON_HEADERS,
                                               body: JSON.stringify({token})});
    loadMe().catch(() => {});
    acctSay('Email confirmed', `<p>You're signed in as <b>${esc(me.username)}</b>.</p>${ACCT_HOME}`);
  } catch(e){
    acctSay('That link did not work', `<p>${esc(e.message)}.</p>
      <p class="room-note">Sign in with your password and we'll send a fresh link.</p>
      <div class="actions" style="margin-top:18px"><button class="act lead" onclick="openAuthModal('login')">Sign in</button></div>`);
  }
}

function acctResetForm(token){
  acctSay('Choose a new password', `
    <label class="room-label" for="acctPw">New password</label>
    <input id="acctPw" type="password" class="room-input" placeholder="At least 8 characters" autocomplete="new-password">
    <label class="room-label" for="acctPw2" style="margin-top:14px">Type it again</label>
    <input id="acctPw2" type="password" class="room-input" autocomplete="new-password">
    <div class="actions" style="margin-top:18px"><button class="act lead" onclick="acctReset(this)">Set password</button></div>
    <div class="auth-error" id="acctError"></div>`);
  ACCT_TOKEN = token;
}

let ACCT_TOKEN = '';

async function acctReset(ctrl){
  const password = $('#acctPw').value, again = $('#acctPw2').value;
  if (password.length < 8){ $('#acctError').textContent = 'A password needs at least 8 characters.'; return; }
  if (password !== again){ $('#acctError').textContent = "The two passwords don't match."; return; }
  await busyClick(ctrl, 'Saving…', async () => {
    try {
      const me = await api('/api/auth/reset', {method: 'POST', headers: JSON_HEADERS,
                                               body: JSON.stringify({token: ACCT_TOKEN, password})});
      loadMe().catch(() => {});
      acctSay('Password changed', `<p>You're signed in as <b>${esc(me.username)}</b>. Any other device signed in to this account will be signed out.</p>${ACCT_HOME}`);
    } catch(e){ $('#acctError').textContent = e.message; }
  });
}

function boot(){
  loadMeta().then(renderDeckStats).catch(() => {});
  loadMe().catch(() => {});
  const token = acctToken();
  if (token) history.replaceState(null, '', location.pathname);   // forget the secret
  if (!token){
    acctSay(ACCT_MODE === 'reset' ? 'Reset your password' : 'Confirm your email',
      `<p>This page opens from the link in our email. If you've lost it, sign in and we'll send another${ACCT_MODE === 'reset' ? ', or use “Forgot password?”' : ''}.</p>
      <div class="actions" style="margin-top:18px"><button class="act lead" onclick="openAuthModal('login')">Sign in</button></div>`);
    return;
  }
  if (ACCT_MODE === 'reset') acctResetForm(token); else acctVerify(token);
}

boot();
