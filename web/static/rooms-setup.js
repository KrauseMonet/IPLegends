// The room create/join screen. A successful create or join saves {code, playerId} to
// localStorage and navigates to /rooms/{code}, which does the actual live session --
// this page never shows a lobby or a draft itself.

// Null until the visitor picks one -- the format gates everything after it, so there is
// no defensible default: a pre-selected "Final" would silently decide the shape of the
// game for anyone who skimmed past the list.
let CHOSEN_FORMAT = null, CHOSEN_TIMER = 30, CHOSEN_ROOM_DRAFT_MODE = 'stat';
let CHOSEN_VISIBILITY = false;   // is_open -- closed (false) is the default, A95
// Auction rooms: 'mini' (the 2027 mini auction, A301), 'mega' (retentions and Right to
// Match, A140) or 'auction' (everyone from nothing). The mini auction is the default.
let CHOSEN_AUCTION = 'mini';
let CHOSEN_TRADES = false;       // auction rooms: a trade window after the fill round [A174]
function pickTrades(on){
  CHOSEN_TRADES = on;
  document.querySelectorAll('#tradesChoices .room-choice')
    .forEach(b => b.classList.toggle('sel', (b.dataset.trades === 'on') === on));
}

function pickAuctionGame(game){
  CHOSEN_AUCTION = game;
  document.querySelectorAll('#megaChoices .room-choice')
    .forEach(b => b.classList.toggle('sel', b.dataset.game === game));
  // a mini auction's squads are the real retained ones: no trade window [A301]
  document.querySelectorAll('#roomConfig .trades-only')
    .forEach(el => el.classList.toggle('hide', CHOSEN_FORMAT !== 'auction' || game === 'mini'));
}
let ROOM_OPEN_POLL = null;       // polls GET /api/rooms/open while the join tab is showing

// The format list is `.pick` rows now, not `.room-choice` buttons -- it is the screen's
// one real decision, so it gets the numerals and descriptions while the preference
// toggles below stay small.
function pickFormat(f){
  // Clicking the open row again shuts it -- the choice is a toggle, so a visitor can back
  // out of the whole configuration step without having to pick something else instead.
  if (CHOSEN_FORMAT === f){ closeRoomConfig(); return; }

  const panel = $('#roomConfig');
  const wasOpen = CHOSEN_FORMAT !== null;
  const first = !wasOpen;
  CHOSEN_FORMAT = f;
  // An auction room has a fixed lot clock and always shows ratings, so the draft's timer
  // and draft-mode settings do not apply to it [A139].
  document.querySelectorAll('#roomConfig .draft-only')
    .forEach(el => el.classList.toggle('hide', f === 'auction'));
  document.querySelectorAll('#roomConfig .auction-only')
    .forEach(el => el.classList.toggle('hide', f !== 'auction'));
  pickAuctionGame(CHOSEN_AUCTION);
  document.querySelectorAll('#formatChoices .pick')
    .forEach(b => b.classList.toggle('sel', b.dataset.format === f));
  $('#formatChoices').classList.add('picked');   // retires the "choose one" prompt

  const openUnderChoice = () => {
    // The panel is authored once and MOVED, so there is exactly one name field, one set
    // of settings and one create button however many times the format changes.
    const row = document.querySelector(`#formatChoices .pick[data-format="${f}"]`);
    row.insertAdjacentElement('afterend', panel);
    drawFormatWheel();
    // Two frames: one for the browser to register the node at its new position with
    // grid-template-rows still 0fr, the next to flip it -- set in the same frame as the
    // move, the transition has no start value to run from and the panel simply appears.
    requestAnimationFrame(() => requestAnimationFrame(() => panel.classList.add('open')));
  };

  if (wasOpen){
    // Collapse under the old row before re-opening under the new one; moving a full-height
    // panel between rows without closing it teleports a 400px block up or down the page.
    panel.classList.remove('open');
    setTimeout(openUnderChoice, 300);
  } else {
    openUnderChoice();
  }
  if (first) revealIntoView();
}

function closeRoomConfig(){
  CHOSEN_FORMAT = null;
  document.querySelectorAll('#formatChoices .pick').forEach(b => b.classList.remove('sel'));
  $('#formatChoices').classList.remove('picked');   // the prompt comes back
  $('#roomConfig').classList.remove('open');
}

function revealIntoView(){
  const panel = $('#roomConfig');
  // After the transition, so the measurement is of the opened height rather than zero.
  setTimeout(() => {
    const bottom = panel.getBoundingClientRect().bottom;
    if (bottom > window.innerHeight){
      panel.scrollIntoView({behavior: 'smooth', block: 'end'});
    }
  }, 460);
}

// One filled marker -- the host is the first fielder set. The rest of the ring is what
// they still have to fill, which is the actual question this screen answers.
const WHEEL_NOTE = {
  final: 'seats · you and one more',
  cup: 'seats · you and three more',
  league: 'seats · a full field, you and nine',
  auction: 'franchises · empty ones bid as computer teams',
};

function drawFormatWheel(){
  const wrap = $('#formatWheel');
  if (!wrap) return;
  // No format yet: an empty ground, no markers, no figure -- there is no room to count
  // the seats of. `fieldWheel(0, 0)` draws the rope, circle and pitch and nothing else.
  // The wheel lives inside the reveal now, so it is only ever drawn for a chosen format --
  // there is no empty-ground state left to render.
  if (!CHOSEN_FORMAT) return;
  const seats = FORMAT_SEATS[CHOSEN_FORMAT];
  wrap.innerHTML = fieldWheel(seats, 1);
  $('#wheelSeats').textContent = seats;
  $('#wheelNote').textContent = WHEEL_NOTE[CHOSEN_FORMAT];
}

/* --- name [A375] ---------------------------------------------------------------- */
// Create and join each have their own name field (they are separate panels), so every
// caller reads whichever one belongs to the visible panel rather than a single shared id.
// [A375] Empty is empty: it used to become "Player" without a word, which is how people
// arriving from a link ended up in rooms nameless -- the field sat below the open-rooms
// list, and those rooms' own Join buttons never looked at it at all.
function currentName(){
  const joining = !$('#roomJoinPanel').classList.contains('hide');
  const el = joining ? $('#roomNameJoin') : $('#roomName');
  return (el && el.value.trim()) || '';
}

// [A375] The last name used on this device, so the pop-up starts filled. A convenience
// only: nothing here is a credential.
const ROOM_NAME_KEY = 'iplegends_room_name';
function savedName(){
  try { return (localStorage.getItem(ROOM_NAME_KEY) || '').trim(); } catch(e){ return ''; }
}
function rememberName(name){
  try { localStorage.setItem(ROOM_NAME_KEY, name); } catch(e){}
}

// [A375] Run `act(name, ctrl)` with a name: the visible panel's if one is typed, else ask
// for it in the pop-up. `opts.watch` adds "Watch instead" (a Pro auction room).
let NAME_ASK = null;
function withName(act, opts = {}){
  const name = currentName();
  if (name && !opts.ask){ rememberName(name); return act(name, null); }
  openNameAsk(act, opts);
}

function openNameAsk(act, opts = {}){
  NAME_ASK = {act, watch: opts.watch || null};
  const code = opts.code ? esc(opts.code) : '';
  $('#nameAskKicker').innerHTML = opts.creating ? 'Creating a room'
    : opts.watching ? `Watching room <b>${code}</b>` : code ? `Joining room <b>${code}</b>` : 'Joining a room';
  $('#nameAskTitle').textContent = 'What should the room call you?';
  $('#nameAskGo').textContent = opts.creating ? 'Create the room →'
    : opts.watching ? 'Watch the room →' : 'Join the room →';
  $('#nameAskWatch').classList.toggle('hide', !opts.watch);
  const el = $('#nameAsk');
  el.classList.remove('need');
  el.value = currentName() || savedName() || (typeof ME !== 'undefined' && ME && ME.username) || '';
  $('#nameOverlay').classList.remove('hide');
  setTimeout(() => { el.focus(); el.select(); }, 30);
}

function closeNameAsk(e){
  if (e && e.target !== e.currentTarget) return;     // a click inside the frame stays open
  $('#nameOverlay').classList.add('hide');
}

async function nameAskSubmit(ctrl, which){
  const el = $('#nameAsk');
  const name = el.value.trim();
  if (!name){
    el.classList.add('need');
    el.focus();
    slip('Enter your name first.');
    return;
  }
  for (const id of ['#roomName', '#roomNameJoin']){ const f = $(id); if (f) f.value = name; }
  rememberName(name);
  const fn = which === 'watch' ? NAME_ASK && NAME_ASK.watch : NAME_ASK && NAME_ASK.act;
  if (fn) await fn(name, ctrl);    // stays open on a refusal, so it can be tried again
}

document.addEventListener('keydown', e => {
  const ov = document.getElementById('nameOverlay');
  if (!ov || ov.classList.contains('hide')) return;
  if (e.key === 'Escape') closeNameAsk();
  else if (e.key === 'Enter' && e.target && e.target.id === 'nameAsk')
    nameAskSubmit(document.getElementById('nameAskGo'));
});
/* --- end name ------------------------------------------------------------------- */
function pickTimer(t){
  CHOSEN_TIMER = t;
  document.querySelectorAll('#timerChoices .room-choice')
    .forEach(b => b.classList.toggle('sel', +b.dataset.timer === t));
}
function pickRoomDraftMode(mode){
  CHOSEN_ROOM_DRAFT_MODE = mode;
  document.querySelectorAll('#roomModeChoices .room-choice')
    .forEach(b => b.classList.toggle('sel', b.dataset.mode === mode));
}
function pickVisibility(open){
  CHOSEN_VISIBILITY = open;
  document.querySelectorAll('#visibilityChoices .room-choice')
    .forEach(b => b.classList.toggle('sel', (b.dataset.visibility === 'open') === open));
}

// Two explicit tabs on the same screen rather than one long page -- the join tab needs
// room to show a live, polled list of open rooms, which a single combined form had no
// good place for.
function pickSetupTab(tab){
  document.querySelectorAll('#setupTabs .room-choice')
    .forEach(b => b.classList.toggle('sel', b.dataset.tab === tab));
  $('#roomCreatePanel').classList.toggle('hide', tab !== 'create');
  $('#roomJoinPanel').classList.toggle('hide', tab !== 'join');
  // The strip under the title says what THIS tab is for -- it read "pick your format"
  // on the join tab, where there is no format to pick.
  $('#setupStripLeft').textContent = tab === 'join' ? 'Join a game' : 'Pick your format';
  if (tab === 'join'){
    roomListOpenRooms();
    if (ROOM_OPEN_POLL) clearInterval(ROOM_OPEN_POLL);
    ROOM_OPEN_POLL = setInterval(roomListOpenRooms, 4000);
  } else {
    stopRoomOpenPoll();
  }
}
function stopRoomOpenPoll(){
  if (ROOM_OPEN_POLL){ clearInterval(ROOM_OPEN_POLL); ROOM_OPEN_POLL = null; }
}

const ROOM_FORMAT_LABEL = {final: 'Final · 2', cup: 'Cup · 4', league: 'League · 10'};

// A public, anonymous browse list (A62 -- no accounts) -- fetched fresh each poll rather
// than reusing a room's own polling machinery, since there is no room yet to poll.
async function roomListOpenRooms(){
  const list = $('#openRoomsList');
  if (!list) return;
  try {
    const rows = await api('/api/rooms/open', {retry: false});   // re-polled every few seconds
    const count = $('#openRoomsCount');
    // A live count with a pulsing dot, the same signal a lobby anywhere else gives -- it
    // is the one genuinely changing number on this screen, so it earns the accent.
    if (count) count.innerHTML = rows.length
      ? `<span class="live">${rows.length} live</span>` : 'None right now';
    if (!rows.length){
      list.innerHTML = '<p class="room-note">No open rooms right now — ask your host for a code.</p>';
      return;
    }
    // The mini wheel IS the seat count -- how full a room is reads faster as a part-set
    // field than as "3 of 4", and it ties the list to the picker above it.
    // [A361] Scheduled rooms first, soonest first, each with its start time; then the rest.
    const now = Date.now() / 1000;
    rows.sort((a, b) => (a.scheduled_at ? 0 : 1) - (b.scheduled_at ? 0 : 1)
      || (a.scheduled_at || 0) - (b.scheduled_at || 0));
    const when = at => {
      const t = new Date(at * 1000).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short',
        hour: 'numeric', minute: '2-digit'});
      return at > now ? `Starts ${t}` : `Was due ${t}`;
    };
    list.innerHTML = rows.map(r => `
      <div class="room-row${r.scheduled_at ? ' scheduled' : ''}">
        <span style="display:flex;align-items:center;gap:14px">
          ${fieldWheel(r.seats_total, r.seats_filled, {mini: true})}
          <span>
            <span class="rr-name">${r.game === 'mega' ? 'Mega auction' : r.game === 'mini' ? 'IPL 2027 mini auction'
              : r.game === 'auction' ? 'Auction' : (ROOM_FORMAT_LABEL[r.format] || r.format)}</span>
            ${r.scheduled_at ? `<span class="rr-when">🗓 ${esc(when(r.scheduled_at))}</span>` : ''}
            <span class="rr-meta">${r.seats_filled} of ${r.seats_total} seats${r.game && r.game !== 'draft'
              ? (r.trades ? ' · trades on' : ' · trades off') : ` · ${r.timer_seconds}s`}
              · ${esc(r.host_name)}'s room</span>
          </span>
        </span>
        <span class="actions" style="gap:8px;flex-wrap:nowrap">
          ${r.watchable ? `<button class="act minor" onclick="watchRoom('${r.code}', this)">Watch</button>` : ''}
          <button class="act" onclick="joinOpenRoom('${r.code}', this)">Enter →</button>
        </span>
      </div>`).join('');
  } catch(e){ /* a transient poll failure isn't worth interrupting the user over */ }
}

async function joinOpenRoom(code, ctrl){
  return withName((name, c) => joinAs(code, name, c || ctrl), {code});
}

// [A345] Watch a Pro auction room: no seat, at any stage, with a name only.
async function watchRoom(code, ctrl){
  code = (code || $('#joinCode').value || '').trim().toUpperCase();
  if (!code){ slip('Enter a room code.'); return; }
  return withName((name, c) => watchAs(code, name, c || ctrl), {code, watching: true});
}

async function watchAs(code, name, ctrl){
  await busyClick(ctrl, 'Opening…', async () => {
    // [A373] Never watch a room you hold a seat in: that used to overwrite the seat for good.
    if (await backToSeat(code)) return;
    try {
      const r = await api(`/api/rooms/${code}/watch`, {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({name})});
      enterRoom(code, r.player_id);
    } catch(e){ slip(e.message); }
  });
}

async function createRoom(ctrl){
  // The button lives inside the panel the format choice opens, so this is unreachable in
  // practice -- checked anyway rather than trusting a UI state to hold an invariant the
  // request depends on.
  if (!CHOSEN_FORMAT){ slip('Pick a format first.'); return; }
  return withName((name, c) => createAs(name, c || ctrl), {creating: true});
}

async function createAs(name, ctrl){
  await busyClick(ctrl, 'Creating…', async () => {
    try {
      const r = await api('/api/rooms', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({
          // An auction room plays the ten-team league afterwards [A139].
          format: CHOSEN_FORMAT === 'auction' ? 'league' : CHOSEN_FORMAT,
          game: CHOSEN_FORMAT !== 'auction' ? 'draft' : CHOSEN_AUCTION,
          timer_seconds: CHOSEN_TIMER, host_name: name,
          draft_mode: CHOSEN_ROOM_DRAFT_MODE, is_open: CHOSEN_VISIBILITY,
          trades: CHOSEN_FORMAT === 'auction' && CHOSEN_AUCTION !== 'mini' && CHOSEN_TRADES,
          // [A151] Your saved kit, if you have one; an auction room ignores it.
          kit: savedKit()})});
      enterSeat(r.room.code, r.player_id);
    } catch(e){ slip(e.message); }
  });
}

async function joinRoom(ctrl, opts = {}){
  const code = $('#joinCode').value.trim().toUpperCase();
  if (!code){ slip('Enter a room code.'); return; }
  // [A170] Your own seat in a room you left: go straight back to it. Joining afresh is
  // refused once a room has started, and would mint a second seat if it were not.
  const left = leftRoom();
  if (left && left.code === code){ enterSeat(code, left.playerId); return; }
  return withName((name, c) => joinAs(code, name, c || ctrl), {
    code, ask: opts.ask, watch: (name, c) => watchAs(code, name, c)});
}

async function joinAs(code, name, ctrl){
  await busyClick(ctrl, 'Joining…', async () => {
    // [A373] A seat you already hold here: go back to it rather than taking a second one.
    if (await backToSeat(code)) return;
    try {
      const r = await api(`/api/rooms/${code}/join`, {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({name, kit: savedKit()})});
      enterJoined(code, r);
    } catch(e){
      // [A345] a started or full room can still be watched, if it is a Pro auction room
      slip(/started|full/.test(e.message) ? `${e.message}. If it's a Pro auction room, press Watch to follow it.` : e.message);
    }
  });
}

// localStorage, not the URL -- `player_id` must never sit in a shareable link (anyone
// with the link could act as you if it did). room.html reads this same key to resume.
const ROOM_STORAGE_KEY = 'iplegends_room';

function saveRoomSession(code, playerId){
  try { localStorage.setItem(ROOM_STORAGE_KEY, JSON.stringify({code, playerId})); }
  catch(e){ /* private browsing, quota, disabled storage -- resuming just won't work */ }
}

function enterRoom(code, playerId){
  stopRoomOpenPoll();
  saveRoomSession(code, playerId);
  location.href = '/rooms/' + code;
}

// [A373] The server has just given this id a seat: remember it as this room's seat.
// [A374] An auction whose bidding has started takes a newcomer in without a seat, for the
// host to give them one: only a seat is remembered as one (A373).
function enterJoined(code, r){
  if (r.room && r.room.players.some(p => p.player_id === r.player_id)) enterSeat(code, r.player_id);
  else enterRoom(code, r.player_id);
}

function enterSeat(code, playerId){
  rememberSeat(code, playerId);
  enterRoom(code, playerId);
}

// Go back to a seat this device holds in `code`, if the room still has it.
async function backToSeat(code){
  const seat = await liveSeat(code);
  if (!seat) return false;
  slip('You already have a seat in this room. Taking you back to it.');
  enterRoom(code, seat.pid);
  return true;
}

// [A170] A room left while it was still going. room.js writes this; the seat's id is
// kept on this device only, for the same reason as the session above.
const ROOM_LEFT_KEY = 'iplegends_room_left';

function leftRoom(){
  try { return JSON.parse(localStorage.getItem(ROOM_LEFT_KEY) || 'null'); }
  catch(e){ return null; }
}

function forgetLeftRoom(){
  try { localStorage.removeItem(ROOM_LEFT_KEY); } catch(e){}
}

// Offer the way back only while the server still has the seat and the room is still
// going: the server is the source of truth, as on room.html's own resume.
//
// [A373] Every seat this device holds, not only one left through the Leave button: Back
// from a room lands here too, and with nothing offered here the next step was Join (refused,
// the room had started) and then Watch, which overwrote the seat.
async function offerRejoin(){
  const left = leftRoom();
  if (left && left.code && left.playerId) rememberSeat(left.code, left.playerId);
  const codes = Object.entries(roomSeats()).sort((a, b) => b[1].at - a[1].at)
    .slice(0, 4).map(([code]) => code);
  const found = [];
  for (const code of codes){
    const seat = await liveSeat(code);
    if (!seat) continue;
    const me = seat.room.players.find(p => p.player_id === seat.pid);
    if (['complete', 'failed'].includes(seat.room.status)) continue;
    found.push({code, pid: seat.pid, name: me.name, status: seat.room.status});
  }
  if (left && !found.some(f => f.code === left.code)) forgetLeftRoom();
  if (!found.length) return;
  const card = $('#rejoinCard');
  card.innerHTML = found.map(f => `<p>You have a seat in room <b>${esc(f.code)}</b> as
      <b>${esc(f.name)}</b>${f.status === 'lobby' ? ', waiting to start' : '. It\'s still going'}.</p>
    <button class="act lead" data-rejoin="${esc(f.code)}">Back to ${esc(f.code)}</button>`).join('');
  card.classList.remove('hide');
  for (const f of found)
    card.querySelector(`[data-rejoin="${f.code}"]`).onclick = () => enterRoom(f.code, f.pid);
}

// [A373] Back from a room on a phone often restores this page from the browser's
// back/forward cache without running any of it again, so the card would show the seats as
// they were when you left. Check again whenever the page is shown that way.
window.addEventListener('pageshow', e => { if (e.persisted) offerRejoin(); });

async function boot(){
  // Still fire-and-forget for the auth control itself, but chained here too: a signed-in
  // visitor's own name field starts filled with their username rather than blank, since
  // that's who they almost always want to play as. Only when the field is still empty --
  // never overwrites something already typed -- and left editable either way.
  loadMe().then(() => {
    if (!ME || !ME.username) return;
    // Both panels' name fields, since either could be the one the visitor lands on.
    for (const id of ['#roomName', '#roomNameJoin', '#nameAsk']){
      const el = $(id);
      if (el && !el.value.trim()) el.value = ME.username;
    }
  });
  const m = await loadMeta();
  renderDeckStats(m);
}

boot().then(() => {
  drawFormatWheel();
  offerRejoin();
  // A room.html redirect here (no matching localStorage session, or a verify failure)
  // carries the code it couldn't resolve so the join tab can be pre-filled instead of
  // making the visitor retype it.
  const q = new URLSearchParams(location.search);
  const watch = q.get('watch');                       // [A345] a watch link
  // [A375] A link's code opens the name pop-up straight away: the field below the open
  // rooms was missed, and an empty one used to join as "Player".
  if (watch){
    pickSetupTab('join');
    $('#joinCode').value = watch.toUpperCase();
    $('#joinWatchNote').classList.remove('hide');
    const c = watch.toUpperCase();
    backToSeat(c).then(held => { if (!held) withName((name, b) => watchAs(c, name, b),
                                                     {code: c, watching: true, ask: true}); });
    return;
  }
  const code = q.get('code');
  if (code){
    pickSetupTab('join');
    $('#joinCode').value = code.toUpperCase();
    backToSeat(code.toUpperCase()).then(held => { if (!held) joinRoom(null, {ask: true}); });
    return;
  }
  if (q.has('join')) { pickSetupTab('join'); return; }
  applyPlay(q.get('play'), q.get('game'), q.get('mode'));
});

// [A341] Arriving from a Draft or Auction "With friends" button: show only that game's
// formats, and for an auction open it straight away with the type already chosen. Any
// other arrival shows every format, as before.
const ROOM_GAMES = ['mini', 'mega', 'auction'];
function applyPlay(play, game, mode){
  if (play !== 'draft' && play !== 'auction') return;
  document.querySelectorAll('#formatChoices .pick').forEach(b =>
    b.classList.toggle('hide', (b.dataset.format === 'auction') !== (play === 'auction')));
  $('#setupStripLeft').textContent = play === 'auction' ? 'Auction with friends' : 'Draft with friends';
  markCurrentNav('/' + play);   // the top bar has no Rooms item since A341
  $('#setupStripLeft').nextElementSibling.textContent = 'Open or private';
  if (play === 'auction'){
    if (ROOM_GAMES.includes(game)) pickAuctionGame(game);
    pickFormat('auction');
  } else if (mode === 'memory') pickRoomDraftMode('memory');
}
