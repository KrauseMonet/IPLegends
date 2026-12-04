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
//
// [A365] Reactions, @mentions and the auction's event lines (sales, trades, the bidding
// starting), which the server writes as lines named EVENT and a page may hide.
// [A366] Private messages between the people playing (only the two of them ever receive
// one), and trade offers posted into the chat as cards.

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
  reactions: new Map(),  // [A365] message id -> Map(emoji -> {n, mine})
  mentioned: false,      // [A365] an unread message names you, or is private to you
  to: '',                // [A366] a handle to send privately to, or '' for everyone
  showEvents: true,      // [A365] the auction's event lines; a per-device choice
};
const CHAT_KEEP = 200;   // messages kept in the page; older ones scroll away for good
const CHAT_OPEN_KEY = 'iplegends_chat_open';
const CHAT_QUICK = ['🔨', '👏', '🔥', '😱', '🤝', '😂', '🏏', '🙏'];
const CHAT_REACTIONS = ['🔥', '😂', '👏', '😮', '🏏'];   // [A365] as migration 071 allows
const CHAT_EVENTS_KEY = 'iplegends_chat_events';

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
      <div id="chatMentions" class="chat-mentions hide" role="listbox"></div>
      <div class="chat-quick" id="chatQuick">
        ${CHAT_QUICK.map(e => `<button type="button" onclick="chatSend('${e}')" aria-label="Send ${e}">${e}</button>`).join('')}
      </div>
      <form class="chat-form" onsubmit="event.preventDefault(); chatSend();">
        <select id="chatTo" class="chat-to hide" aria-label="Send to" onchange="chatPickTo(this.value)"></select>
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
    if ((e.key === 'Tab' || e.key === 'Enter') && chatMentionPick()) e.preventDefault();
  });
  chatEl('chatInput').addEventListener('input', chatMentionSuggest);
  try { CHAT.showEvents = localStorage.getItem(CHAT_EVENTS_KEY) !== '0'; } catch(e){}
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
  CHAT.reactions = new Map(); CHAT.mentioned = false; CHAT.to = '';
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
      if (m.private || chatNamesMe(m.body)) CHAT.mentioned = true;      // [A365]
    }
  }
  // [A365] A message's reactions arrive whole: replace what the page held for it.
  const byMsg = new Map();
  for (const r of out.reactions || []){
    if (!byMsg.has(r.message)) byMsg.set(r.message, new Map());
    byMsg.get(r.message).set(r.emoji, {n: r.n, mine: r.mine});
  }
  byMsg.forEach((v, k) => CHAT.reactions.set(k, v));
  // Reactions arrive under a newer id than any message: count them as held.
  CHAT.last = Math.max(CHAT.last, out.seq || 0);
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
  b.classList.toggle('mention', CHAT.mentioned && CHAT.unread > 0);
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
    CHAT.unread = 0; CHAT.mentioned = false; chatBadge();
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

// [A365] Your own name, and everybody's names that an @ may complete to.
function chatMyName(){
  const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
  return me ? me.name : null;
}
function chatNames(){
  if (!ROOM) return [];
  const names = ROOM.players.filter(p => !p.is_cpu).map(p => p.name).concat(ROOM.watchers || []);
  return [...new Set(names)].sort((a, b) => b.length - a.length);
}
function chatNamesMe(body){
  const me = chatMyName();
  return !!(me && body && body.toLowerCase().includes('@' + me.toLowerCase()));
}
// Draws @Name for anybody in the room, yours brightest. `html` is already escaped.
function chatMentionsHtml(html){
  const me = (chatMyName() || '').toLowerCase();
  for (const n of chatNames()){
    const en = esc(n);
    const re = new RegExp('@' + en.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w])', 'gi');
    html = html.replace(re, m => `<b class="chat-at${n.toLowerCase() === me ? ' me' : ''}">${m}</b>`);
  }
  return html;
}
function chatMentionSuggest(){
  const box = chatEl('chatMentions'), input = chatEl('chatInput');
  const upto = input.value.slice(0, input.selectionStart ?? input.value.length);
  const m = upto.match(/@([^@]{0,40})$/);
  const me = (chatMyName() || '').toLowerCase();
  const hits = m ? chatNames().filter(n => n.toLowerCase() !== me
                     && n.toLowerCase().startsWith(m[1].toLowerCase())).slice(0, 5) : [];
  box.classList.toggle('hide', !hits.length);
  box.innerHTML = hits.map((n, i) => `<button type="button" class="${i ? '' : 'on'}"
      onmousedown="event.preventDefault(); chatMentionPick(${JSON.stringify(n).replace(/"/g, '&quot;')})">@${esc(n)}</button>`).join('');
}
function chatMentionPick(name){
  const box = chatEl('chatMentions'), input = chatEl('chatInput');
  if (name === undefined){
    if (box.classList.contains('hide')) return false;
    const first = box.querySelector('button');
    if (!first) return false;
    name = first.textContent.slice(1);
  }
  const at = input.selectionStart ?? input.value.length;
  const before = input.value.slice(0, at).replace(/@([^@]{0,40})$/, '@' + name + ' ');
  input.value = before + input.value.slice(at);
  input.setSelectionRange(before.length, before.length);
  box.classList.add('hide');
  input.focus();
  return true;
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
      if (m.event && !CHAT.showEvents) continue;
      rows.push(`<div class="chat-sys${m.event ? ' event' : ''}">${esc(m.body)}</div>`);
      prev = null; continue;
    }
    if (CHAT.hiddenNames.has(m.name) && !m.mine) continue;
    const run = !m.private && prev && !prev.private && prev.name === m.name
      && prev.team === m.team && m.at - prev.at < 120;
    const big = !m.hidden && !m.card && CHAT_EMOJI_ONLY.test(m.body || '');
    const body = m.hidden ? '<i>Message removed by the host</i>'
      : m.card ? chatCardHtml(m.card, m.body) : chatMentionsHtml(esc(m.body));
    const reactable = !m.hidden && !m.private && CHAT.state && CHAT.state.may_post;
    const acts = `<div class="chat-acts">${
      reactable ? `<button onclick="chatPickReaction(${m.id}, this)" aria-label="React">☺+</button>` : ''}${
      m.mine ? '' : m.can_mute && !m.hidden ? `<button onclick="chatMod('remove', ${m.id})">Remove</button>
        <button onclick="chatMod('mute', ${m.id})">Mute</button>`
      : !m.can_mute ? `<button onclick="chatHideName(${m.id})">Hide</button>` : ''}</div>`;
    const t = chatTeam(m);
    const priv = m.private ? `<div class="chat-private">🔒 ${m.mine ? 'Private to' : 'Private from'} ${esc(m.with_name || '')}</div>` : '';
    rows.push(`<div class="chat-msg${m.mine ? ' mine' : ''}${run ? ' run' : ''}${m.hidden ? ' gone' : ''}${m.private ? ' private' : ''}${!m.mine && chatNamesMe(m.body) ? ' named' : ''} ${t.cls}"
        style="${t.style}" title="${esc(chatTime(m.at))}" onclick="chatShowActs(this, event)">
      ${run || m.mine ? '' : chatWho(m)}
      ${priv}
      <div class="chat-bubble${big ? ' big' : ''}${m.card ? ' card' : ''}">${body}</div>
      ${chatReactionsHtml(m)}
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

// [A365] A message's reactions, each a button that adds yours or takes it back.
function chatReactionsHtml(m){
  const r = CHAT.reactions.get(m.id);
  if (!r) return '';
  const chips = [...r.entries()].filter(([, v]) => v.n > 0).map(([e, v]) =>
    `<button class="chat-react${v.mine ? ' mine' : ''}" onclick="chatReact(${m.id}, '${e}')"
       aria-label="${e} ${v.n}">${e}<span>${v.n}</span></button>`).join('');
  return chips ? `<div class="chat-reacts">${chips}</div>` : '';
}
function chatPickReaction(id, btn){
  document.querySelectorAll('.chat-react-pick').forEach(x => x.remove());
  const pick = document.createElement('div');
  pick.className = 'chat-react-pick';
  pick.innerHTML = CHAT_REACTIONS.map(e => `<button onclick="chatReact(${id}, '${e}')">${e}</button>`).join('');
  btn.closest('.chat-msg').appendChild(pick);
}
async function chatReact(id, emoji){
  document.querySelectorAll('.chat-react-pick').forEach(x => x.remove());
  try { chatMerge(await api(`/api/rooms/${CHAT.code}/chat/react`,
                            chatPayload({message: id, emoji, after: CHAT.last}))); }
  catch(e){ chatNote(e.message || 'That did not work.'); }
}

// [A366] A trade offer posted into the chat. `words` is the same offer as text.
function chatCardHtml(c, words){
  if (!c || c.type !== 'trade') return esc(words);
  const side = (team, who) => `<div class="chat-card-side"><span class="chat-swatch crest-${esc(team)}">${chatCrest(team)}</span>
      <b>${esc(team)}</b><em>${who}</em></div>`;
  const get = c.get ? `${esc(c.get.name)} <small>${esc(String(c.get.season || ''))}</small>`
    : `${esc(c.cash != null ? (c.cash >= 100 ? '₹' + (c.cash / 100) + ' cr' : '₹' + c.cash + ' lakh') : 'cash')}`;
  return `<div class="chat-card-k">Trade offer</div>
    <div class="chat-card-row">${side(c.a, 'gives')}<div class="chat-card-p">${esc(c.give.name)} <small>${esc(String(c.give.season || ''))}</small></div></div>
    <div class="chat-card-row">${side(c.b, c.get ? 'gives' : 'pays')}<div class="chat-card-p">${get}</div></div>`;
}

// [A366] Post one of your open trade offers into the chat (called from the trade desk).
window.chatPostOffer = async n => {
  try {
    chatMerge(await api(`/api/rooms/${CHAT.code}/chat/card`, chatPayload({offer: n, after: CHAT.last})));
    chatToggle(true);
  } catch(e){ slip(e.message || 'That did not work.'); }
};

function chatPickTo(v){
  CHAT.to = v || '';
  chatRenderForm();
}

function chatRenderForm(){
  const s = CHAT.state; if (!s) return;
  const input = chatEl('chatInput'), btn = chatEl('chatSendBtn');
  input.disabled = btn.disabled = !s.may_post || CHAT.sending;
  chatEl('chatQuick').classList.toggle('hide', !s.may_post);
  // [A366] whom to send to: everyone, or one person privately
  const sel = chatEl('chatTo');
  const targets = s.dm_off ? [] : (s.dm_to || []);
  if (CHAT.to && !targets.some(t => t.to === CHAT.to)) CHAT.to = '';
  sel.classList.toggle('hide', !targets.length || !s.may_post);
  const opts = `<option value="">Everyone</option>` + targets.map(t =>
    `<option value="${esc(t.to)}">🔒 ${esc(t.name)}</option>`).join('');
  if (sel.dataset.opts !== opts){ sel.innerHTML = opts; sel.dataset.opts = opts; }
  sel.value = CHAT.to;
  const toName = CHAT.to && (targets.find(t => t.to === CHAT.to) || {}).name;
  input.placeholder = !s.may_post ? (s.why_not || 'You cannot post here')
    : toName ? `Privately to ${toName}…` : 'Say something… (@ to mention)';
  input.closest('form').classList.toggle('private', !!toName);
  chatEl('chatGear').classList.remove('hide');
  const watching = (ROOM && ROOM.watchers || []).length;
  const seats = ROOM ? ROOM.players.filter(p => !p.is_cpu).length : 0;
  chatEl('chatSub').textContent = `${seats} in the room` + (watching ? ` · ${watching} watching` : '');
}

function chatRenderSettings(){
  const box = chatEl('chatSettings'), s = CHAT.state;
  if (!box || !s || box.classList.contains('hide')) return;
  const seated = !!(ROOM && ROOM.players.some(p => p.player_id === MY_PID));
  const mine = `
    <label class="chat-switch"><input type="checkbox" ${CHAT.showEvents ? 'checked' : ''}
      onchange="chatShowEvents(this.checked)"> Show auction updates</label>
    ${seated ? `<label class="chat-switch"><input type="checkbox" ${s.dm_off ? '' : 'checked'}
      onchange="chatDm(this.checked)"> Private messages to me</label>` : ''}`;
  if (!s.is_host){ box.innerHTML = mine; return; }
  const muted = s.muted.length
    ? s.muted.map(u => `<li>${esc(u.name)} <button onclick="chatUnmute(${u.id})">Unmute</button></li>`).join('')
    : '<li class="dim">Nobody is muted.</li>';
  box.innerHTML = mine + `
    <label class="chat-switch"><input type="checkbox" ${s.watchers_can_post ? 'checked' : ''}
      onchange="chatWatchers(this.checked)"> People watching can chat</label>
    <div class="chat-muted"><b>Muted</b><ul>${muted}</ul></div>`;
}
function chatShowEvents(on){
  CHAT.showEvents = !!on;
  try { localStorage.setItem(CHAT_EVENTS_KEY, on ? '1' : '0'); } catch(e){}
  chatRender();
}
async function chatDm(on){
  try { chatMerge(await api(`/api/rooms/${CHAT.code}/chat/dm`, chatPayload({on}))); }
  catch(e){ chatNote(e.message || 'That did not work.'); }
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
    const out = await api(`/api/rooms/${CHAT.code}/chat`,
                          chatPayload({body, after: CHAT.last, to: CHAT.to || null}));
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
  if (e.target.closest('button') || e.target.closest('.chat-react-pick')) return;
  const on = !el.classList.contains('show-acts');
  document.querySelectorAll('.chat-msg.show-acts').forEach(x => x.classList.remove('show-acts'));
  el.classList.toggle('show-acts', on);
}
