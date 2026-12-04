// Chat inside a room [A360].
//
// A floating bubble that opens into a panel, on every room screen from the lobby through
// the matches. The room poll carries `chat_seq`, the newest message's id; this file fetches
// the chat only when that moves past what it already holds, so a quiet chat adds no
// requests at all. room.js calls chatOnRoom() with every room payload it receives.
//
// Nothing anybody types is ever drawn as markup: every name and message goes through
// esc(), and links are never made clickable -- in a public room the people talking may be
// strangers, and a clickable link is how a scam would travel.

const CHAT = {
  code: null,            // the room this chat belongs to
  seq: 0,                // the newest message id the server has told us about
  last: 0,               // the newest message id we hold
  msgs: new Map(),       // id -> message, oldest first by insertion
  state: null,           // the last ChatOut, for may_post / host controls
  open: false,
  unread: 0,
  loaded: false,         // the first fetch is history: it is not "unread"
  inflight: false,
  sending: false,
  hiddenNames: new Set(),
  peekTimer: null,
};
const CHAT_KEEP = 200;   // messages kept in the page; older ones scroll away for good
const CHAT_OPEN_KEY = 'iplegends_chat_open';
const CHAT_QUICK = ['🔨', '👏', '🔥', '😱', '🤝', '😂', '🏏', '🙏'];

function chatEl(id){ return document.getElementById(id); }

function chatBuild(){
  if (chatEl('chatDock')) return;
  const dock = document.createElement('div');
  dock.id = 'chatDock';
  dock.className = 'chat-dock hide';
  dock.innerHTML = `
    <div id="chatPeek" class="chat-peek" role="status" aria-live="polite"
         onclick="chatToggle(true)"></div>
    <section id="chatPanel" class="chat-panel" aria-label="Room chat" aria-hidden="true">
      <header class="chat-head">
        <div class="chat-title">
          <span class="chat-live" aria-hidden="true"></span>
          <div><b>Room chat</b><small id="chatSub">Trade talk and banter</small></div>
        </div>
        <div class="chat-head-acts">
          <button id="chatGear" class="chat-icon hide" title="Chat settings"
                  aria-label="Chat settings" onclick="chatToggleSettings()">${chatSvg('gear')}</button>
          <button class="chat-icon" title="Minimise" aria-label="Minimise chat"
                  onclick="chatToggle(false)">${chatSvg('down')}</button>
        </div>
      </header>
      <div id="chatSettings" class="chat-settings hide"></div>
      <div id="chatList" class="chat-list" tabindex="0"></div>
      <button id="chatJump" class="chat-jump hide" onclick="chatScrollEnd(true)">New messages ↓</button>
      <div class="chat-quick" id="chatQuick">
        ${CHAT_QUICK.map(e => `<button type="button" onclick="chatSend('${e}')" aria-label="Send ${e}">${e}</button>`).join('')}
      </div>
      <form class="chat-form" onsubmit="event.preventDefault(); chatSend();">
        <input id="chatInput" type="text" maxlength="280" autocomplete="off"
               placeholder="Say something…" aria-label="Message">
        <button id="chatSendBtn" class="chat-send" type="submit" aria-label="Send">${chatSvg('send')}</button>
      </form>
      <div id="chatNote" class="chat-note"></div>
    </section>
    <button id="chatFab" class="chat-fab" onclick="chatToggle()" aria-label="Open room chat"
            aria-expanded="false">
      ${chatSvg('bubble')}
      <span id="chatBadge" class="chat-badge hide">0</span>
    </button>`;
  document.body.appendChild(dock);
  const list = chatEl('chatList');
  list.addEventListener('scroll', () => {
    if (chatNearEnd()) chatEl('chatJump').classList.add('hide');
  });
  chatEl('chatInput').addEventListener('keydown', e => {
    if (e.key === 'Escape') chatToggle(false);
  });
}

function chatSvg(name){
  const p = {
    bubble: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.2 3.4a.5.5 0 0 1-.8-.4V16h0A2.5 2.5 0 0 1 4 13.5z"/><path d="M8 8.5h8M8 11.5h5" stroke-linecap="round"/>',
    send: '<path d="M4 12 20 4l-6 16-3-7z" stroke-linejoin="round"/>',
    down: '<path d="m6 9 6 6 6-6" stroke-linecap="round" stroke-linejoin="round"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1" stroke-linecap="round"/>',
  }[name];
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">${p}</svg>`;
}

function chatStoreKey(){ return 'iplegends_chat_hide_' + CHAT.code; }

function chatReset(code){
  CHAT.code = code; CHAT.seq = 0; CHAT.last = 0; CHAT.msgs = new Map(); CHAT.state = null;
  CHAT.unread = 0; CHAT.loaded = false; CHAT.inflight = false;
  try { CHAT.hiddenNames = new Set(JSON.parse(sessionStorage.getItem(chatStoreKey()) || '[]')); }
  catch(e){ CHAT.hiddenNames = new Set(); }
  const list = chatEl('chatList'); if (list) list.innerHTML = '';
  chatBadge();
}

// Called by room.js with every room payload, before its own staleness check: the chat's id
// only ever grows, so an older room payload can never move it backwards.
function chatOnRoom(room){
  if (!room || !ROOM_CODE || !MY_PID) return;
  chatBuild();
  if (CHAT.code !== room.code) chatReset(room.code);
  chatEl('chatDock').classList.remove('hide');
  document.body.classList.add('has-chat');
  // Reopened after a reload only on a wide screen: on a phone the open panel covers the
  // bid box, so it opens there only when tapped.
  if (!CHAT.loaded && !CHAT.inflight && window.matchMedia('(min-width:561px)').matches){
    let open = false;
    try { open = sessionStorage.getItem(CHAT_OPEN_KEY) === '1'; } catch(e){}
    if (open) chatToggle(true, true);
  }
  CHAT.seq = Math.max(CHAT.seq, room.chat_seq || 0);
  if (!CHAT.loaded || CHAT.seq > CHAT.last) chatFetch();
}

async function chatFetch(){
  if (CHAT.inflight || !CHAT.code) return;
  CHAT.inflight = true;
  const code = CHAT.code;
  try {
    const out = await api(`/api/rooms/${code}/chat?player_id=${encodeURIComponent(MY_PID)}`
                          + `&after=${CHAT.last}`, {retry: false, hedge: true, timeoutMs: 8000});
    if (code === CHAT.code) chatMerge(out);
  } catch(e){ /* the next poll that sees a newer id tries again */ }
  finally { CHAT.inflight = false; }
  // Something arrived while that request was in flight.
  if (code === CHAT.code && CHAT.seq > CHAT.last) chatFetch();
}

function chatMerge(out){
  const history = !CHAT.loaded;
  let fresh = 0, latestOther = null;
  for (const m of out.messages){
    const known = CHAT.msgs.has(m.id);
    CHAT.msgs.set(m.id, m);
    if (m.id > CHAT.last) CHAT.last = m.id;
    if (!known && !history && !m.mine && m.kind === 'text' && !m.hidden
        && !CHAT.hiddenNames.has(m.name)){
      fresh += 1; latestOther = m;
    }
  }
  while (CHAT.msgs.size > CHAT_KEEP) CHAT.msgs.delete(CHAT.msgs.keys().next().value);
  CHAT.seq = Math.max(CHAT.seq, out.seq || 0, CHAT.last);
  CHAT.state = out;
  CHAT.loaded = true;
  if (!CHAT.open && fresh){
    CHAT.unread += fresh;
    chatPeek(latestOther);
  }
  chatBadge();
  chatRender();
}

function chatBadge(){
  const b = chatEl('chatBadge'); if (!b) return;
  b.textContent = CHAT.unread > 99 ? '99+' : String(CHAT.unread);
  b.classList.toggle('hide', !CHAT.unread);
  chatEl('chatFab').classList.toggle('pulse', CHAT.unread > 0);
}

function chatPeek(m){
  const peek = chatEl('chatPeek');
  if (!peek || !m) return;
  peek.innerHTML = `${chatWho(m)}<span class="chat-peek-body">${esc(m.body)}</span>`;
  peek.classList.add('on');
  clearTimeout(CHAT.peekTimer);
  CHAT.peekTimer = setTimeout(() => peek.classList.remove('on'), 4500);
}

function chatToggle(force, quiet){
  const open = force === undefined ? !CHAT.open : !!force;
  CHAT.open = open;
  try { sessionStorage.setItem(CHAT_OPEN_KEY, open ? '1' : '0'); } catch(e){}
  const dock = chatEl('chatDock');
  dock.classList.toggle('open', open);
  chatEl('chatPanel').setAttribute('aria-hidden', open ? 'false' : 'true');
  chatEl('chatFab').setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open){
    CHAT.unread = 0; chatBadge();
    chatEl('chatPeek').classList.remove('on');
    chatRender();
    chatScrollEnd(true);
    // A phone's keyboard covers half the screen: focus only where there is a real keyboard.
    if (!quiet && window.matchMedia('(pointer:fine)').matches) chatEl('chatInput').focus();
  }
}

function chatToggleSettings(){
  chatEl('chatSettings').classList.toggle('hide');
  chatRenderSettings();
}

// The team colours a name is drawn in: an auction seat's franchise, a draft seat's kit.
function chatTeam(m){
  if (m.team) return {cls: 'crest-' + esc(m.team), style: ''};
  if (m.kit_colour) return {cls: '', style: kitStyle({colour: m.kit_colour})};
  return {cls: 'none', style: ''};
}
function chatTeamAttrs(m){
  const t = chatTeam(m);
  return `class="chat-swatch ${t.cls}" style="${t.style}"`;
}

function chatCrest(team){
  if (!team || !ROOM) return '';
  const seat = ROOM.players.find(p => p.franchise === team && p.crest);
  return seat ? `<img src="${esc(seat.crest)}" alt="" loading="lazy">` : esc(team);
}

function chatWho(m){
  const tag = m.host ? '<span class="chat-tag host">Host</span>'
    : m.watcher ? '<span class="chat-tag">Watching</span>' : '';
  const mark = m.team ? chatCrest(m.team) : esc((m.name || '?').trim().charAt(0).toUpperCase());
  return `<span class="chat-who"><span ${chatTeamAttrs(m)}>${mark}</span>`
       + `<b>${esc(m.name)}</b>${tag}</span>`;
}

// A message that is only a few emoji is drawn big, like a reaction.
const CHAT_EMOJI_ONLY = /^(?:\p{Extended_Pictographic}|\p{Emoji_Modifier}|‍|️|\s){1,12}$/u;

function chatTime(at){
  try { return new Date(at * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}); }
  catch(e){ return ''; }
}

function chatRender(){
  const list = chatEl('chatList'); if (!list) return;
  const stick = chatNearEnd();
  const rows = [];
  let prev = null;
  for (const m of CHAT.msgs.values()){
    if (m.kind === 'system'){
      rows.push(`<div class="chat-sys">${esc(m.body)}</div>`); prev = null; continue;
    }
    if (CHAT.hiddenNames.has(m.name) && !m.mine) continue;
    const run = prev && prev.name === m.name && prev.team === m.team && m.at - prev.at < 120;
    const big = !m.hidden && CHAT_EMOJI_ONLY.test(m.body || '');
    const body = m.hidden ? '<i>Message removed by the host</i>' : esc(m.body);
    const acts = m.mine ? '' : `<div class="chat-acts">${
      m.can_mute && !m.hidden ? `<button onclick="chatMod('remove', ${m.id})">Remove</button>
        <button onclick="chatMod('mute', ${m.id})">Mute</button>`
      : !m.can_mute ? `<button onclick="chatHideName(${m.id})">Hide</button>` : ''}</div>`;
    const t = chatTeam(m);
    rows.push(`<div class="chat-msg${m.mine ? ' mine' : ''}${run ? ' run' : ''}${m.hidden ? ' gone' : ''} ${t.cls}"
        style="${t.style}" title="${esc(chatTime(m.at))}"${m.mine ? '' : ' onclick="chatShowActs(this, event)"'}>
      ${run || m.mine ? '' : chatWho(m)}
      <div class="chat-bubble${big ? ' big' : ''}">${body}</div>
      ${acts}
    </div>`);
    prev = m;
  }
  if (!rows.length) rows.push(`<div class="chat-empty">No messages yet.<br>Talk trades, call your shots, or just say hello.</div>`);
  list.innerHTML = rows.join('');
  if (stick) chatScrollEnd(true);
  else if (CHAT.open) chatEl('chatJump').classList.remove('hide');
  chatRenderForm();
  chatRenderSettings();
}

function chatRenderForm(){
  const s = CHAT.state; if (!s) return;
  const input = chatEl('chatInput'), btn = chatEl('chatSendBtn');
  input.disabled = btn.disabled = !s.may_post || CHAT.sending;
  chatEl('chatQuick').classList.toggle('hide', !s.may_post);
  input.placeholder = s.may_post ? 'Say something…' : (s.why_not || 'You cannot post here');
  chatEl('chatGear').classList.toggle('hide', !s.is_host);
  const watching = (ROOM && ROOM.watchers || []).length;
  const seats = ROOM ? ROOM.players.filter(p => !p.is_cpu).length : 0;
  chatEl('chatSub').textContent = `${seats} in the room` + (watching ? ` · ${watching} watching` : '');
}

function chatRenderSettings(){
  const box = chatEl('chatSettings'), s = CHAT.state;
  if (!box || !s || box.classList.contains('hide')) return;
  if (!s.is_host){ box.classList.add('hide'); return; }
  const muted = s.muted.length
    ? s.muted.map(u => `<li>${esc(u.name)} <button onclick="chatUnmute(${u.id})">Unmute</button></li>`).join('')
    : '<li class="dim">Nobody is muted.</li>';
  box.innerHTML = `
    <label class="chat-switch"><input type="checkbox" ${s.watchers_can_post ? 'checked' : ''}
      onchange="chatWatchers(this.checked)"> People watching can chat</label>
    <div class="chat-muted"><b>Muted</b><ul>${muted}</ul></div>`;
}

function chatNearEnd(){
  const l = chatEl('chatList');
  return !l || l.scrollHeight - l.scrollTop - l.clientHeight < 60;
}
function chatScrollEnd(hideJump){
  const l = chatEl('chatList'); if (!l) return;
  l.scrollTop = l.scrollHeight;
  if (hideJump) chatEl('chatJump').classList.add('hide');
}

function chatNote(text){
  const n = chatEl('chatNote'); if (!n) return;
  n.textContent = text || '';
  n.classList.toggle('on', !!text);
}

function chatPayload(extra){
  return {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({player_id: MY_PID, ...extra}), retry: false, timeoutMs: 8000};
}

async function chatSend(quick){
  if (CHAT.sending || !CHAT.code) return;
  const input = chatEl('chatInput');
  const body = (quick || input.value).trim();
  if (!body) return;
  CHAT.sending = true; chatRenderForm(); chatNote('');
  try {
    // A post is never sent twice by itself: a repeat would say it twice. If it fails, the
    // text stays in the box to send again.
    const out = await api(`/api/rooms/${CHAT.code}/chat`, chatPayload({body, after: CHAT.last}));
    if (!quick) input.value = '';
    chatMerge(out);
    chatScrollEnd(true);
  } catch(e){
    chatNote(e.network || e.timeout ? 'Not sent: couldn\'t reach the server. Try again.' : (e.message || 'Not sent.'));
  } finally {
    CHAT.sending = false; chatRenderForm();
    if (!quick && window.matchMedia('(pointer:fine)').matches) input.focus();
  }
}

async function chatMod(action, id){
  if (action === 'mute' && !confirm('Mute this person in the chat? You can unmute them in the chat settings.')) return;
  try { chatMerge(await api(`/api/rooms/${CHAT.code}/chat/${action}`, chatPayload({message: id}))); }
  catch(e){ chatNote(e.message || 'That did not work.'); }
}
async function chatUnmute(id){
  try { chatMerge(await api(`/api/rooms/${CHAT.code}/chat/unmute`, chatPayload({mute: id}))); }
  catch(e){ chatNote(e.message || 'That did not work.'); }
}
async function chatWatchers(on){
  try { chatMerge(await api(`/api/rooms/${CHAT.code}/chat/watchers`, chatPayload({on}))); }
  catch(e){ chatNote(e.message || 'That did not work.'); }
}

// Hide one person's messages on this screen only. By name: a page never holds anybody's id.
function chatHideName(id){
  const m = CHAT.msgs.get(id); if (!m) return;
  if (!confirm(`Hide messages from ${m.name} on this screen?`)) return;
  CHAT.hiddenNames.add(m.name);
  try { sessionStorage.setItem(chatStoreKey(), JSON.stringify([...CHAT.hiddenNames])); } catch(e){}
  chatRender();
}

// A phone has no hover: tapping a message shows what can be done with it.
function chatShowActs(el, e){
  if (e.target.closest('button')) return;
  const on = !el.classList.contains('show-acts');
  document.querySelectorAll('.chat-msg.show-acts').forEach(x => x.classList.remove('show-acts'));
  el.classList.toggle('show-acts', on);
}
