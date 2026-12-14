// The live room page: lobby, live draft, match reveal, result. Reached only by
// navigation from /rooms (create/join, which saves {code, playerId} to localStorage
// then sends the browser here) or a reload/bookmark of this page's own URL, in which
// case this page's own boot (bottom of file) verifies the saved session against the
// URL's own room code before resuming anything.

/* --- a room's own completed match: renderScorecard/copyRoomCode's data source --- */
let ROOM_MATCH_DATA = null;
// [A149] The room version ROOM_MATCH_DATA was fetched at, and when -- see pollRoomNow.
let ROOM_MATCH_AT = -1, ROOM_MATCH_FETCHED = 0;
const ROOM_MATCH_RECHECK_MS = 10000;

function showRoomScorecard(i){
  renderScorecard(ROOM_MATCH_DATA.results[i].result);
}

function copyRoomCode(){
  navigator.clipboard.writeText(ROOM_CODE)
    .then(() => slip('Copied — share this code with friends.'))
    .catch(() => slip(ROOM_CODE));
}

// The code is what somebody TYPES on /rooms's join tab; the link is what you paste into
// a chat. Both are kept because they serve different flows and neither replaces the
// other.
//
// The URL carries the room code and NOTHING ELSE, which is load-bearing rather than
// tidy. A99 deliberately put {code, playerId} in localStorage instead of the URL
// because `player_id` is this app's only proof of which seat you are -- there are no
// accounts in a room -- so a player_id in a shareable link would hand every recipient
// the ability to act AS that seat: pick their cards, leave, or call their toss. A
// recipient of this link is a stranger to the room and must stay one: /rooms/{code}
// finds no matching localStorage session and bounces them to /rooms?code=..., where
// they enter their own name and `join_room` mints them their own fresh player_id.
//
// Measured against all three states before the wording was written, because the link is
// NOT valid forever and copy that implied otherwise would be a lie: `join_room` refuses
// once `status != 'lobby'` ("this room has already started") and, separately, once the
// seats are taken ("this room is full"). Both were reproduced -- a lobby room with a
// free seat joins and mints a fresh player_id; a drafting room and a full room each
// bounce the recipient to /rooms?code=... with that exact reason shown as a toast, which
// is graceful rather than a 404. Hence "in the lobby with a seat free", covering both
// refusals: "still in the lobby" alone would over-promise on a full room.
function copyRoomLink(){
  const url = `${location.origin}/rooms/${ROOM_CODE}`;
  navigator.clipboard.writeText(url)
    .then(() => slip('Link copied — good while the room is in the lobby with a seat free.'))
    .catch(() => slip(url));
}

// --- watching [A345] -------------------------------------------------------------------------
//
// A Pro auction room can be watched: its host may run it without a seat, and anyone with the
// watch link may follow it at any stage. A watcher is never a seat, so "am I watching" is
// simply "am I not one of the players" -- the host running the room without playing included.
function roomIsWatching(){
  return !!(ROOM && MY_PID && !ROOM.players.some(p => p.player_id === MY_PID));
}
window.roomIsWatching = roomIsWatching;

function roomHasPass(){ return typeof ME !== 'undefined' && !!(ME && ME.premium); }

function copyWatchLink(){
  const url = `${location.origin}/rooms?watch=${ROOM_CODE}`;
  navigator.clipboard.writeText(url)
    .then(() => slip('Watch link copied — anyone can follow the room with it, at any stage.'))
    .catch(() => slip(url));
}

function renderLobbyWatch(r){
  const wrap = $('#lobbyWatchWrap');
  if (!wrap) return;
  const host = MY_PID === r.host_id;
  const auction = r.game !== 'draft';
  wrap.classList.toggle('hide', !(r.watch_open || (host && auction)));
  if (!r.watch_open){
    if (host && auction) $('#lobbyWatch').innerHTML = roomHasPass()
      ? `<div class="note">Make this a Pro room to run the
      auction without playing in it, and to let anyone watch with a link.</div>`
      : `<div class="pass-teaser"><span><b>Host without playing.</b> In a Pro room you can run the auction
      without a franchise, and anyone can watch with a link.</span>
      <button class="act minor" onclick="passPromo('room-watch')">★ What a pass adds</button></div>`;
    $('#lobbyWatchCount').textContent = '';
    return;
  }
  $('#lobbyWatchCount').textContent = `${r.watchers.length} of ${r.watchers_max} · the bidding, every squad, every match`;
  const choice = host
    ? `<div class="room-choices">
         <button class="room-choice${r.host_watching ? '' : ' sel'}" onclick="setHostWatch(false, this)">I'm playing</button>
         <button class="room-choice${r.host_watching ? ' sel' : ''}" onclick="setHostWatch(true, this)">Host without playing</button>
       </div>
       <div class="note" style="margin-top:6px">${r.host_watching
         ? 'You run the room — start, pause, skip, pace the matches — without a franchise, so every seat is free for someone else.'
         : 'Give up your seat to run the auction without bidding in it.'}</div>`
    : '';
  const names = r.watchers.length
    ? `<div class="dr-chips" style="margin-top:8px">${r.watchers.map(n => `<span class="dr-chip">${esc(n)}</span>`).join('')}</div>`
    : '<div class="note" style="margin-top:8px">Nobody watching yet.</div>';
  $('#lobbyWatch').innerHTML = `${choice}${names}
    <div class="actions" style="margin-top:10px">
      <button class="act" onclick="copyWatchLink()">Copy watch link</button>
    </div>`;
}

async function setHostWatch(on, ctrl){
  if (!ROOM || !!ROOM.host_watching === on) return;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/host-watch`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, on})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

let ROOM_CODE = null, MY_PID = null, ROOM = null, ROOM_POLL = null, ROOM_PENDING = null;
// The highest room `version` (migration 030) this client has already applied. Several
// seats poll the same room on their own timers and a response can take longer than the
// 2s interval, so two requests are routinely in flight at once and can land in either
// order -- and every response used to be applied on arrival regardless of when the
// server actually read it. That is what made a pick appear and then vanish: the poll
// issued just before a pick landed could return just after it and roll the UI back onto
// pre-pick state, leaving a seat looking at its own turn with nothing selectable
// (ROOM_PENDING is only ever set by a real click, never restored by a render). Ordering
// by a server-assigned counter is the fix; arrival order is not information.
let ROOM_VERSION_SEEN = -1;
// The per-pick countdown. ROOM_TIMER_BASE is just {startedAt, max} -- when the server
// says this turn began, and how long a turn is. Everything else is derived from
// serverClock() below, so the countdown is a computation rather than a local decrement,
// and re-rendering it can never make it drift.
let ROOM_TIMER_TICK = null, ROOM_TIMER_BASE = null;

// Our estimate of the server's clock. Naively this is just `server_now - Date.now()`
// measured on any response -- but that difference also contains however long the
// response spent in flight, which varies from poll to poll, so re-measuring it on every
// poll makes the estimate jitter by exactly the amount the countdown used to jump by.
// (The original bug was the same quantity in a different place: a "seconds remaining"
// value stamped with its ARRIVAL time. Deriving from the server's clock instead is
// necessary but not sufficient -- measured, a 3s-delayed response still read 3s high.)
//
// So: NTP's two standard moves. Halve the round trip, on the assumption the two legs are
// roughly symmetric, which removes most of the delay rather than all of one leg. And keep
// the sample with the SMALLEST round trip seen rather than the most recent one, because
// the fastest exchange is the least contaminated -- which also means the estimate settles
// after the first few polls and then stops moving, so the displayed clock stops twitching.
let ROOM_CLOCK_OFFSET = 0, ROOM_CLOCK_BEST_RTT = Infinity;

function serverClock(){ return Date.now() / 1000 + ROOM_CLOCK_OFFSET; }

// Every room fetch goes through here rather than `api` directly, so a clock sample is
// taken from whatever response happens to be quickest -- polls and mutations alike.
async function roomApi(path, opts){
  const t0 = Date.now();
  const body = await api(path, opts);
  const t1 = Date.now();
  if (body && typeof body.server_now === 'number'){
    const rtt = (t1 - t0) / 1000;
    if (rtt < ROOM_CLOCK_BEST_RTT){
      ROOM_CLOCK_BEST_RTT = rtt;
      ROOM_CLOCK_OFFSET = body.server_now + rtt / 2 - t1 / 1000;
    }
  }
  return body;
}

// [A146] A live move -- a pick, a bid, a pass. Three things the plain fetch did not do,
// and each was a way a move the player made simply did not happen:
//  * It gives up after ROOM_MOVE_TIMEOUT_MS, not the page-load 15s: a 15-second lot cannot
//    afford a request that hangs for all of it.
//  * With `retry`, a request that never got an answer (a timeout, a dropped connection, a
//    503 while the room was busy) is sent once more. That is only safe because every
//    retried move names what it was about -- a pick its pick count, a bid its lot and
//    price -- so a repeat of a move that DID land is refused or ignored, never doubled.
//    And a refusal of the retry is exactly that case, so it is treated as success.
//  * A 409 refusal now carries the room as it really is, which is applied at once, so the
//    screen shows why ("outbid", "that lot has closed") instead of the stale state the
//    player clicked against sitting there until the next poll.
const ROOM_MOVE_TIMEOUT_MS = 7000;
async function roomPost(path, payload, retry){
  const opts = {method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({player_id: MY_PID, ...payload}),
                timeoutMs: ROOM_MOVE_TIMEOUT_MS,
                // [A231] sent again on a fresh connection if stuck -- only the moves that
                // are safe to repeat, which are exactly the ones safe to retry
                hedge: !!retry};
  for (let attempt = 0; ; attempt++){
    try {
      return await roomApi(path, opts);
    } catch(e){
      const room = e.status === 409 && e.body && e.body.room;
      if (room){
        applyRoom(room);
        if (attempt > 0) return room;     // the first attempt landed after all
        e.room = room;
        throw e;
      }
      const transient = e.timeout || e.status === 503 || e.status === undefined;
      if (retry && transient && attempt === 0){
        await new Promise(r => setTimeout(r, 400));
        continue;
      }
      if (transient) pollRoom(true);      // show where the room really is meanwhile
      throw e;
    }
  }
}
// Whose squad the "Batting order" column shows during someone else's turn: false = the
// active player's (the default), true = my own. Resets whenever the active player changes
// so a stale choice doesn't linger into the next person's turn.
let ROOM_VIEW_MINE = false, ROOM_VIEW_LAST_ACTIVE = null;
// Match phase: ROOM_REVEAL_ACTIVE is the current_matches entry we're animating for the
// viewer right now (or null) -- while set, incoming polls are ignored for rendering so
// a live over-by-over stepper is never restarted out from under the viewer; the fresh
// data still lands in ROOM_MATCH_DATA and is read the moment the reveal finishes.
// ROOM_REVEALED holds every playoff stage already animated, so a fixture is never
// re-revealed on a later poll. ROOM_SPECTATE_SHOWN gates the one-time "your run
// is over" choice screen. ROOM_LEAGUE_REVEALED_THROUGH is ROOM_REVEALED's own
// analogue for a league room's round-robin, which needs a COUNT rather than a stage
// name -- every one of its fixtures shares the literal stage "league", not a unique
// label like "Semi-final 1". All of them reset per room in enterRoom.
// Auto-advance. The host used to be a required CLICK on every step -- 74 of them for a
// ten-seat league room, each one blocking all nine other seats on "Waiting for the host
// to continue…". The tournament's result is already fully computed by then (revealing is
// presentation, A82), so the host paces it rather than gates it: the countdown starts as
// soon as this client is no longer mid-reveal and fires the same call the button did.
//
// Armed only on the host's own client, because only the host may make these calls -- and
// that is what keeps the reveal SHARED rather than every seat running off at its own
// pace. A host who closes the tab is covered separately and server-side, by
// `room_match.MATCH_STEP_TIMEOUT_S`, so nothing here is load-bearing against a freeze.
//
// `key` is what the countdown is FOR (a round label, or the league cursor position), so a
// poll landing mid-countdown re-renders without restarting it, and a genuinely new step
// re-arms it.
let ROOM_AUTO = null;          // {key, deadline, paused, fire}
let ROOM_AUTO_TICK = null;
// A knockout result wants a beat to be read; a league fixture is one row of a montage
// with 69 others behind it, so it moves briskly. Skip ahead exists for both.
const ROOM_AUTO_MS = 6000, ROOM_LEAGUE_AUTO_MS = 2000;

function roomDisarmAuto(){
  ROOM_AUTO = null;
  if (ROOM_AUTO_TICK){ clearInterval(ROOM_AUTO_TICK); ROOM_AUTO_TICK = null; }
}

function roomArmAuto(key, ms, fire){
  if (ROOM_AUTO && ROOM_AUTO.key === key) return;   // already counting for this step
  ROOM_AUTO = {key, deadline: Date.now() + ms, paused: false, fire};
  if (!ROOM_AUTO_TICK) ROOM_AUTO_TICK = setInterval(roomAutoTick, 250);
  roomAutoTick();
}

function roomAutoTick(){
  const el = $('#roomAutoLine');
  if (!ROOM_AUTO){ if (el) el.textContent = ''; return; }
  if (ROOM_AUTO.paused){ if (el) el.textContent = 'Paused'; return; }
  const left = Math.max(0, Math.ceil((ROOM_AUTO.deadline - Date.now()) / 1000));
  if (el) el.textContent = left > 0 ? `Continuing in ${left}…` : 'Continuing…';
  if (left > 0) return;
  const fire = ROOM_AUTO.fire;
  roomDisarmAuto();
  fire();
}

function roomAutoPause(btn){
  if (!ROOM_AUTO) return;
  ROOM_AUTO.paused = !ROOM_AUTO.paused;
  // Restart the countdown from full on resume rather than resuming a stale deadline --
  // whoever hit pause wanted to look at something, and handing them one second back is
  // worse than handing them the whole beat again.
  if (!ROOM_AUTO.paused) ROOM_AUTO.deadline = Date.now() + ROOM_AUTO_MS;
  if (btn) btn.textContent = ROOM_AUTO.paused ? 'Resume' : 'Pause';
  roomAutoTick();
}

function roomAutoNow(){
  if (!ROOM_AUTO) return;
  const fire = ROOM_AUTO.fire;
  roomDisarmAuto();
  fire();
}

let ROOM_REVEAL_ACTIVE = null, ROOM_SPECTATE_SHOWN = false;
// [A149] Every playoff stage this viewer has already watched (or was never going to):
// a SET, because everyone now watches every match and a round can hold two at once.
// ROOM_REVEAL_SYNCED marks the first match payload of a visit, which is taken as
// already seen -- see roomSyncSeen.
let ROOM_REVEALED = new Set(), ROOM_REVEAL_SYNCED = false;
let ROOM_LEAGUE_REVEALED_THROUGH = 0;
// Bumped ONLY by a mutation (toss/advance/pick/kick/start) -- never by pollRoom itself.
// A poll captures the CURRENT generation before its request and only applies its result
// if nothing bumped it in the meantime, which is what stops a poll that was already in
// flight from clobbering a mutation's fresher result with stale pre-mutation state.
// Deliberately NOT bumped per poll: polling round-trips can run longer than the 2s
// interval, and if every poll bumped its own counter, an in-flight poll would always
// find a NEWER poll's bump waiting by the time it returns -- discarding every single
// response forever, since nothing ever catches up. Reads never compete with each
// other, only a genuine write needs to invalidate an older read.
let ROOM_GEN = 0;

// The room's OWN mode, not a caller's local preference (see migration 023's own note):
// every mode-gated render inside a room reads THIS, falling back to 'stat' before ROOM
// has loaded at all.
function roomDraftMode(){
  return (ROOM && ROOM.draft_mode) || 'stat';
}
function effectiveDraftMode(){
  return roomDraftMode();
}

// A minimal two-screen version of the old all-page `go()` -- this page only ever shows
// its own #room (lobby/draft/result/failed, toggled internally by renderRoom) or
// #reveal (the match toss/over-stepper), never home/draft/season.
function go(id){
  for (const s of ['room', 'reveal', 'analysis'])
    $('#' + s).classList.toggle('hide', s !== id);
  window.scrollTo(0, 0);
}

const ROOM_STORAGE_KEY = 'iplegends_room';

function saveRoomSession(code, playerId){
  try { localStorage.setItem(ROOM_STORAGE_KEY, JSON.stringify({code, playerId})); }
  catch(e){ /* private browsing, quota, disabled storage -- resuming just won't work */ }
}

function clearRoomSession(){
  try { localStorage.removeItem(ROOM_STORAGE_KEY); } catch(e){}
}

// Every "leave"/"done" action in a room funnels through here: a non-host seat still in
// the LOBBY is freed server-side (fire-and-forget -- the room is being abandoned either
// way), the saved session is cleared so a later reload doesn't try to resurrect it, and
// the browser goes home. Mirrors the single-page app's old go('home') exactly, minus
// the parts that were about switching to a DIFFERENT section of the same page.
function leaveRoomAndGoHome(){
  // [A345] A watcher holds no seat, so there is nothing to keep or come back to.
  if (ROOM_CODE && ROOM && roomIsWatching() && MY_PID !== ROOM.host_id){
    api(`/api/rooms/${ROOM_CODE}/unwatch`, {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({player_id: MY_PID}), retry: false}).catch(() => {});
    forgetLeftRoom(ROOM_CODE);
    clearRoomSession();
    location.href = '/';
    return;
  }
  // [A170] Once a room has started your seat cannot be freed -- it stays, and the room
  // plays on for you. Forgetting its id used to lock you out for good, because joining
  // by code is refused after the lobby. So it is kept under its own key: home does not
  // bounce you back in, and /rooms offers the way back.
  const inProgress = ROOM_CODE && ROOM && !['lobby', 'complete', 'failed'].includes(ROOM.status);
  if (inProgress && !confirm('Leave this room? Your seat stays and the room carries on. '
                              + 'You can come back from Rooms.')) return;
  if (ROOM_CODE && ROOM && ROOM.status === 'lobby' && MY_PID !== ROOM.host_id){
    forgetSeat(ROOM_CODE);   // [A373] a lobby seat really is freed
    api(`/api/rooms/${ROOM_CODE}/leave`, {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({player_id: MY_PID})}).catch(() => {});
  }
  if (inProgress) rememberLeftRoom(ROOM_CODE, MY_PID);
  else forgetLeftRoom(ROOM_CODE);
  clearRoomSession();
  location.href = inProgress ? '/rooms' : '/';
}

const ROOM_LEFT_KEY = 'iplegends_room_left';

function rememberLeftRoom(code, playerId){
  try { localStorage.setItem(ROOM_LEFT_KEY, JSON.stringify({code, playerId, at: Date.now()})); }
  catch(e){}
}

function forgetLeftRoom(code){
  try {
    const left = JSON.parse(localStorage.getItem(ROOM_LEFT_KEY) || 'null');
    if (left && (!code || left.code === code)) localStorage.removeItem(ROOM_LEFT_KEY);
  } catch(e){}
}

// The shared nav's logo goes home; from inside a room "home" has to mean leaving it, or
// the saved session sends the visitor straight back here (index.html resumes it).
document.addEventListener('DOMContentLoaded', () => {
  const home = document.querySelector('.topnav [data-home]');
  if (home) home.addEventListener('click', e => { e.preventDefault(); leaveRoomAndGoHome(); });
});

function enterRoom(code, playerId){
  saveRoomSession(code, playerId);
  forgetLeftRoom(code);   // [A170] back in, so nothing to come back to
  ROOM_CODE = code; MY_PID = playerId; ROOM_PENDING = null;
  ROOM_REVEAL_ACTIVE = null; ROOM_REVEALED = new Set(); ROOM_REVEAL_SYNCED = false;
  ROOM_SPECTATE_SHOWN = false;
  ROOM_LEAGUE_REVEALED_THROUGH = 0;
  // Reset per ROOM, not per session: versions are counted per room row, so a version
  // carried over from a room we just left would silently reject the new room's early
  // states until it happened to climb past it.
  ROOM_VERSION_SEEN = -1;
  ROOM_MATCH_AT = -1; ROOM_MATCH_FETCHED = 0;
  ROOM_POLL_FAILS = 0;
  ROOM_POLL_INFLIGHT = false; ROOM_POLL_STARTED = 0;
  ROOM_TIMER_BASE = null;
  // Re-measured per room rather than kept for the tab's lifetime: the best-RTT sample is
  // sticky by design, and a lucky sample from an earlier session is not evidence about
  // this one (the device may have changed network entirely between the two).
  ROOM_CLOCK_OFFSET = 0; ROOM_CLOCK_BEST_RTT = Infinity;
  go('room');
  pollRoom(true);
  if (ROOM_POLL) clearInterval(ROOM_POLL);
  ROOM_POLL = setInterval(pollRoom, ROOM_POLL_TICK_MS);
  if (ROOM_TIMER_TICK) clearInterval(ROOM_TIMER_TICK);
  ROOM_TIMER_TICK = setInterval(tickRoomTimer, 1000);
  watchRoomVisibility();
}

// Browsers throttle setInterval hard in a background tab (to roughly once a minute) and
// suspend it outright when a phone locks or the user switches apps -- so a seat that
// tabs away stops polling entirely, sees neither its own turn arriving nor the clock
// running out, and comes back to a screen that has been frozen for minutes and a pick
// that was auto-made for it. Nothing here used to notice that at all. Polling therefore
// stops on hide (it was not working anyway, and a throttled interval firing on a stale
// tab is just noise) and, on return, fetches IMMEDIATELY rather than waiting up to a
// further 2s to catch up.
let ROOM_VISIBILITY_BOUND = false;
function watchRoomVisibility(){
  if (ROOM_VISIBILITY_BOUND) return;
  ROOM_VISIBILITY_BOUND = true;
  document.addEventListener('visibilitychange', () => {
    if (!ROOM_CODE) return;
    if (document.hidden){
      // [A233] A draft keeps polling while hidden, slowly (ROOM_POLL_HIDDEN_MS), so a
      // player who switched tabs while somebody else picked still learns that their own
      // turn has come -- the tab's title says so (roomTurnAlert). A desktop browser runs
      // a hidden tab's timers about once a second, then about once a minute after five
      // minutes; a phone that switched apps runs nothing at all. So this helps the
      // laptop drafter, and only a push notification could reach the phone.
      if (ROOM_POLL && !(ROOM && ROOM.status === 'drafting')){
        clearInterval(ROOM_POLL); ROOM_POLL = null;
      }
    } else {
      // Every status resumes, 'complete' and 'failed' included -- the match phase polls
      // on this same interval, and a stranded room waits for anyone's Play again. A
      // draft keeps its interval while hidden (below), so it may already be running.
      pollRoom(true);
      if (!ROOM_POLL) ROOM_POLL = setInterval(pollRoom, ROOM_POLL_TICK_MS);
      // The countdown is derived from the server's own clock rather than counted down
      // locally, so it needs no catch-up of its own here -- re-rendering it is enough,
      // and it will already show the correct (probably expired) value.
      tickRoomTimer();
    }
  });
  // A phone waking or a network coming back does not always fire visibilitychange, and
  // a poll that fires while offline fails silently and waits a full interval to retry.
  window.addEventListener('online', () => { if (ROOM_CODE) pollRoom(true); });
}

// Apply a room payload only if it is NEWER than whatever we last applied. Returns
// whether it was applied, so a caller that fetched something further off the back of it
// (the match payload) can drop that too rather than pairing fresh data with stale.
//
// Every path that receives a room object goes through here -- polls AND mutation
// responses alike. A mutation is not automatically fresher than a poll already applied:
// its own response was built before any poll issued after it, so ordering both by the
// same server-assigned counter is what makes the two safe to interleave at all.
let ROOM_RUN_SEEN = null;     // [A311] which run of the tournament this page has shown
function applyRoom(room){
  // [A360] Before the staleness check: the chat's newest id only grows, and a poll that
  // carries no new room state can still carry a new message.
  if (typeof chatOnRoom === 'function') chatOnRoom(room);
  if (typeof voiceOnRoom === 'function') voiceOnRoom(room);   // [A362], same reason
  // [A374] Someone arriving does not move the version either (A345), so who is waiting for
  // a seat is read from every payload, as presence is.
  roomSeatChanges(room);
  if (room.version <= ROOM_VERSION_SEEN){ roomPresence(room); return false; }
  ROOM_VERSION_SEEN = room.version;
  // [A311] Run it back: a new run is a new tournament on the same squads, so whatever this
  // page remembers about the last one's matches is forgotten.
  if (ROOM_RUN_SEEN !== null && (room.run || 0) !== ROOM_RUN_SEEN) resetRoomMatchState();
  ROOM_RUN_SEEN = room.run || 0;
  ROOM = room;
  // [A373] The server says this id is a seat here, so it is remembered as this room's seat.
  if (MY_PID && room.players.some(p => p.player_id === MY_PID)) rememberSeat(ROOM_CODE, MY_PID);
  if (room.status === 'drafting'){
    // Only what the server actually asserts -- when the turn began, and how long a turn
    // is. No arrival time is recorded, because the countdown must not depend on one.
    ROOM_TIMER_BASE = {
      startedAt: room.turn_started_at,
      max: room.timer_seconds || 30,
    };
  } else {
    ROOM_TIMER_BASE = null;
  }
  return true;
}

// [A146] Polling ticks every second but only fetches every second while a clock is live
// (a draft turn, a lot on the floor) -- everywhere else every two, as before. A second
// matters there: an opponent's bid seen two seconds late was a bid answered against a
// stale price, and a turn noticed two seconds late was two seconds off a 15-second clock.
//
// And never more than one poll in flight. A poll used to fire every interval whether or
// not the last had answered, so a slow moment -- a cold server, a phone on a weak signal
// -- stacked requests on top of each other, each one making the next slower: exactly the
// moment a room felt stuck. A poll that has had no answer for ROOM_POLL_STUCK_MS is given
// up on, so one lost request can never stop polling altogether.
const ROOM_POLL_TICK_MS = 1000, ROOM_POLL_IDLE_MS = 2000, ROOM_POLL_STUCK_MS = 8000;
const ROOM_POLL_HIDDEN_MS = 3000;   // [A233] a hidden tab's draft poll
let ROOM_POLL_STARTED = 0, ROOM_POLL_INFLIGHT = false;
function roomClockLive(){
  return !!ROOM && (ROOM.status === 'drafting' || ROOM.status === 'auctioning');
}

// `now` skips the idle-phase spacing (not the in-flight guard): a tab coming back, the
// network returning, a move that failed -- each wants the room immediately.
async function pollRoom(now){
  if (!ROOM_CODE) return;
  const since = Date.now() - ROOM_POLL_STARTED;
  if (ROOM_POLL_INFLIGHT && since < ROOM_POLL_STUCK_MS) return;
  if (document.hidden){
    // Only a draft polls while hidden, and slowly (see watchRoomVisibility).
    if (!(ROOM && ROOM.status === 'drafting')) return;
    if (now !== true && since < ROOM_POLL_HIDDEN_MS - 100) return;
  }
  // [A345] A watcher polls every two seconds even on a live clock: nothing they do races it.
  if (now !== true && (!roomClockLive() || roomIsWatching()) && since < ROOM_POLL_IDLE_MS - 100) return;
  ROOM_POLL_INFLIGHT = true;
  ROOM_POLL_STARTED = Date.now();
  const started = ROOM_POLL_STARTED;
  try { await pollRoomNow(); }
  finally { if (ROOM_POLL_STARTED === started) ROOM_POLL_INFLIGHT = false; }
}

async function pollRoomNow(){
  const myGen = ROOM_GEN;   // a mutation started after this poll was issued supersedes it
  try {
    // player_id identifies the caller so the server knows whose options (if anyone's)
    // to include -- only the currently active seat's own caller ever sees them.
    const room = await roomApi('/api/rooms/' + ROOM_CODE + '?player_id=' + encodeURIComponent(MY_PID),
                               {timeoutMs: ROOM_POLL_STUCK_MS, retry: false, hedge: true});
    if (myGen !== ROOM_GEN) return;
    const fresh = applyRoom(room);
    // [A149] A poll whose room version is not new used to stop here, and the match data
    // was only ever fetched on a NEW version. That froze a room for good: when a poll
    // stored a new version but was then superseded by a mutation before it could store
    // the match data (the host's own countdown firing, say, and being refused), the page
    // held a match older than its version with no reason ever to ask again. And because
    // the server's own inactivity failsafe (A122) runs only when somebody asks for the
    // match, a room whose pages were all waiting on a version change nobody would make
    // never advanced at all. So the match is fetched when it is BEHIND the version it
    // belongs to, and re-checked every ROOM_MATCH_RECHECK_MS while the tournament runs.
    const matchStale = !!ROOM && ROOM.status === 'complete' && (
      ROOM_MATCH_AT < ROOM_VERSION_SEEN ||
      (!(ROOM_MATCH_DATA && ROOM_MATCH_DATA.complete)
        && Date.now() - ROOM_MATCH_FETCHED > ROOM_MATCH_RECHECK_MS));
    if (!fresh && !matchStale) return;     // an older read than one already applied
    roomOnline(true);
    if (ROOM.status === 'complete'){
      // The match phase keeps polling on the SAME interval as the draft -- a toss
      // winner, or the host advancing, needs every other seat's own screen to pick the
      // change up without a manual refresh.
      const at = ROOM_VERSION_SEEN;
      const m = await api(`/api/rooms/${ROOM_CODE}/match?player_id=${encodeURIComponent(MY_PID)}`,
                        {retry: false, hedge: true});   // part of the poll: the next poll is the retry
      if (myGen !== ROOM_GEN) return;
      // The match payload is a SECOND request and races the same way the room one does,
      // so it needs the same ordering rather than being trusted for having arrived. It
      // carries no version of its own, but every match move is written through
      // `_save_room` (web/room_match.py) and so moves the room's -- meaning a room
      // version that advanced while this was in flight is exactly the signal that a
      // newer poll has already fetched a fresher match than this one.
      if (at !== ROOM_VERSION_SEEN) return;
      ROOM_MATCH_DATA = m;
      ROOM_MATCH_AT = at;
      ROOM_MATCH_FETCHED = Date.now();
    }
    renderRoom();
  } catch(e){
    if (e.status === 404){
      // The room is GONE, not unreachable -- swept past ROOM_TTL_HOURS, most likely.
      // Counting this as a connectivity failure would sit a "Reconnecting…" notice over
      // a room that is never coming back. Handled the same way `boot`'s own resume
      // handles a 404: clear the saved session for good and send them somewhere real.
      if (ROOM_POLL){ clearInterval(ROOM_POLL); ROOM_POLL = null; }
      clearRoomSession();
      forgetSeat(ROOM_CODE);
      slip('This room has expired.');
      location.href = '/rooms';
      return;
    }
    // A single failure is genuinely not worth interrupting anyone over -- but silently
    // swallowing EVERY one is what made a room that was actually erroring look exactly
    // like a room that was merely slow, for players and for anyone trying to debug it.
    // roomOnline counts consecutive failures and only says anything once they stop
    // looking like a blip.
    roomOnline(false);
  }
}

// Consecutive poll failures, and the banner they eventually earn. One dropped request on
// a phone changing cells is normal and says nothing; several in a row is worth showing,
// because the screen is otherwise frozen with no explanation.
let ROOM_POLL_FAILS = 0;
const ROOM_FAILS_BEFORE_WARNING = 3;
function roomOnline(ok){
  ROOM_POLL_FAILS = ok ? 0 : ROOM_POLL_FAILS + 1;
  const el = $('#roomOffline');
  if (!el) return;
  el.classList.toggle('hide', ROOM_POLL_FAILS < ROOM_FAILS_BEFORE_WARNING);
}

async function startRoomDraft(ctrl){
  await busyClick(ctrl, ROOM && ROOM.game !== 'draft' ? 'Opening…' : 'Starting…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/start`, {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({player_id: MY_PID})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

function roomOpenSlots(me){
  const open = new Set(Array.from({length:11}, (_, i) => i + 1));
  open.add(12);
  me.order.forEach((c, i) => { if (c) open.delete(i + 1); });
  if (me.impact) open.delete(12);
  return open;
}

function roomTake(i, ctrl){
  // Always a two-step confirm, even when only one slot is eligible -- clicking "Take"
  // must never itself commit the pick. A single eligible row still gets highlighted
  // (roomOrderRow's own eligibility check already handles that), the player just has
  // to click it, the same as when there's a real choice among several rows.
  const me = ROOM.players.find(p => p.player_id === MY_PID);
  const card = me.deal.options[i];
  // `at` pins the selection to THIS deal. An index only means something against the deal
  // it was read from, and a turn can end under the player -- the clock's auto-pick -- so
  // renderRoomDraft drops any selection made at a different pick count.
  ROOM_PENDING = (ROOM_PENDING && ROOM_PENDING.index === i)
    ? null : {index: i, card, at: me.picks_made};
  renderRoom();
  if (ROOM_PENDING && STACKED_DRAFT.matches) roomOpenPickSheet(me);
}

// The phone slot picker (common.js), fed this seat's own order.
function roomOpenPickSheet(me){
  const {index, card} = ROOM_PENDING;
  const slots = [...roomOpenSlots(me)]
    .filter(s => s === 12 || card.positions.includes(s)).sort((a, b) => a - b);
  if (!slots.length) return;
  const overseas = [...me.order, me.impact].filter(c => c && c.overseas).length;
  const cap = META && META.overseas_cap;
  openSlotSheet({
    name: card.name,
    status: `${me.picks_made} of 12 chosen` + (cap ? ` · ${overseas} of ${cap} overseas` : ''),
    slots,
    onChoose: slot => roomSubmitPick(index, slot, null, ROOM_PENDING && ROOM_PENDING.at),
    onCancel: () => { ROOM_PENDING = null; renderRoom(); },
  });
}

function roomRowClick(slot, ctrl){
  if (!ROOM_PENDING) return;
  roomSubmitPick(ROOM_PENDING.index, slot, ctrl, ROOM_PENDING.at);
}

// `at` is this seat's pick count when the card was chosen [A146]: the server refuses the
// pick if the clock has since picked for this seat, rather than applying the index to a
// fresh deal the player never saw.
async function roomSubmitPick(index, slot, ctrl, at){
  await busyClick(ctrl, 'Taking…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomPost(`/api/rooms/${ROOM_CODE}/pick`,
        {index, slot, picks_made: (typeof at === 'number') ? at : null}, true);
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      // Cleared unconditionally, not only when applyRoom accepted: the selection this
      // held has been submitted either way, and leaving it set would let a second click
      // resubmit an index against a deal the server has already moved past.
      ROOM_PENDING = null;
      renderRoom();
    } catch(e){
      if (e.room){ ROOM_PENDING = null; renderRoom(); }
      slip(e.message);
    }
  });
}

function renderRoom(){
  const r = ROOM;
  if (!r) return;
  $('#roomLobby').classList.toggle('hide', r.status !== 'lobby');
  $('#roomDraft').classList.toggle('hide', r.status !== 'drafting');
  // [A374] Arrived after the bidding began in a room that cannot be watched: wait for a seat.
  const waiting = r.status === 'auctioning' && !!r.you_wait;
  $('#roomAuction').classList.toggle('hide', r.status !== 'auctioning' || waiting);
  $('#roomWaitSeat').classList.toggle('hide', !waiting);
  $('#roomResult').classList.toggle('hide', r.status !== 'complete');
  $('#roomFailed').classList.toggle('hide', r.status !== 'failed');

  if (r.status !== 'drafting') roomTurnAlert(false);
  if (r.status === 'lobby') renderRoomLobby(r);
  else if (r.status === 'drafting') renderRoomDraft(r);
  else if (waiting) renderRoomWaitSeat(r);
  else if (r.status === 'auctioning'){
    renderRoomAuction(r);
    if (typeof renderSeatBar === 'function') renderSeatBar();
  }
  else if (r.status === 'failed') renderRoomFailed(r);
  else renderRoomResult(r);
}

function renderRoomFailed(r){
  // [A233] Polling carries on, as it does for a finished room: anyone seated may press
  // Play again, and every other seat learns of the fresh lobby from its next poll. It
  // used to stop here, when a stranded room was a dead end with nothing left to learn.
  $('#roomFailedCode').textContent = r.code;
  $('#roomFailedReason').textContent = r.failure_reason || '';
  // [A345] a watcher has no seat to play again with; the host running the room does
  const again = document.querySelector('#roomFailed [onclick^="roomPlayAgain"]');
  if (again) again.classList.toggle('hide', roomIsWatching() && MY_PID !== r.host_id);
}

function renderRoomLobby(r){
  const auction = r.game !== 'draft';
  $('#lobbyCode').textContent = r.code;
  $('#lobbySeats').textContent = `${r.players.length} of ${r.seats} seats`;
  const chips = !auction
    ? [r.format.charAt(0).toUpperCase() + r.format.slice(1), `${r.timer_seconds}s a pick`, r.draft_mode === 'memory' ? 'Memory draft' : 'Stat draft']
    : r.game === 'mini'
      // [A301] the real retained squads and purses; no ratings, legends or trades
      ? ['IPL 2027 mini auction', 'Real retained squads & purses', 'No ratings shown',
         `${ruleOf(r, 'lot_seconds')}s a lot · a bid leaves ${ruleOf(r, 'bid_window')}s`]
      : [r.game === 'mega' ? 'Mega auction · retentions & RTM' : 'Auction · league',
         `${ruleOf(r, 'lot_seconds')}s a lot · a bid leaves ${ruleOf(r, 'bid_window')}s`,
         `₹${ruleOf(r, 'purse') / 100} crore each`];
  if (auction && r.game !== 'mini' && (ruleOf(r, 'squad_size') !== 18 || ruleOf(r, 'overseas_cap') !== 6))
    chips.push(`Squads of ${ruleOf(r, 'squad_size')} · ${ruleOf(r, 'overseas_cap')} overseas`);
  if (auction && r.game !== 'mini'){                       // [A335]
    const opt = k => (r.house_rule_options || []).find(o => o.key === k);
    if (ruleOf(r, 'era')) chips.push(`Players from ${ruleText(opt('era'), ruleOf(r, 'era'))}`);
    if (ruleOf(r, 'rival') !== 100) chips.push(`${ruleText(opt('rival'), ruleOf(r, 'rival'))} rival bidding`);
  }
  if (r.is_open != null) chips.push(r.is_open ? 'Open room' : 'Private room');
  if (r.pro) chips.push('★ Pro room');
  if (Object.keys(r.house_rules || {}).length) chips.push('★ House rules');
  if (auction && r.game !== 'mini') chips.push(r.perks ? 'Pass perks on' : 'Pass perks off');
  $('#lobbyChips').innerHTML = chips.map(c => `<span class="dr-chip">${esc(c)}</span>`).join('');
  // [A363] A mega or Pro mini room opens into its untimed pre-auction stage first.
  const preStage = r.game === 'mega' || (r.game === 'mini' && r.pro && ruleOf(r, 'premoves') !== 0);
  $('#lobbyStartBtn').textContent = !auction ? 'Start draft'
    : r.game === 'mega' ? 'Open retentions' : preStage ? 'Open trades & retentions' : 'Start auction';
  $('#lobbyFranchiseWrap').classList.toggle('hide', !auction);
  if (auction) renderLobbyFranchises(r);
  renderLobbyPro(r);
  renderLobbyWatch(r);
  $('#lobbyRulesWrap').classList.toggle('hide', !auction || (!r.pro && MY_PID !== r.host_id));
  if (auction) renderLobbyRules(r);
  $('#lobbyAccelWrap').classList.toggle('hide', !(auction && r.accel_sets && r.accel_sets.length));
  if (auction) renderLobbyAccel(r);                                                // [A370]
  const extras = auction && r.game !== 'mini';     // [A301] no trades or legends in a mini
  $('#lobbyTradesWrap').classList.toggle('hide', !extras);
  if (extras) renderLobbyTrades(r);
  $('#lobbyPerksWrap').classList.toggle('hide', !extras);
  if (extras) renderLobbyPerks(r);
  $('#lobbyLegendsWrap').classList.toggle('hide', !extras);
  if (extras) renderLobbyLegends(r);
  const mine = r.players.find(p => p.player_id === MY_PID);
  $('#lobbyKitWrap').classList.toggle('hide', auction || !mine || !mine.kit);
  if (!auction && mine && mine.kit) $('#lobbyKit').innerHTML = roomKitStrip(mine);
  const amHost = MY_PID === r.host_id;

  const open = Math.max(0, r.seats - r.players.length);
  $('#lobbyFill').textContent = open
    ? `${open} open · ${auction ? 'computer teams take the rest' : 'historical sides fill the rest'} at the start`
    : 'room full';
  const seats = r.players.map(p => {
    const isHost = p.player_id === r.host_id;
    // Only the host sees this, and never against their own seat -- rooms.kick_player
    // refuses both cases too, this just keeps the button from ever being offered.
    const kickBtn = (amHost && !isHost && !p.is_cpu)
      ? `<span class="lb-seat-acts"><button class="act minor lb-kick" onclick="handRoomHost('${p.player_id}', this)"
           title="Make ${esc(p.name)} the host">Make host</button><button class="act minor lb-kick"
           onclick="kickRoomPlayer('${p.player_id}', this)">Kick</button></span>` : '';
    // The team name only where it says something the player's own name does not.
    const team = p.kit && p.kit.name !== p.name ? esc(p.kit.name) : '';
    const tags = [isHost ? '<b class="lb-tag host">Host</b>' : '',
                  p.player_id === MY_PID ? '<b class="lb-tag you">You</b>' : '',
                  p.ready && !isHost ? '<b class="lb-tag ready">Ready</b>' : ''].join('');
    const t = p.kit ? kitStyle(p.kit) : '';
    return `<div class="lb-seat${p.player_id === MY_PID ? ' me' : ''}${p.online ? ' online' : ''}"
        data-pid="${esc(p.player_id)}"${t ? ` style="${t}"` : ''}>
        <span class="lb-mark">${roomSeatMark(p) || sideBadge({short: p.name})}<i class="lb-dot"
          title="${p.online ? 'Here now' : 'Not here right now'}"></i></span>
        <span class="lb-who"><span class="lb-name"><b>${esc(p.name)}</b>${tags}</span>
          ${team || p.franchise ? `<em>${p.franchise ? chip(p.franchise) + ' ' : ''}${team}</em>` : ''}</span>
        ${kickBtn}
      </div>`;
  });
  // A ten-seat room with one person in it would be nine identical empty cards; three say
  // "there is room" and a count says how much.
  const shown = Math.min(open, 3);
  for (let i = 0; i < shown; i++){
    seats.push(`<div class="lb-seat empty"><span class="lb-mark"><i></i></span>
      <span class="lb-who"><b>Open seat</b><em>waiting for a player</em></span></div>`);
  }
  if (open > shown) seats.push(`<div class="lb-seat empty more"><span class="lb-who"><b>+${open - shown}</b>
    <em>more open seat${open - shown === 1 ? '' : 's'}</em></span></div>`);
  // [A345] A host running the room without playing holds no seat but is still in it.
  if (r.host_watching) seats.unshift(`<div class="lb-seat watching${amHost ? ' me' : ''}">
      <span class="lb-mark">${sideBadge({short: r.host_name})}</span>
      <span class="lb-who"><span class="lb-name"><b>${esc(r.host_name)}</b><b class="lb-tag host">Host</b>${
        amHost ? '<b class="lb-tag you">You</b>' : ''}</span><em>hosting without playing</em></span></div>`);
  $('#lobbyPlayers').innerHTML = seats.join('');
  // [A361] How many of the other people are ready, for the host to see at a glance.
  const others = r.players.filter(p => !p.is_cpu && p.player_id !== r.host_id);
  if (others.length){
    const ready = others.filter(p => p.ready).length;
    $('#lobbyFill').textContent += ` · ${ready} of ${others.length} ready`;
  }
  renderLobbySchedule(r);
  const me = r.players.find(p => p.player_id === MY_PID);
  const readyBtn = $('#lobbyReadyBtn');
  readyBtn.classList.toggle('hide', !me || amHost);
  if (me && !amHost){
    readyBtn.textContent = me.ready ? '✓ Ready' : "I'm ready";
    readyBtn.classList.toggle('lead', !me.ready);
    readyBtn.classList.toggle('on', !!me.ready);
  }
  $('#lobbyStartBtn').classList.toggle('hide', !amHost);
  $('#lobbyWaitNote').classList.toggle('hide', amHost);
  $('#lobbyWaitNote').textContent = roomIsWatching()
    ? "You're watching. The auction starts when the host is ready." : 'Waiting for the host to start.';
}

// --- team kits [A151] ------------------------------------------------------------------------
//
// Each drafted side in a draft room wears a kit -- chosen, or a distinct default the server
// hands out -- and everyone sees everyone's. Auction and filler seats are franchises and
// show their crest instead.

function roomSeatMark(p){
  if (p.crest) return crestImg(p.crest, 'row-crest');
  if (p.kit) return kitBadge(p.kit, 'kit-badge-row');
  return '';
}

// Editable until the host starts the matches; the server refuses after that (kits lock so
// a side cannot change its name partway through a tournament it is on the scoreboard of).
function roomKitStrip(me){
  const locked = ROOM_MATCH_DATA && !ROOM_MATCH_DATA.awaiting_start;
  return kitStripHtml(me.kit, 'Your team', locked ? null : 'editRoomKit()');
}

function editRoomKit(){
  const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
  if (!me) return;
  openKitEditor({
    kit: me.kit, title: 'Your team kit',
    note: 'Everyone in this room sees it. It locks when the matches start.',
    onSave: async (k) => {
      const myGen = ++ROOM_GEN;
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/kit`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, ...k})});
      // Kept as your own kit too, so the next room (and solo) start with it.
      saveMyKit(k).catch(() => {});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
      if (ROOM_MATCH_DATA && ROOM_MATCH_DATA.awaiting_start) renderRoomStartReview(ROOM_MATCH_DATA);
    },
  });
}

// --- auction rooms [A139] --------------------------------------------------------------------

function renderLobbyFranchises(r){
  const held = {};
  r.players.forEach(p => { if (p.franchise) held[p.franchise] = p; });
  $('#lobbyFranchises').innerHTML = FRANCHISES.map(([s, name]) => {
    const owner = held[s];
    const mine = owner && owner.player_id === MY_PID;
    const taken = owner && !mine;
    return franchiseButton(s, name,
      `${taken || roomIsWatching() ? 'disabled' : ''} onclick="chooseRoomFranchise('${s}', this)" title="${name}"`,
      `<span class="auc-fr-owner">${owner ? esc(owner.name) : ''}</span>`)
      .replace('class="auc-fr ', `class="auc-fr${mine ? ' sel' : ''}${taken ? ' taken' : ''} `);
  }).join('');
  $('#lobbyFranchiseRandom').classList.toggle('hide', MY_PID !== r.host_id);
}

// The host may hand every person a random franchise in one go, and reroll it; nobody has
// to, and anyone can still choose their own afterwards.
async function randomiseRoomFranchises(ctrl){
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/franchise/random`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// [A174] The host switches the trade window on or off until the auction starts; everyone
// else sees what was chosen, because it changes how the auction should be played.
function renderLobbyTrades(r){
  const host = MY_PID === r.host_id;
  const note = r.trades
    ? `On: after the fill round, the people here can swap players one for one, ${tradesEach(r)} trade${tradesEach(r) === 1 ? '' : 's'} each.`
    : 'Off: squads go straight from the fill round to picking twelves.';
  $('#lobbyTrades').innerHTML = host
    ? `<div class="room-choices">
         <button class="room-choice${r.trades ? ' sel' : ''}" onclick="setRoomTrades(true, this)">Trades on</button>
         <button class="room-choice${r.trades ? '' : ' sel'}" onclick="setRoomTrades(false, this)">Trades off</button>
       </div><div class="note" style="margin-top:6px">${note}</div>`
    : `<div class="note"><b>${r.trades ? 'On' : 'Off'}</b> — ${note.split(': ')[1]}</div>`;
}

// [A370] The 2027 mini auction's accelerated auction by nomination: the host picks the set
// after which it starts (or keeps the re-run of every unsold player). Everyone sees it.
function accelWords(r){
  const set = (r.accel_sets || []).find(x => x.code === r.accel_after);
  return set
    ? `After ${esc(set.label)}, no set is called in turn: each of you names up to 15 players, and only the names are auctioned. The host can ask for more names or finish.`
    : 'Off: after the last set, every unsold player comes up once more.';
}
function renderLobbyAccel(r){
  const el = $('#lobbyAccel');
  if (!el || !r.accel_sets || !r.accel_sets.length) return;
  if (MY_PID !== r.host_id){
    el.innerHTML = `<div class="note"><b>${r.accel_after ? 'On' : 'Off'}</b> — ${accelWords(r).replace(/^Off: /, '')}</div>`;
    return;
  }
  if (el.contains(document.activeElement)) return;    // never redraw a select under the cursor
  el.innerHTML = `<label class="accel-pick">Start it after
      <select onchange="setRoomAccel(this.value || null, this)">
        <option value=""${r.accel_after ? '' : ' selected'}>Off · the unsold again</option>
        ${r.accel_sets.map((x, i) => `<option value="${esc(x.code)}"${x.code === r.accel_after ? ' selected' : ''}>Set ${i + 1} · ${esc(x.label)} (${x.players})</option>`).join('')}
      </select></label>
    <div class="note" style="margin-top:6px">${accelWords(r)}</div>`;
}
async function setRoomAccel(set, ctrl){
  if (!ROOM || (ROOM.accel_after || null) === set) return;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/auction/accel`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, set})});
      if (ctrl) ctrl.blur();          // the lobby is not redrawn under a focused select
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); if (ctrl) ctrl.blur(); renderRoom(); }
  });
}
window.roomAccelInfo = () => ROOM ? {after: ROOM.accel_after, sets: ROOM.accel_sets || []} : {};
window.roomNomineesUrl = () =>
  `/api/rooms/${ROOM_CODE}/auction/nominees?player_id=${encodeURIComponent(MY_PID || '')}`;

async function setRoomTrades(on, ctrl){
  if (!ROOM || ROOM.trades === on) return;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/trades`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, on})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// [A331] House rules. The server sends the rules that differ from the standard ones
// (`house_rules`) and, in the lobby, every rule a host may change with its choices and its
// standard value (`house_rule_options`). A rule not changed reads as its standard value.
function ruleOf(r, key){
  const set = (r.house_rules || {})[key];
  if (set != null) return set;
  const opt = (r.house_rule_options || []).find(o => o.key === key);
  return opt ? opt.default : null;      // the options come with every lobby state
}
function tradesEach(r){
  const set = (r.house_rules || {}).trades;
  return set != null ? set : (r.pro ? 3 : 2);
}
function ruleText(o, v){
  const i = (o.choices || []).indexOf(v);                 // [A335] era, rival bidding
  if (o.labels && o.labels.length && i >= 0) return o.labels[i];
  if (o.unit === 'lakh') return `₹${v / 100} cr`;        // [A334] the purse
  return o.unit ? `${v}${o.unit}` : String(v);
}
// [A334] Purse, squad and overseas go together: only measured combinations are offered.
// The server lists them (`house_economies`); an option that would make an unlisted
// combination with the other two as they stand is shown but disabled.
// [A335] The era goes with them: it is offered with the standard economy only.
const ECONOMY_KEYS = ['purse', 'squad_size', 'overseas_cap', 'era', 'rival', 'marquee'];
function economyOffered(r, key, value){
  const list = r.house_economies || [];
  if (!list.length || !ECONOMY_KEYS.includes(key)) return true;
  const want = ECONOMY_KEYS.map(k => k === key ? value : ruleOf(r, k));
  return list.some(e => want.every((w, i) => e[i] === w));
}
function renderLobbyRules(r){
  const el = $('#lobbyRules');
  if (!el) return;
  const host = MY_PID === r.host_id;
  const opts = r.house_rule_options || [];
  const changed = r.house_rules || {};
  if (!r.pro){
    el.innerHTML = !host ? ''
      : roomHasPass() ? '<div class="note">Make this a Pro room to change the lot clock, '
      + 'time to answer a bid, trades, and in a mega auction retentions and Right to Match cards.</div>'
      : `<div class="pass-teaser"><span><b>House rules.</b> In a Pro room you set the clocks, trades,
          retentions, purse, squad size and more.</span>
          <button class="act minor" onclick="passPromo('room-rules')">★ What a pass adds</button></div>`;
    return;
  }
  if (!host){
    const rows = opts.filter(o => o.key in changed)
      .map(o => `<li>${esc(o.label)}: <b>${esc(ruleText(o, changed[o.key]))}</b> <em>(usually ${esc(ruleText(o, o.default))})</em></li>`);
    el.innerHTML = rows.length ? `<ul class="hr-list">${rows.join('')}</ul>`
      : '<div class="note">Standard rules.</div>';
    return;
  }
  el.innerHTML = `<div class="hr-grid">${opts.map(o => `
      <label class="hr-rule"><span>${esc(o.label)}</span>
        <select class="room-input hr-select" data-rule="${esc(o.key)}" onchange="setHouseRules(this)">
          ${o.choices.map(c => `<option value="${c}"${c === ruleOf(r, o.key) ? ' selected' : ''}${economyOffered(r, o.key, c) ? '' : ' disabled'}>${esc(ruleText(o, c))}${c === o.default && ruleText(o, c) !== 'Standard' ? ' (standard)' : ''}${economyOffered(r, o.key, c) ? '' : ' — not with these'}</option>`).join('')}
        </select></label>`).join('')}</div>
    <div class="note" style="margin-top:6px">Shown to everyone in the room, and locked when the auction starts. Purse, squad size and overseas places come only in combinations tested to leave every team a legal squad, and an era, rival bidding or a changed marquee only with the standard ones.${opts.some(o => o.key === 'trades') && !r.trades ? ' Trades per team only counts with the trade window on.' : ''}</div>`;
}
async function setHouseRules(ctrl){
  if (!ROOM) return;
  const rules = {};
  document.querySelectorAll('#lobbyRules .hr-select').forEach(s => { rules[s.dataset.rule] = Number(s.value); });
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/rules`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, rules})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); renderRoom(); }
  });
}

// [A311] A Pro room: the host turns it on with their pass, and everybody in the room gets it.
// What it gives depends on the game: a second legend and a third trade only mean anything in
// an auction room, Run it back in every room.
function proPerksText(r){
  const auction = r.game !== 'draft' && r.game !== 'mini';
  return (auction ? 'a second legend each, three trades instead of two, and ' : '')
    + 'Run it back: a fresh tournament with the same squads once this one ends';
}
function renderLobbyPro(r){
  const host = MY_PID === r.host_id;
  const pass = typeof ME !== 'undefined' && ME && ME.premium;
  const el = $('#lobbyPro');
  if (!el) return;
  if (!host){
    el.innerHTML = `<div class="note"><b>${r.pro ? 'On' : 'Off'}</b>${r.pro ? ' — everyone here gets ' + proPerksText(r) + '.' : ''}</div>`;
    return;
  }
  el.innerHTML = pass || r.pro
    ? `<div class="room-choices">
         <button class="room-choice${r.pro ? ' sel' : ''}" onclick="setRoomPro(true, this)">Pro on</button>
         <button class="room-choice${r.pro ? '' : ' sel'}" onclick="setRoomPro(false, this)">Pro off</button>
       </div><div class="note" style="margin-top:6px">Everyone here gets ${proPerksText(r)}.</div>`
    : `<div class="pass-teaser"><span><b>Make this a Pro room.</b> With your pass, everyone here gets
         ${proPerksText(r)}.</span>
         <button class="act minor" onclick="passPromo('room-pro')">★ What a pass adds</button></div>`;
}
async function setRoomPro(on, ctrl){
  if (!ROOM || !!ROOM.pro === on) return;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/pro`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, on})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// [A312] Pass perks: pass holders bring one extra legend, and legends from careers played
// with pass boosts may come in. On by default; the host may turn them off, and every legend
// they let in is marked for everyone to see.
function renderLobbyPerks(r){
  const host = MY_PID === r.host_id;
  const what = 'pass holders bring one extra legend, and legends from boosted careers may come in. Each is marked ★ below.';
  $('#lobbyPerks').innerHTML = host
    ? `<div class="room-choices">
         <button class="room-choice${r.perks ? ' sel' : ''}" onclick="setRoomPerks(true, this)">Perks on</button>
         <button class="room-choice${r.perks ? '' : ' sel'}" onclick="setRoomPerks(false, this)">Perks off</button>
       </div><div class="note" style="margin-top:6px">${r.perks ? 'On: ' + what : 'Off: every seat brings the same number of legends, and no boosted career\'s legend.'}</div>`
    : `<div class="note"><b>${r.perks ? 'On' : 'Off'}</b>${r.perks ? ' — ' + what : ' — every seat brings the same.'}</div>`;
}
async function setRoomPerks(on, ctrl){
  if (!ROOM || !!ROOM.perks === on) return;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/perks`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, on})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// [A215] Career legends. The host switches them on or off; once on, each person may bring
// one saved career's best season. The server reads the career from YOUR Hall of Fame by
// your sign-in, so the page only names which one.
let ROOM_HALL = null;          // your saved careers, fetched once when you need them

// [A234] Your legends, most valuable first: the runs a match each adds to a twelve, worked out
// by the server from the numbers the engine plays, not the 70-99 number on his card. Equal
// values keep the Hall of Fame's own order.
function legendsByValue(hall){
  return hall.filter(c => c.legend)
    .sort((a, b) => (b.legend_value ?? -Infinity) - (a.legend_value ?? -Infinity));
}
// [A272] Extra legend seasons a career carries by request, one entry each. They are listed
// after the cut, always: they were asked for by name, so a limit must never hide them.
function legendExtras(hall){
  return hall.flatMap(c => (c.extras || []).map(x => ({...x, legend: true, extra: true})))
    .sort((a, b) => (b.legend_value ?? -Infinity) - (a.legend_value ?? -Infinity));
}
// [A254, A269] Grouped by the role the legend's season was played in (A238), each group most
// valuable first. The groups are the server's (`legend_group`: batters, wicketkeeper-batters,
// all-rounders -- full-time bowlers among them --, spinners, fast bowlers) in its order
// (`legend_group_order`), so the page holds no second copy of which role goes where. Some
// accounts have the picker cut to their best few legends IN EACH GROUP (`ME.legend_limit`,
// set per account on the server; null lists them all), so a long Hall of Fame is a short
// list to scroll. The legend you have already brought stays listed even if it has since
// fallen outside them, so the box never shows "No legend" over one you brought.
function legendRole(c){ return c.legend_group || (c.card && c.card.legend && c.card.legend.role_label) || c.role_label || 'Other'; }
// [A269] The legend you brought, among your hall: by its career key, which the room sends your
// own seat. Several saved careers can share a name, year and rating, and matching on those
// marked them all, so the box showed whichever came last. A room from before the key falls
// back to that match.
function legendIsMine(c, mine){
  if (!mine) return false;
  if (mine.career) return mine.career === c.key;
  const l = c.card.legend || {};
  return mine.name === c.name && mine.year === l.year && mine.rating === l.rating;
}
function legendChoices(hall, mine, limit){
  const same = c => legendIsMine(c, mine);
  const groups = [];
  const group = c => {
    let g = groups.find(g => g.role === legendRole(c));
    if (!g) groups.push(g = {role: legendRole(c), order: c.legend_group_order ?? 99, all: [], extra: []});
    return g;
  };
  for (const c of legendsByValue(hall)) group(c).all.push(c);
  for (const c of legendExtras(hall)) group(c).extra.push(c);
  groups.sort((a, b) => a.order - b.order);    // stable: without an order, best group first
  return groups.map(g => ({role: g.role, total: g.all.length, items: (limit == null ? g.all
    : g.all.slice(0, limit).concat(g.all.slice(limit).filter(same).slice(0, 1))).concat(g.extra)}));
}
// [A269] What a legend adds, in runs a match. An all-rounder's batting and bowling are shown
// apart, since a twelve may need one more than the other.
function legendValueText(c){
  if (c.legend_value == null) return '';
  const f = v => `${v >= 0 ? '+' : ''}${v.toFixed(1)}`;
  if (c.legend_group === 'All-rounders' && c.legend_bat != null)
    return ` · bat ${f(c.legend_bat)} · bowl ${c.legend_bowl == null ? '—' : f(c.legend_bowl)} = ${f(c.legend_value)} runs a match`;
  return ` · ${f(c.legend_value)} runs a match`;
}
// --- end legendsByValue

function renderLobbyLegends(r){
  const host = MY_PID === r.host_id;
  const on = !!r.legends_on;
  const toggle = host
    ? `<div class="room-choices">
         <button class="room-choice${on ? ' sel' : ''}" onclick="setRoomLegends(true, this)">Legends on</button>
         <button class="room-choice${on ? '' : ' sel'}" onclick="setRoomLegends(false, this)">Legends off</button>
       </div>`
    : `<div class="note"><b>${on ? 'On' : 'Off'}</b></div>`;
  if (!on){
    $('#lobbyLegends').innerHTML = toggle + `<div class="note" style="margin-top:6px">Off: every squad is bought at the auction.</div>`;
    return;
  }
  const chosen = r.players.filter(p => !p.is_cpu).flatMap(p =>
    seatLegends(r, p.player_id).map(l =>
      `<div class="lg-row"><span class="lg-rating">${l.rating}</span><b>${esc(l.name)}</b>
      <i>${esc(l.role_label)} · ${l.year} · brought by ${esc(p.name)}${l.boosted ? ' · ★ boosted career' : l.perk ? ' · ★ pass perk' : ''}</i></div>`)).join('');
  const mine = seatLegends(r, MY_PID), slots = legendSlots(r);
  const picker = slot => `<div class="lg-pick"><select id="lobbyLegendPick${slot}" class="room-input">
         <option value="">${['No legend', 'No second legend', 'No third legend'][slot]}${slot >= 1 + (r.pro ? 1 : 0) ? ' (★ pass perk)' : ''}</option>
         ${legendChoices(ROOM_HALL, mine[slot], ME.legend_limit).map(g => `<optgroup label="${esc(g.role)}">${g.items.map(c => { const l = c.card.legend || {};
           // [A225] a legend is a season, so the season is what is named
           return `<option value="${c.key}"${legendIsMine(c, mine[slot]) ? ' selected' : ''}>
           ${esc(c.name)} · ${l.year} · ${l.rating}${legendValueText(c)}${c.extra ? ' · extra' : ''}</option>`; }).join('')}</optgroup>`).join('')}
       </select><button class="act" onclick="chooseRoomLegend(this, ${slot})">Bring him</button></div>`;
  // [A311] one picker per legend you may bring; the next appears once the one before is chosen
  const pickers = () => Array.from({length: Math.min(slots, mine.length + 1)}, (_, i) => picker(i)).join('');
  const mineHtml = roomIsWatching() ? ''                      // [A345] no seat, no legend
    : !ME || !ME.account_id
    ? `<div class="note">Sign in to bring one of your saved careers. <button class="act" onclick="openAuthModal('login')">Sign in</button></div>`
    : ROOM_HALL === null ? '<div class="note">Loading your Hall of Fame…</div>'
    : !ROOM_HALL.length ? '<div class="note">You have no saved careers yet. Finish one in <a href="/career">Build a Career</a>.</div>'
    : `${pickers()}
       ${ROOM_HALL.some(c => !c.legend && c.card && c.card.legend) ? `<div class="note" style="margin-top:4px">Careers built before skills can't be brought into a room; they stay in your Hall of Fame.</div>` : ''}
       ${ME.legend_limit != null && legendChoices(ROOM_HALL, null, null).some(g => g.total > ME.legend_limit) ? `<div class="note" style="margin-top:4px">Your best ${ME.legend_limit === 1 ? 'legend' : ME.legend_limit} in each role, by runs a match, of ${legendsByValue(ROOM_HALL).length} legends.</div>` : ''}`;
  $('#lobbyLegends').innerHTML = toggle + `<div class="note" style="margin-top:6px">On: each person may bring ${r.pro ? 'two' : 'one'}
    saved career${r.pro ? 's\'' : '\'s'} best season${r.pro ? 's' : ''}, carded like ${r.pro ? 'real ones' : 'a real one'}. Each joins your squad free, takes one of the eighteen places and counts toward
    the overseas limit.</div>${chosen ? `<div class="lg-list">${chosen}</div>` : ''}${mineHtml}`;
  if (ME && ME.account_id && ROOM_HALL === null){
    ROOM_HALL = [];
    api('/api/career/hall').then(h => { ROOM_HALL = h; if (ROOM) renderLobbyLegends(ROOM); })
      .catch(() => { ROOM_HALL = []; });
  }
}
document.addEventListener('signedin', () => { ROOM_HALL = null; if (ROOM && ROOM.status === 'lobby') renderRoom(); });

async function setRoomLegends(on, ctrl){
  if (!ROOM || !!ROOM.legends_on === on) return;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/legends`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, on})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// [A311] A seat's legends in order, and how many it may bring.
function seatLegends(r, pid){
  const first = (r.legends || {})[pid];
  return first ? [first, ...(((r.more_legends || {})[pid]) || [])] : [];
}
function legendSlots(r){
  const pass = typeof ME !== 'undefined' && ME && ME.premium;
  return 1 + (r.pro ? 1 : 0) + (r.perks && pass ? 1 : 0);
}

async function chooseRoomLegend(ctrl, slot = 0){
  const career = $('#lobbyLegendPick' + slot).value || null;
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/legend`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, career, slot})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

async function chooseRoomFranchise(short, ctrl){
  await busyClick(ctrl, null, async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/franchise`, {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: MY_PID, short})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// auction.js draws the floor; this only feeds it. An exchange that is still animating is
// never cut off by the next update -- but updates are COALESCED rather than queued [A146].
// Each exchange takes ~2s to play and polls arrive every second, so a queue of them fell
// further behind the real room with every opponent bid: the floor showed a price seconds
// old, a bid against it came back "outbid", and the room looked frozen. Now only the
// newest view waits; when the current animation ends it plays straight to that one, the
// bids in between compressed into the same couple of seconds.
let AUCTION_NEXT = null, AUCTION_DRAIN = null;
let AUCTION_SEEN = 0;
function queueAuctionView(view){
  AUCTION_NEXT = view;
  if (!AUCTION_DRAIN){
    AUCTION_DRAIN = (async () => {
      try {
        while (AUCTION_NEXT){
          const v = AUCTION_NEXT;
          AUCTION_NEXT = null;
          try { await apply(v, !!A); } catch(e){ slip(e.message); }
        }
      } finally { AUCTION_DRAIN = null; }
    })();
  }
  return AUCTION_DRAIN;
}
function renderRoomAuction(r){
  if (!r.auction || r.version <= AUCTION_SEEN) return;
  AUCTION_SEEN = r.version;
  queueAuctionView(r.auction);
}

// Only these are retried: each names its lot, so a repeat can never land on another one.
// [A174] The trade moves are safe to repeat too: the server treats a repeat as already done.
// [A241] And a Right to Match answer, which names its lot, round and question.
// [A249] And the host's pause: a repeat of either way is a no-op on the server.
// [A350] And a retention before a mini auction: the same choice again is ignored.
// [A363] And the host's lock (it names the stage) and start of the bidding: once done, a
// repeat is refused. NOT a retention before a mini auction any more: it can now be changed,
// so a delayed copy of an older one could overwrite a newer one.
// [A370] And the host's accelerated-auction calls, each a no-op when repeated. NOT a
// nomination: it carries the whole list, so a delayed older copy could overwrite a newer one.
const AUCTION_RETRYABLE = new Set(['bid', 'limit', 'pass', 'rtm', 'offer', 'answer', 'withdraw',
                                   'ready', 'pause', 'speed', 'lock', 'bid-start',
                                   'accel', 'accel-open', 'accel-finish']);

// The two hooks auction.js calls in room mode.
window.roomAuctionPost = async (path, body) => {
  const myGen = ++ROOM_GEN;
  let room;
  try {
    room = await roomPost(`/api/rooms/${ROOM_CODE}/auction/${path}`, body,
                          AUCTION_RETRYABLE.has(path));
  } catch(e){
    // A refusal carries the room as it now is: draw it before the message shows, so
    // "outbid" arrives with the new price already on the floor.
    if (e.room && myGen === ROOM_GEN){
      AUCTION_SEEN = Math.max(AUCTION_SEEN, e.room.version);
      if (e.room.status === 'auctioning' && e.room.auction) await queueAuctionView(e.room.auction);
      else renderRoom();
    }
    throw e;
  }
  if (myGen !== ROOM_GEN) return null;
  AUCTION_SEEN = Math.max(AUCTION_SEEN, room.version);
  if (room.status !== 'auctioning'){ renderRoom(); return null; }
  // Through the same queue as a poll's update, so your own exchange never plays over the
  // top of one still animating. Returns null: the queue has already drawn it.
  await queueAuctionView(room.auction);
  return null;
};
window.roomAuctionSetsUrl = () => `/api/rooms/${ROOM_CODE}/auction/sets`;   // [A172]
window.roomAuctionSquadUrl = team => `/api/rooms/${ROOM_CODE}/auction/squad?`
  + new URLSearchParams({team});                                              // [A345]
window.roomAuctionReportUrl = () => `/api/rooms/${ROOM_CODE}/auction/report?`    // [A232]
  + new URLSearchParams({player_id: MY_PID});
window.roomTradeCheckUrl = (to, give, get) => `/api/rooms/${ROOM_CODE}/auction/trade-check?`
  + new URLSearchParams({player_id: MY_PID, to, give, get});                  // [A174]
window.roomIsHost = () => !!(ROOM && MY_PID && ROOM.host_id === MY_PID);   // [A171]
// [A363] What the pre-auction bar needs from the room: the schedule, the franchises a
// computer team holds (a late arrival may switch to one), and the people the host may remove.
window.roomPreInfo = () => {
  if (!ROOM) return null;
  const when = ROOM.scheduled_at ? roomCountdownText(ROOM.scheduled_at) : null;
  return {
    scheduled: ROOM.scheduled_at ? (when ? `Scheduled ${roomWhen(ROOM.scheduled_at)} · in ${when}`
                                         : `Scheduled ${roomWhen(ROOM.scheduled_at)}`) : '',
    cpuFranchises: ROOM.players.filter(p => p.is_cpu && p.franchise).map(p => p.franchise),
    people: ROOM.players.filter(p => !p.is_cpu && p.player_id !== ROOM.host_id)
                        .map(p => ({id: p.player_id, name: p.name, franchise: p.franchise})),
    mine: (ROOM.players.find(p => p.player_id === MY_PID) || {}).franchise || null,
  };
};
window.roomPreSwitch = async short => {
  const room = await roomApi(`/api/rooms/${ROOM_CODE}/franchise`, {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({player_id: MY_PID, short})});
  applyRoom(room); renderRoom();
};
window.roomPreKick = async target => {
  const room = await roomApi(`/api/rooms/${ROOM_CODE}/kick`, {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({player_id: MY_PID, target_id: target})});
  applyRoom(room); renderRoom();
};
window.roomAuctionDeadline = () => (ROOM ? ROOM.turn_started_at - serverClock() : 0);

async function kickRoomPlayer(targetId, ctrl){
  await busyClick(ctrl, 'Kicking…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/kick`, {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({player_id: MY_PID, target_id: targetId})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

let LAST_ROOM_DEAL_FS = null;   // fs_id last shown in the room's deal card -- shared by
                                 // both branches below since they write the same elements

function showRoomDeal(deal, fallbackText){
  if (deal){
    if (deal.fs_id !== LAST_ROOM_DEAL_FS){
      LAST_ROOM_DEAL_FS = deal.fs_id;
      rollDeal($('#roomDealYear'), $('#roomDealTeam'), deal.season_year, deal.franchise, deal.crest);
    }
  } else {
    LAST_ROOM_DEAL_FS = null;
    clearTimeout(ROLL_TIMERS.get($('#roomDealTeam')));
    $('#roomDealYear').textContent = '';
    $('#roomDealTeam').textContent = fallbackText;
  }
}

// Renders the countdown from ROOM_TIMER_BASE, which holds the server's own turn-start
// time and our measured offset from its clock -- so this is a straight computation of
// "how much of the turn is left", not a local decrement that drifts. Called once a
// second by ROOM_TIMER_TICK, and once more immediately whenever a fresh poll lands (via
// renderRoomDraft) so a correction is never left waiting up to a second to appear.
function tickRoomTimer(){
  if (!ROOM_TIMER_BASE) return;
  const {startedAt, max} = ROOM_TIMER_BASE;
  // Nothing here depends on when any response arrived, which is the whole point: flight
  // time varies from poll to poll and used to be absorbed silently into the reading.
  const remaining = Math.max(0, Math.round(max - (serverClock() - startedAt)));
  const urgent = remaining > 0 && remaining <= 5;
  const pct = max > 0 ? Math.max(0, Math.min(100, remaining / max * 100)) : 0;
  // Two copies of one clock: the column's tally, and the phone's turn bar (A233).
  for (const [numId, barId] of [['#roomTimer', '#roomTimerBar'],
                                ['#roomTurnClock', '#roomTurnClockBar']]){
    const n = $(numId);
    if (n){ n.textContent = remaining; n.classList.toggle('urgent', urgent); }
    const bar = $(barId);
    if (bar){
      bar.style.width = pct + '%';
      bar.parentElement.classList.toggle('urgent', urgent);
    }
  }
}

function renderRoomDraft(r){
  const me = r.players.find(p => p.player_id === MY_PID);
  const active = r.players.find(p => p.player_id === r.active_player_id);
  const amActive = !!me && r.active_player_id === MY_PID;
  // A selection outlives its deal if the turn ends under it (the clock's auto-pick), and
  // its index would then name somebody in the NEXT deal -- a player never chosen. Dropped,
  // and the phone picker closed with it, the moment it stops being this deal's.
  if (ROOM_PENDING && (!amActive || !me.deal || me.picks_made !== ROOM_PENDING.at)){
    ROOM_PENDING = null;
    closeSlotSheet();
  }
  $('#roomRoundNow').textContent = `round ${r.round + 1}/${r.rounds_total}`;
  renderRoomTurnBar(r, me, active, amActive);
  renderRoomNeeds(me);
  renderRoomSoundBtn();
  roomTurnAlert(amActive);
  tickRoomTimer();
  $('#roomCodeStamp').textContent = 'room ' + r.code;

  if (amActive){
    // My turn: the deal (with options) is mine, and my own order sheet is what's
    // useful to see while I decide -- unchanged from before the turn-based redesign.
    $('#roomDealLabel').textContent = 'Dealt to you';
    $('#roomDealLabel').classList.add('mine');   // your own turn: the timer carries the urgency
    $('#roomOrderLabel').textContent = 'Batting order';
    showRoomDeal(me.deal, me.done ? 'Your twelve is set' : '—');
    const blocked = (me.deal && me.deal.blocked) || [];
    $('#roomOptionsLabel').textContent = me.deal
      ? `Available (${me.deal.options.length} of ${me.deal.options.length + blocked.length})`
      : 'Available';
    const live = !me.deal ? '' : me.deal.options.map((card, i) => {
      const pending = ROOM_PENDING && ROOM_PENDING.index === i ? ' pending' : '';
      const nmClick = roomDraftMode() === 'stat' ? ` clickable" onclick="showRoomStat(${i})"` : '"';
      return `<div class="entry${pending}">
        <span class="nm${nmClick}>${ICON[card.kind] || ''}${keeperBadge(card)}<span class="flag ${card.overseas ? '' : 'home'}"
          title="${card.overseas ? 'overseas' : 'domestic'}"></span>${card.name}${ratingBadge(card)}</span>
        <span class="picks"><button class="take" onclick="roomTake(${i}, this)">${pending ? 'Choose a row' : 'Take'}</button></span>
        ${skillChips(card)}
      </div>`;
    }).join('');
    // The rest of the squad, greyed with the reason -- A64's own rule, brought to
    // rooms: a keeper already spoken for should still read as a keeper on the roster,
    // not make the deal look thin.
    const dead = blocked.length ? `<div class="roster-head">Unavailable</div>` +
      blocked.map((b, i) => {
        const nmClick = roomDraftMode() === 'stat'
          ? ` clickable" onclick="showRoomBlockedStat(${i})"` : '"';
        return `<div class="entry off">
          <span class="nm${nmClick}>${ICON[b.kind] || ''}${keeperBadge(b)}<span class="flag ${b.overseas ? '' : 'home'}"></span>${b.name}${ratingBadge(b)}</span>
          <span class="why">${b.blocked || ''}</span>
          ${skillChips(b)}
        </div>`;
      }).join('') : '';
    $('#roomOptions').innerHTML = live + dead;

    const open = me.deal ? roomOpenSlots(me) : new Set();
    const rows = me.order.map((got, i) => roomOrderRow(i + 1, got, `${i + 1}`, open));
    rows.push(roomOrderRow(12, me.impact, 'IMP', open, true));
    $('#roomOrderSheet').innerHTML = rows.join('');
    $('#roomViewToggle').classList.add('hide');
  } else {
    // Someone else's turn: their franchise/season is visible, never their options
    // (the server already redacts `options` to [] for anyone but the active seat's
    // own caller). The order-sheet column defaults to their team-so-far, since mine
    // doesn't change while I wait -- but a toggle lets me check my own squad too.
    if (r.active_player_id !== ROOM_VIEW_LAST_ACTIVE){
      ROOM_VIEW_MINE = false;
      ROOM_VIEW_LAST_ACTIVE = r.active_player_id;
    }
    const showMine = ROOM_VIEW_MINE && !!me;
    const shown = showMine ? me : active;

    $('#roomDealLabel').textContent = active ? `${active.name} is picking` : 'Waiting…';
    $('#roomDealLabel').classList.remove('mine');
    $('#roomOptionsLabel').textContent = '';
    $('#roomOrderLabel').textContent = showMine ? 'Your team so far'
      : (active ? `${active.name}'s team so far` : 'Batting order');
    showRoomDeal(active && active.deal, r.status === 'complete' ? 'Draft complete' : '—');
    $('#roomOptions').innerHTML = '<div class="note">'
      + (active ? `${esc(active.name)} is choosing -- options stay hidden until it's their turn to show.`
                : 'Waiting on the rest of the room…') + '</div>';

    const rows = (shown ? shown.order : Array(11).fill(null))
      .map((got, i) => roomOrderRow(i + 1, got, `${i + 1}`, new Set(), false, true));
    rows.push(roomOrderRow(12, shown ? shown.impact : null, 'IMP', new Set(), true, true));
    $('#roomOrderSheet').innerHTML = rows.join('');

    const toggle = $('#roomViewToggle');
    if (active && me && active.player_id !== me.player_id){
      toggle.classList.remove('hide');
      toggle.textContent = showMine ? `View ${active.name}'s squad` : 'View your squad';
    } else {
      toggle.classList.add('hide');
    }
  }

  $('#roomOthers').innerHTML = r.players.filter(p => p.player_id !== MY_PID).map(p => {
    const isActive = p.player_id === r.active_player_id;
    // A filler seat (is_cpu) is never active -- it never takes a turn at all, a real
    // historical franchise-season's own eleven from the moment the room starts drafting
    // (p.name is already that squad's name, p.picks_made already reads 12/12) -- so
    // there's no "waiting"/"done" distinction left to make for one.
    const role = isActive ? 'ACTIVE' : (p.is_cpu ? 'HISTORICAL' : (p.done ? 'DONE' : 'WAITING'));
    return `<div class="line ${p.done ? 'set' : ''} ${isActive ? 'active-turn' : ''}">
      <span class="role">${role}</span>
      <span class="who">${roomSeatMark(p)}${esc(p.name)}</span>
      <span class="club">${isActive && p.deal ? (p.deal.franchise + ' ' + p.deal.season_year) : ''}</span>
      <span class="fig">${p.picks_made}/12</span>
    </div>`;
  }).join('');
}

// [A233] What this seat's twelve has against what it must have -- solo's legality
// panel, brought to rooms. The counts are the dealer's own (`needs`, from the server),
// so this panel cannot disagree with which cards the deal offers.
function roomNeedsItems(me){
  const n = me && me.needs;
  if (!n) return [];
  return [
    {label: 'Wicketkeeper', ok: n.keeper, val: n.keeper ? 'In' : 'Needed', short: 'Keeper',
     shortVal: n.keeper ? '✓' : '✗'},
    {label: 'Bowling options', ok: n.bowling >= n.bowling_needed,
     val: `${Math.min(n.bowling, n.bowling_needed)} of ${n.bowling_needed}`, short: 'Bowling',
     shortVal: `${Math.min(n.bowling, n.bowling_needed)}/${n.bowling_needed}`},
    // Overseas is a cap, not a target: never "missing", only "full".
    {label: 'Overseas', ok: true, full: n.overseas >= n.overseas_cap,
     val: `${n.overseas} of ${n.overseas_cap}` + (n.overseas >= n.overseas_cap ? ' · full' : ''),
     short: 'Overseas', shortVal: `${n.overseas}/${n.overseas_cap}`},
  ];
}

function renderRoomNeeds(me){
  const items = roomNeedsItems(me);
  $('#roomNeedsCount').textContent = me ? `${me.picks_made}/12` : '';
  $('#roomNeeds').innerHTML = items.map(i => `<div class="need ${i.ok ? 'ok' : 'todo'}${i.full ? ' full' : ''}">
      <span>${i.label}</span><b>${i.val}</b></div>`).join('')
    + (me && me.done ? '<div class="need ok"><span>Twelve</span><b>Complete</b></div>' : '');
  $('#roomTurnNeeds').innerHTML = items.map(i =>
    `<span class="${i.ok ? 'ok' : 'todo'}${i.full ? ' full' : ''}">${i.short} <b>${i.shortVal}</b></span>`).join('');
}

function renderRoomTurnBar(r, me, active, amActive){
  const who = $('#roomTurnWho');
  who.textContent = amActive ? 'Your pick'
    : (active ? `${active.name} is picking` : 'Waiting…');
  who.classList.toggle('mine', amActive);
  $('#roomTurnBar').classList.toggle('mine', amActive);
  $('#roomTurnRound').textContent = `Round ${r.round + 1}/${r.rounds_total}`;
}

// The turn bar is held just under the sticky nav, whose height changes as its links
// wrap -- so the offset follows the nav's own size rather than being read once.
(function holdTurnBarUnderNav(){
  const nav = document.querySelector('.topnav');
  if (!nav || !window.ResizeObserver) return;
  new ResizeObserver(() => document.documentElement.style
    .setProperty('--nav-h', nav.offsetHeight + 'px')).observe(nav);
})();

// [A233] Your turn arriving is announced: the tab's title while it is yours (seen from
// another tab, since a hidden draft still polls), and a chime and a buzz the moment it
// comes round. Only on that moment -- not when the page loads on a turn already yours,
// and not when a snake draft hands you a second pick straight after your first (you
// are looking at the screen; you just clicked).
const ROOM_BASE_TITLE = document.title;
let ROOM_WAS_ACTIVE = null;   // null until the first draft render of this page
function roomTurnAlert(amActive){
  document.title = amActive ? '● Your pick · ' + ROOM_BASE_TITLE : ROOM_BASE_TITLE;
  const arrived = amActive && ROOM_WAS_ACTIVE === false;
  ROOM_WAS_ACTIVE = (ROOM && ROOM.status === 'drafting') ? amActive : null;
  if (!arrived) return;
  if (typeof play === 'function') play('attention');
  try { if (navigator.vibrate) navigator.vibrate([120, 60, 120]); } catch(e) {}
}

// The chime shares the auction floor's sound switch (auction_sound.js, loaded on this
// page), so turning sound off in one turns it off in both.
function renderRoomSoundBtn(){
  const b = $('#roomSoundBtn');
  if (b && typeof SOUND_ON !== 'undefined') b.textContent = SOUND_ON ? 'Sound on' : 'Sound off';
}
function toggleRoomSound(){
  if (typeof setSound === 'function') setSound(!SOUND_ON);
  renderRoomSoundBtn();
}

function toggleRoomView(){
  ROOM_VIEW_MINE = !ROOM_VIEW_MINE;
  if (ROOM) renderRoomDraft(ROOM);
}

function roomOrderRow(slot, got, label, open, isImpact, readOnly, forceReveal){
  const classes = ['orderline'];
  if (got) classes.push('filled');
  if (isImpact) classes.push('impactrow');
  if (!readOnly && ROOM_PENDING){
    const eligible = !got && open.has(slot)
      && (slot === 12 || ROOM_PENDING.card.positions.includes(slot));
    classes.push(eligible ? 'eligible' : 'ineligible');
  }
  const whoClick = (!readOnly && got && roomDraftMode() === 'stat')
    ? ` clickable" onclick="event.stopPropagation(); showRoomOrderStat(${slot})"` : '"';
  const label2 = got ? (ICON[got.kind] || '') + keeperBadge(got) + got.name + ratingBadge(got, forceReveal)
                     : (isImpact ? 'no impact player' : 'to be named');
  const rowClick = readOnly ? '' : ` onclick="roomRowClick(${slot}, this)"`;
  return `<div class="${classes.join(' ')}"${rowClick}>
    <span class="num">${label}</span>
    <span class="who${whoClick}>${label2}</span>
  </div>`;
}

function showRoomStat(i){
  const me = ROOM.players.find(p => p.player_id === MY_PID);
  if (me && me.deal) showStat(me.deal.options[i]);
}

function showRoomBlockedStat(i){
  const me = ROOM.players.find(p => p.player_id === MY_PID);
  if (me && me.deal) showStat(me.deal.blocked[i]);
}

function showRoomOrderStat(slot){
  const me = ROOM.players.find(p => p.player_id === MY_PID);
  if (me) showStat(slot === 12 ? me.impact : me.order[slot - 1]);
}

function renderRoomResult(r){
  // Unlike the draft phase, the match phase keeps polling (see pollRoom) -- more than
  // one seat can have something to do next (whoever wins a toss, then always the
  // host), so there is no single caller whose own action ends the wait.
  if (ROOM_TIMER_TICK){ clearInterval(ROOM_TIMER_TICK); ROOM_TIMER_TICK = null; }
  $('#roomResultCode').textContent = r.code;
  if (ROOM_MATCH_DATA){
    showRoomMatch(ROOM_MATCH_DATA);
    return;
  }
  // The draft's own last pick can flip status to 'complete' without the match phase
  // having been fetched yet (roomSubmitPick has no reason to know about it) -- fetch
  // once here rather than leaving the panel blank until the next scheduled poll. A
  // read, like pollRoom -- captures the generation, never bumps it.
  const myGen = ROOM_GEN;
  api(`/api/rooms/${ROOM_CODE}/match?player_id=${encodeURIComponent(MY_PID)}`)
    .then(m => { if (myGen !== ROOM_GEN) return; ROOM_MATCH_DATA = m; showRoomMatch(m); })
    .catch(() => {});
}

// A room's group stage is up to 70 matches, most of them between two OTHER sides --
// dumping all of them in one flat list (the design this replaced) meant scrolling past
// 70+ undifferentiated rows to find your own eleven's story, or the champion banner,
// and every decided match showed the SAME green "W" regardless of who actually won,
// since nothing distinguished "somebody won" from "you won". `roomYourResults` and
// `roomPlayoffsHtml` split the two things a viewer actually wants -- their own
// group-stage form, and the small, universally-relevant knockout bracket -- mirroring
// solo's own result screen (season.js's `renderTableAndForm`'s `yourForm` /
// `renderVerdictAndBracket`'s `bracket`) exactly, including the personalised win/loss
// badge neither of those needed to invent since solo's own side is always
// home-or-away-resolvable by construction.

function roomYourResults(m){
  // Returns {html, won, lost} -- the CALLER's own group-stage matches only (`stage ===
  // 'league'`), never the other ~56 of 70 that don't involve them. `i` is preserved as
  // the ORIGINAL index into `m.results`, since showRoomScorecard(i) indexes that array
  // directly, not whatever subset ends up rendered here.
  const mine = [];
  m.results.forEach((e, i) => { if (e.stage === 'league' && e.result.yours) mine.push([i, e.result]); });
  let won = 0, lost = 0;
  const html = mine.map(([i, r]) => {
    const myShort = r.you_home ? r.home : r.away;
    const themSide = r.you_home ? resolveSide(r.away, r.away_crest, r.away_kit)
                                : resolveSide(r.home, r.home_crest, r.home_kit);
    const mineScore = r.you_home ? r.home_score : r.away_score;
    const theirsScore = r.you_home ? r.away_score : r.home_score;
    const k = r.winner === myShort ? 'w' : (r.winner === null ? '' : 'l');
    if (k === 'w') won++; else if (k === 'l') lost++;
    return `<div class="fx" onclick="showRoomScorecard(${i})">
      <span class="wl ${k}">${k ? k.toUpperCase() : 'T'}</span>
      <span>v ${sideMark(themSide)}${esc(themSide.name)}</span><span class="sc">${mineScore} · ${theirsScore}</span></div>`;
  }).join('');
  return {html, won, lost};
}

function roomPlayoffsHtml(m){
  // Every playoff-stage fixture (`stage !== 'league'`) -- small and universally
  // relevant, so shown to everyone rather than filtered to "yours" the way the group
  // stage is. Badged from the CALLER's own perspective when they played in it, a
  // neutral dot otherwise, exactly like solo's own bracket.
  const rows = [];
  m.results.forEach((e, i) => { if (e.stage !== 'league') rows.push([i, e]); });
  return rows.map(([i, e]) => {
    const r = e.result;
    const myShort = r.yours ? (r.you_home ? r.home : r.away) : null;
    const k = !r.yours ? '' : (r.winner === myShort ? 'w' : (r.winner === null ? '' : 'l'));
    return `<div class="tie-stage">${e.stage}</div>
      <div class="fx" onclick="showRoomScorecard(${i})">
        <span class="wl ${k}">${r.yours ? (k ? k.toUpperCase() : 'T') : '·'}</span>
        <span>${roomRowSide(r.home, r.home_crest, r.home_kit)} v ${roomRowSide(r.away, r.away_crest, r.away_kit)}</span>
        <span class="sc">${r.home_score} · ${r.away_score}</span></div>
      <div class="fx" style="border:0;padding-top:2px"><span></span>
        <span class="sc" style="font-style:italic">${r.margin}</span><span></span></div>`;
  }).join('');
}

function roomRowSide(short, crest, kit){
  const side = resolveSide(short, crest, kit);
  return `${sideMark(side)}${esc(side.name)}`;
}

function roomTableHtml(m){
  // Shared by the in-progress view and the completed one -- `m.table` is populated by
  // the backend from the moment the round-robin settles all the way through the
  // playoffs (RoomMatchOut.table's own doc comment), not only once complete, so this
  // markup has to work identically in both places rather than living only in one.
  // [A153] The IPL-style table is reveal.js's, shared with solo. A Q is shown only once
  // every group fixture has been revealed: mid-reveal the top four are not yet settled.
  if (!m.table) return '';
  const settled = !(m.league_revealed != null && m.league_revealed < m.league_total);
  return standingsHtml(m.table, {complete: settled, champion: m.complete ? m.champion : null});
}

// One card for every in-between screen of a room's match phase, in the result card's own
// language (.mr), so a waiting screen reads as part of the same broadcast rather than as
// a line of italic text.
function roomCard(stage, title, inner, cls = ''){
  return `<div class="mr rs ${cls}">
    <div class="mr-stage">${esc(stage)}</div>
    ${title ? `<div class="rs-title">${title}</div>` : ''}
    ${inner}
  </div>`;
}

function roomFixtureRow(cm){
  const isMine = cm.a_pid === MY_PID || cm.b_pid === MY_PID;
  const waitingOn = cm.pending_toss_winner_pid === cm.a_pid ? cm.a_name : cm.b_name;
  const side = (name, crest, kit) => `<span class="rs-side">${sideBadge({short: name, name, crest, kit}, 'rs-badge')}
    <b>${esc(name)}</b></span>`;
  return `<div class="rs-fx${isMine ? ' mine' : ''}">
      <span class="rs-fx-stage">${esc(cm.stage)}${isMine ? ' <em>your match</em>' : ''}</span>
      <div class="rs-fx-teams">${side(cm.a_name, cm.a_crest, cm.a_kit)}<i>v</i>${side(cm.b_name, cm.b_crest, cm.b_kit)}</div>
      <span class="rs-fx-wait">${esc(waitingOn)} to call the toss</span>
    </div>`;
}

// [A376] The squad sheet stays a button away once the matches have started: the room's
// payload keeps carrying the finished auction (as this seat sees it), so nothing is fetched.
function roomHasSheet(){
  const a = ROOM && ROOM.auction;
  return !!(a && a.squad_final && a.you && a.squad && a.squad.length);
}
function roomSheetBtn(cls = 'act'){
  return roomHasSheet() ? `<button class="${cls}" onclick="ssOpen(ROOM.auction)">Squad sheet</button>` : '';
}
function roomSheetRow(){
  return roomHasSheet() ? `<div class="actions rs-actions rs-sheet">${roomSheetBtn('act minor')}</div>` : '';
}

function roomWaitingHtml(m, myMatch){
  // A league room's own group stage: paced one fixture at a time (or all at once via
  // Skip ahead), mutually exclusive with the knockout-round logic below it since this
  // phase always has advance_ready=false -- the round-robin never has anyone's toss to
  // wait on, only the host's own pacing.
  if (m.league_revealed != null && m.league_revealed < m.league_total){
    // The host no longer CLICKS through seventy fixtures -- the countdown does it, and
    // the buttons are there to override it rather than to drive it.
    const actions = m.you_decide_league_reveal
      ? `<div class="rs-status" id="roomAutoLine"></div>
         <div class="actions rs-actions">
           <button class="act lead" onclick="roomAutoNow()">Continue now</button>
           <button class="act" onclick="roomAutoPause(this)">Pause</button>
           <button class="act minor" onclick="roomSkipTo('group_stage', this)">Skip group stage</button>
           <button class="act minor" onclick="roomSkipTo('tournament', this)">Skip to end</button>
         </div>`
      : `<div class="rs-status">Next match shortly…</div>`;
    const leagueTableHtml = roomTableHtml(m);
    const pct = Math.round(100 * m.league_revealed / m.league_total);
    return `${roomCard('Group stage',
        `${m.league_revealed}<span> of ${m.league_total} played</span>`,
        `<div class="gauge rs-gauge"><i style="width:${pct}%"></i></div>${actions}${roomSheetRow()}`)}
    ${leagueTableHtml ? `<div class="room-gap">${leagueTableHtml}</div>` : ''}`;
  }

  // Every fixture in the current round that hasn't resolved yet -- several can be open
  // at once (a cup's two semis, a league's Qualifier 1 + Eliminator), and a resolved
  // one needs no placeholder here at all: it already appears in the results list below
  // the moment it finishes, exactly like any earlier round's match.
  const pendingRows = m.current_matches.filter(cm => cm.result === null).map(roomFixtureRow).join('');

  const advanceHtml = m.advance_ready
    ? (m.you_decide_advance
        ? `<div class="rs-status" id="roomAutoLine"></div>
           <div class="actions rs-actions">
             <button class="act lead" onclick="roomAutoNow()">Continue now</button>
             <button class="act" onclick="roomAutoPause(this)">Pause</button>
             <button class="act minor" onclick="roomSkipTo('tournament', this)">Skip to end</button>
           </div>`
        // Not "waiting for the host" any more: nobody is waiting ON anyone, the next
        // round is simply coming. The wording used to describe a dependency that is no
        // longer there, which is its own small piece of the room feeling stuck.
        : `<div class="rs-status">Next round shortly…</div>`)
    : '';

  const tableHtml = roomTableHtml(m);

  const title = pendingRows ? 'Waiting on the toss' : (m.advance_ready ? 'Round complete' : 'Playing…');
  return `${roomCard(m.round_label || 'Playoffs', title, `${pendingRows}${advanceHtml}${roomSheetRow()}`)}
  ${tableHtml ? `<div class="room-gap">${tableHtml}</div>` : ''}`;
}

function roomSpectateChoiceHtml(){
  return roomCard('Knocked out', 'Your run is over',
    `<p class="rs-note">The tournament plays on. Look back at your own run, or keep watching
       to see who lifts the trophy.</p>
     <div class="actions rs-actions">
       <button class="act lead" onclick="roomChooseSpectateExit('card')">See your journey card</button>
       <button class="act" onclick="roomChooseSpectateExit('follow')">Follow the tournament</button>
       ${roomSheetBtn()}
     </div>
     <div class="rs-status" id="roomAutoLine"></div>`, 'out');
}

function roomChooseSpectateExit(choice){
  ROOM_SPECTATE_SHOWN = true;
  showRoomMatch(ROOM_MATCH_DATA);
  if (choice === 'card') showRoomJourneyCard();
}

// The over-by-over stepper is the SAME engine solo play uses (reveal.js's OVER_STEP,
// startOverStepper, etc.) -- a room viewer is never in more than one currently-open
// fixture at once, so the existing singleton is reused as-is, just fed room data and a
// room-specific onDone.

// [A149] Everyone watches every match, not just their own. This finds the next fixture
// this viewer still owes a reveal, or null:
//   * their OWN fixture's toss call, first -- only they can make it;
//   * then any resolved playoff fixture not yet watched, their own ahead of the rest, so a
//     round holding two (Qualifier 1 and the Eliminator, a cup's two semis) plays both,
//     one after the other.
// A resolved fixture is looked for in `current_matches` AND in `results`, because the
// tournament's very LAST fixture in every format completes the room in the same response
// that resolves it and so leaves `current_matches` empty (A83); `results` still carries
// it, full innings and all. The league's seventy group matches are paced by their own
// counter in showRoomMatch, and all share the stage name "league", so they are left out
// here entirely while the group stage is still being revealed.
function roomNextToReveal(m){
  if (m.league_revealed != null && m.league_revealed < m.league_total) return null;
  const isMine = f => f.a_pid !== undefined ? (f.a_pid === MY_PID || f.b_pid === MY_PID)
                                            : !!f.result.yours;
  const cur = m.current_matches.find(isMine);
  if (cur && cur.result === null && cur.you_decide_toss) return cur;
  const done = [...m.current_matches.filter(f => f.result),
                ...m.results.filter(e => e.stage !== 'league')];
  const unseen = done.filter(f => !ROOM_REVEALED.has(f.stage));
  return unseen.find(isMine) || unseen[0] || null;
}

// The first match payload of a visit -- a reload, or rejoining mid-tournament -- marks
// every playoff fixture from an EARLIER round as already seen, so coming back does not
// replay the whole bracket. The round still open is left unseen and plays as normal.
function roomSyncSeen(m){
  if (ROOM_REVEAL_SYNCED) return;
  ROOM_REVEAL_SYNCED = true;
  const open = new Set(m.current_matches.map(f => f.stage));
  (m.results || []).forEach(e => { if (!open.has(e.stage)) ROOM_REVEALED.add(e.stage); });
}

function roomEnterReveal(myMatch){
  ROOM_REVEAL_ACTIVE = myMatch;
  hideAllRevealScreens();
  go('reveal');
  if (myMatch.result === null) showRoomTossScreen(myMatch);
  else roomStartReveal(myMatch);
}

function showRoomTossScreen(myMatch){
  $('#tossStage').textContent = myMatch.stage;
  const tossMark = (crest, kit) => crest ? crestImg(crest, 'toss-crest')
    : (kit ? kitBadge(kit, 'kit-badge-toss') : '');
  $('#tossOpponent').innerHTML = `${tossMark(myMatch.a_crest, myMatch.a_kit)}${esc(myMatch.a_name)} v ${
    tossMark(myMatch.b_crest, myMatch.b_kit)}${esc(myMatch.b_name)} -- elect to bat or bowl first.`;
  $('#tossScreen').classList.remove('hide');
}

async function roomSubmitTossReveal(elects, ctrl){
  const stage = ROOM_REVEAL_ACTIVE.stage;
  await busyClick(ctrl, elects === 'bat' ? 'Batting…' : 'Bowling…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const m = await api(`/api/rooms/${ROOM_CODE}/match/toss`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({player_id: MY_PID, stage, elects})});
      if (myGen !== ROOM_GEN) return;
      ROOM_MATCH_DATA = m;
      const fresh = roomNextToReveal(m);
      if (fresh && fresh.stage === stage) roomStartReveal(fresh);
      else { ROOM_REVEAL_ACTIVE = null; go('room'); showRoomMatch(m); }
    } catch(e){ slip(e.message); }
  });
}

function roomStartReveal(myMatch){
  ROOM_REVEAL_ACTIVE = myMatch;
  roomShowRevealSkips();
  const r = myMatch.result;
  const steps = [];
  const home = resolveSide(r.home, r.home_crest, r.home_kit);
  const away = resolveSide(r.away, r.away_crest, r.away_kit);
  if (r.home_innings) steps.push([r.home_innings, `${myMatch.stage} · ${home.name} batting`, null,
    {bat: home, bowl: away}]);
  // Built from r.home_innings/r.home directly, not steps[0] -- home always bats first in
  // this engine, but indexing into steps would attach the wrong innings as "prior" in the
  // (currently unreached) case where home_innings is ever absent.
  if (r.away_innings) steps.push([r.away_innings, `${myMatch.stage} · ${away.name} batting`,
    r.home_innings ? { innings: r.home_innings, battingLabel: home.name } : null,
    {bat: away, bowl: home}]);
  let i = 0;
  (function next(){
    if (i >= steps.length){ roomFinishReveal(myMatch); return; }
    const [innings, label, priorContext, matchup] = steps[i++];
    startOverStepper(innings, label, next, priorContext, matchup);
  })();
}

// Solo has had "Skip this match" since A90; a room had only "skip to the end of this
// INNINGS", so a viewer wanting out of a match they had lost interest in clicked twice
// per match and could never jump one. Needs no server call, unlike solo's own version:
// a room's whole result is already client-side by the time the reveal starts, so this
// just abandons the innings chain and lands where the chain would have landed anyway.
// Solo offers "skip the group stage" and "skip to the end" from inside the reveal, so a
// viewer who has seen enough does not have to sit through the rest of an animation first.
// A room gets the same two, restricted to the HOST: they resolve the tournament for every
// seat, where "Skip innings"/"Skip match" beside them touch nothing but this screen.
// Group-stage skipping is offered only where a group stage exists.
function roomShowRevealSkips(){
  const amHost = !!ROOM && ROOM.host_id === MY_PID;
  const hasGroup = !!ROOM_MATCH_DATA && ROOM_MATCH_DATA.league_total != null
                    && ROOM_MATCH_DATA.league_revealed < ROOM_MATCH_DATA.league_total;
  const g = $('#roomSkipGroupBtn'), e = $('#roomSkipEndBtn');
  if (g) g.classList.toggle('hide', !(amHost && hasGroup));
  if (e) e.classList.toggle('hide', !amHost);
}

function roomSkipThisMatch(){
  if (!ROOM_REVEAL_ACTIVE) return;
  clearOverTimer();
  OVER_STEP = null;
  roomFinishReveal(ROOM_REVEAL_ACTIVE);
}

function roomFinishReveal(myMatch){
  ROOM_REVEAL_ACTIVE = null;
  ROOM_REVEALED.add(myMatch.stage);
  go('room');
  showRoomMatch(ROOM_MATCH_DATA);
}

// The squad-review screen every seat sees once the draft itself finishes, before a
// single ball is bowled -- `ROOM.players` (kept fresh every poll regardless of room
// status, unlike ROOM_MATCH_DATA which only starts existing once status is 'complete')
// already carries this seat's own order/impact/ratings, per `_room_player_out`'s own
// `done` gate, so nothing new needs fetching. Ratings are always shown here (`true` as
// roomOrderRow's forceReveal) -- this is a reveal, not a leak, regardless of the room's
// own draft_mode.
function renderRoomStartReview(m){
  const me = ROOM.players.find(p => p.player_id === MY_PID);
  const el = $('#roomMatchBody');
  if (!me){
    // [A345] watching -- the host running the room without a seat still starts the matches
    el.innerHTML = roomCard('Squads complete', m.you_decide_start ? 'Ready when you are' : 'Waiting for the host',
      m.you_decide_start ? `<div class="actions rs-actions">
         <button class="act lead" onclick="roomStartMatches(this)">Start the matches</button>
       </div>` : '');
    return;
  }
  const rows = me.order.map((got, i) => roomOrderRow(i + 1, got, `${i + 1}`, new Set(), false, true, true));
  rows.push(roomOrderRow(12, me.impact, 'IMP', new Set(), true, true, true));
  const actions = m.you_decide_start
    ? `<div class="actions rs-actions">
         <button class="act lead" onclick="roomStartMatches(this)">Start the matches</button>
         ${roomSheetBtn()}
       </div>`
    : `<div class="rs-status">The host starts the matches when everyone has had a look.</div>${roomSheetRow()}`;
  const style = me.kit ? kitStyle(me.kit) : '';
  el.innerHTML = `<div class="mr rs rs-squad"${style ? ` style="${style}"` : ''}>
      <div class="mr-stage">Squads complete · your twelve</div>
      <div class="rs-squad-id">${me.kit ? kitBadge(me.kit, 'rs-squad-badge') : ''}
        <div class="rs-title">${esc(me.kit ? me.kit.name : me.name)}</div></div>
      ${me.kit ? `<button class="act minor rs-kit" onclick="editRoomKit()">Edit kit</button>` : ''}
      ${ROOM && ROOM.game === 'mini' ? '' :      /* [A301] a mini room shows no ratings */
        `<div class="rs-ratings">${teamRatingsHtml(me)}</div>`}
      ${actions}
    </div>
    <div class="room-gap rs-list">${rows.join('')}</div>`;
}

function showRoomMatch(m){
  // "Done" only ever appears once the match itself (not just the draft) is actually
  // over -- shown throughout the whole live tournament, it was one click away from
  // ending a still-competing or still-spectating player's session with no way back in,
  // before they ever reached the results screen they were waiting for.
  $('#roomDoneBtn').classList.toggle('hide', !m.complete);

  // Mid-animation for the viewer's own match -- a poll landing here mid-reveal must
  // not disturb it; ROOM_MATCH_DATA is already fresh, roomFinishReveal reads it once
  // the stepper is actually done.
  // A countdown must never outlive the screen it belongs to: the host watching their own
  // match must not have the next round advance out from under them.
  if (ROOM_REVEAL_ACTIVE){ roomDisarmAuto(); return; }
  roomSyncSeen(m);

  // Every seat reviews its own finished twelve -- and the three ratings that come with
  // it -- before a single ball is bowled. Nothing below this point (not even a first
  // toss) has been resolved yet while this holds, mirroring how a league's group-stage
  // reveal is checked ahead of the ordinary match-waiting branches below it.
  // The squad-review gate is a deliberate look-at-your-team moment rather than a paced
  // step, so nothing counts down behind it.
  if (m.awaiting_start){ roomDisarmAuto(); renderRoomStartReview(m); return; }

  // A league room's group-stage reveal: checked before roomNextToReveal, since a
  // round-robin fixture isn't participant-scoped the way a knockout fixture is -- the
  // shared pacing cursor (host-driven Continue/Skip ahead, same mechanism and same
  // performance profile as before) walks every viewer through the same seventy
  // fixtures together, and every viewer watches each one as the cursor lands on it.
  // ROOM_LEAGUE_REVEALED_THROUGH (not ROOM_REVEALED) tracks how far THIS client
  // has already watched, since every round-robin entry shares the literal stage
  // "league" and can't be told apart by name the way "Semi-final 1" can.
  if (m.league_revealed != null && m.league_next_result &&
      m.league_revealed > ROOM_LEAGUE_REVEALED_THROUGH){
    ROOM_LEAGUE_REVEALED_THROUGH = m.league_revealed;
    // [A149] Every viewer watches the fixture the cursor just landed on, not only the two
    // who played in it (A100's rule, reversed at the user's request). The host's own
    // auto-advance is disarmed while any reveal runs, so the room moves on once the host
    // has watched it -- and a viewer who wants less can Skip match or change the speed,
    // both of which touch only their own screen.
    roomDisarmAuto();
    roomEnterReveal(m.league_next_result);   // the exact same playoff reveal engine, unmodified
    return;
  }

  // Checked BEFORE `m.complete`, not after: the tournament's very last fixture can
  // resolve and complete the whole room in the same response (roomNextToReveal's own
  // comment has the why), so a straight `if (m.complete)` check here would show that
  // fixture's scoreline with no reveal at all, for both sides.
  const toReveal = roomNextToReveal(m);
  if (toReveal){ roomDisarmAuto(); roomEnterReveal(toReveal); return; }

  if (m.complete){ roomDisarmAuto(); showRoomMatchComplete(m); return; }

  const myMatch = m.current_matches.find(cm => cm.a_pid === MY_PID || cm.b_pid === MY_PID);
  const el = $('#roomMatchBody');
  // 'final'/'cup' have no 'league' stage at all, so `yourHtml` is naturally empty there
  // and this collapses to just the (small, in-progress) playoffs bracket -- the same
  // split used once the room completes, so the shape doesn't change out from under a
  // viewer the moment their room finishes.
  const yourHtml = roomYourResults(m).html;
  const playoffsHtml = roomPlayoffsHtml(m);
  const gapBody = (yourHtml ? `<div class="col-head" style="margin:20px 0 0"><span>Your matches</span></div>${yourHtml}` : '')
    + (playoffsHtml ? `<div class="col-head" style="margin:20px 0 0"><span>🏆 Playoffs</span></div>${playoffsHtml}` : '');
  const gap = gapBody ? `<div class="room-gap">${gapBody}</div>` : '';

  if (m.you_are_out && !ROOM_SPECTATE_SHOWN){
    el.innerHTML = roomSpectateChoiceHtml() + gap;
    // [A149] A knocked-out HOST still paces the room. This used to disarm, so the whole
    // room waited on the host answering "your run is over" (or on the server's 90-second
    // fallback) -- and with everyone watching every match, a knocked-out host is the
    // ordinary case, not a corner.
    roomSyncAuto(m);
    return;
  }

  el.innerHTML = roomWaitingHtml(m, myMatch) + gap;
  roomSyncAuto(m);
}

// Arm (or clear) the countdown to match whatever step the room is now on. Called only
// after a waiting screen has actually been rendered, so `#roomAutoLine` exists for the
// ticker to write into, and only for the host, since only the host may make these calls.
//
// Every OTHER path through showRoomMatch -- mid-reveal, the start review, a completed
// room -- disarms instead: a countdown left running behind a screen that no longer has a
// step to advance would fire into nothing, and worse, would fire while the host is still
// watching their own match.
function roomSyncAuto(m){
  if (m.league_revealed != null && m.league_revealed < m.league_total){
    if (!m.you_decide_league_reveal){ roomDisarmAuto(); return; }
    const target = m.league_revealed + 1;
    roomArmAuto(`league:${m.league_revealed}`, ROOM_LEAGUE_AUTO_MS,
      () => roomLeagueAdvance(target, null));
    return;
  }
  if (m.advance_ready && m.you_decide_advance){
    roomArmAuto(`round:${m.round_label}`, ROOM_AUTO_MS, () => roomAdvanceMatch(null));
    return;
  }
  roomDisarmAuto();
}

// Guards the save call against firing on every 2s poll once the room is complete --
// `showRoomMatchComplete` re-runs on every one of those. Reset to false only by
// `roomPlayAgain` succeeding (A84: a fresh seed on the same code is a genuinely new
// game), never by a plain poll, so a replayed room can be saved again as the distinct
// game it is.
let ROOM_SAVE_ATTEMPTED = false;
let ROOM_SAVED = null;                   // [A382] the save's promise, for the follow prompt

async function maybeSaveRoomResult(){
  if (!ME || !ME.account_id) return;
  if (roomIsWatching()) return;          // [A345] a watcher played nothing to save
  if (ROOM_SAVE_ATTEMPTED) return;
  ROOM_SAVE_ATTEMPTED = true;
  ROOM_SAVED = api(`/api/rooms/${ROOM_CODE}/save`, {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({player_id: MY_PID})})
    .catch(() => { /* best-effort -- a failed save must never interrupt the result screen */ });
  await ROOM_SAVED;
}

/* [A382] "Players you just played": the other signed-in players in this game, with a Follow
   button. A seat becomes an account only when its player saves, so the list is asked for
   after your own save, and again a few times while the others' pages save theirs. */
const ROOM_PEOPLE_TRIES = [0, 6000, 20000];
let ROOM_PEOPLE = null, ROOM_PEOPLE_KEY = null, ROOM_PEOPLE_TRY = 0, ROOM_PEOPLE_AT = 0;

function roomPeopleHtml(){
  const people = ROOM_PEOPLE || [];
  if (!people.length) return '';
  return `<div class="room-people"><div class="room-people-head">Players you just played</div>
    <div class="room-people-list">${people.map((p, i) => `<div class="room-person">
      <a href="/u/${encodeURIComponent(p.username)}">${p.kit ? kitBadge(p.kit) : ''}<b>${esc(p.username)}</b></a>
      ${p.you_follow ? '<span class="room-person-on">Following</span>'
        : `<button class="act" onclick="roomPersonFollow(this, ${i})">${p.follows_you ? 'Follow back' : 'Follow'}</button>`}
      </div>`).join('')}</div>
    <p class="room-note">Following someone shows them on your Following boards; follow each other and you see each other's card and your record in rooms.</p></div>`;
}

function roomPeopleShow(key){
  const el = $('#roomMatchBody');
  if (!el || !ME || !ME.account_id || roomIsWatching()) return;
  if (key !== ROOM_PEOPLE_KEY){ ROOM_PEOPLE_KEY = key; ROOM_PEOPLE = null; ROOM_PEOPLE_TRY = 0; ROOM_PEOPLE_AT = Date.now(); }
  let host = $('#roomPeople');
  if (!host){ host = document.createElement('div'); host.id = 'roomPeople'; el.appendChild(host); }
  host.innerHTML = roomPeopleHtml();
  if (ROOM_PEOPLE_TRY < ROOM_PEOPLE_TRIES.length && Date.now() - ROOM_PEOPLE_AT >= ROOM_PEOPLE_TRIES[ROOM_PEOPLE_TRY]){
    ROOM_PEOPLE_TRY++;
    Promise.resolve(ROOM_SAVED).then(() => api(`/api/rooms/${ROOM_CODE}/people`)).then(r => {
      if (key !== ROOM_PEOPLE_KEY) return;
      ROOM_PEOPLE = r.people;
      const h = $('#roomPeople');
      if (h) h.innerHTML = roomPeopleHtml();
    }).catch(() => {});
  }
}

async function roomPersonFollow(btn, i){
  const p = (ROOM_PEOPLE || [])[i];
  if (!p) return;
  btn.disabled = true;
  try {
    await api(`/api/players/${encodeURIComponent(p.username)}/follow`, {method: 'POST'});
    p.you_follow = true;
    const h = $('#roomPeople');
    if (h) h.innerHTML = roomPeopleHtml();
  } catch(e){ btn.disabled = false; slip(e.message); }
}

// The champion as a side to draw: the table row where there is one (a league), else the
// final's winning side, which carries its crest or kit; your own kit if it is yours.
function roomChampionSide(m){
  if (!m.champion) return null;
  if (m.you_champion){
    const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
    if (me && (me.kit || me.crest)) return {name: me.kit ? me.kit.name : m.champion,
                                            crest: me.crest || null, kit: me.kit || null};
  }
  const row = (m.table || []).find(r => r.name === m.champion);
  if (row) return {name: row.name, crest: row.crest, kit: row.kit};
  // The last fixture is the final, and its winner is the champion. A result names sides
  // by their short form, not the champion's display name, so it is matched by winner.
  const last = m.results.length ? m.results[m.results.length - 1].result : null;
  if (last && last.winner && last.winner === last.home)
    return {name: m.champion, crest: last.home_crest, kit: last.home_kit};
  if (last && last.winner && last.winner === last.away)
    return {name: m.champion, crest: last.away_crest, kit: last.away_kit};
  return {name: m.champion};
}

function showRoomMatchComplete(m){
  showRoomMatchCompleteBody(m);
  // [A382] a room replayed in place (A84, A311) is a new game with new people to follow
  const last = m.results.length ? m.results[m.results.length - 1].result : null;
  roomPeopleShow(`${ROOM_CODE}:${m.champion}:${last ? last.home_score + '|' + last.away_score : ''}`);
}

function showRoomMatchCompleteBody(m){
  maybeSaveRoomResult();
  // A room has no seed on the wire, and "Play again" reuses the code, so the run is told
  // apart by its own final scores as well -- the same room replayed is a new celebration.
  const last = m.results.length ? m.results[m.results.length - 1].result : null;
  celebrateChampion({
    key: `room:${ROOM_CODE}:${m.champion}:${last ? last.home_score + '|' + last.away_score : ''}`,
    side: roomChampionSide(m), mine: !!m.you_champion,
  });
  const el = $('#roomMatchBody');

  const journeyBtn = (m.squad
    ? `<button class="act" onclick="showRoomJourneyCard()">Journey card</button>` : '')
    + roomSheetBtn();                                                       // [A376]
  // Lead action, same as solo's own "Draft again" on its result screen -- any seated
  // player (not just the host) can fire it; the room resets in place (same code, same
  // seats) and everyone else's next poll picks the reset up on its own (roomPlayAgain's
  // own comment has the why), so this button doesn't need to coordinate with anyone.
  // [A345] a watcher has no seat to play again with; the host running the room does
  const playAgainBtn = (roomIsWatching() && MY_PID !== (ROOM && ROOM.host_id) ? ''
    : `<button class="act lead" onclick="roomPlayAgain(this)">Play again</button>`)
    // [A311] a Pro room's host may also run the tournament again with the same squads
    + (ROOM && ROOM.pro && MY_PID === ROOM.host_id
      ? `<button class="act" onclick="roomRunBack(this)" title="A fresh tournament, the same squads">★ Run it back</button>` : '');

  if (m.format === 'final'){
    const res = m.results[0].result;
    // The season's and the daily's own result card, so a final reads like every other
    // finished match on the site.
    const home = resolveSide(res.home, res.home_crest, res.home_kit);
    const away = resolveSide(res.away, res.away_crest, res.away_kit);
    const winner = res.winner === res.home ? home : (res.winner === res.away ? away : null);
    const t = sideTint(winner || home);
    const stars = res.home_innings && res.away_innings ? `<div class="mr-stars">
        <div><span class="mr-lbl">${esc(home.name)}</span>${sideStarsHtml(res.home_innings, res.away_innings)}</div>
        <div><span class="mr-lbl">${esc(away.name)}</span>${sideStarsHtml(res.away_innings, res.home_innings)}</div>
      </div>` : '';
    el.innerHTML = `<div class="mr${m.you_champion ? ' you-won' : (winner ? ' you-lost' : '')}${t.cls ? ' ' + t.cls : ''}"
          ${t.style ? `style="${t.style}"` : ''}>
        <div class="mr-stage">The final</div>
        <div class="mr-headline ${m.you_champion ? 'won' : (winner ? 'lost' : '')}">${
          winner ? (m.you_champion ? 'You win' : 'Won by ' + esc(winner.name)) : 'Tied'}</div>
        <div class="mr-margin">${esc(marginText(res, res.winner))}</div>
        <button class="mr-teams" onclick="showRoomScorecard(0)" title="Open the scorecard">
          ${resultTeamHtml(home, res.home_score, res.home_innings, res.winner === res.home)}
          <span class="mr-v">v</span>
          ${resultTeamHtml(away, res.away_score, res.away_innings, res.winner === res.away)}
        </button>
        ${stars}
      </div>
      <div class="actions rs-actions">
        ${playAgainBtn}
        <button class="act" onclick="showRoomScorecard(0)">Scorecard</button>
        ${journeyBtn}
      </div>`;
    return;
  }

  if (m.format === 'cup'){
    // Every cup match IS a playoff match (a cup has no 'league' stage at all), so
    // roomPlayoffsHtml alone covers the whole tournament here -- grouped by stage with
    // its margin line, not the flat "stage: home v away" rows this replaced.
    // [A153]'s champion block, as the league uses: your champion's moment if it is yours.
    const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
    const champ = roomChampionSide(m);
    el.innerHTML = `${seasonHeroHtml({
        youChampion: m.you_champion,
        you: me ? {name: me.kit ? me.kit.name : me.name, crest: me.crest || null, kit: me.kit || null} : null,
        row: null, teams: 0, champion: champ ? {...champ, name: m.champion} : {name: m.champion},
        finishLine: 'Won the semi-final and the final.'})}
      <div class="room-gap">${roomPlayoffsHtml(m)}</div>
      <div class="actions rs-actions">${playAgainBtn}${journeyBtn}</div>`;
    return;
  }

  // The league banner sits at the TOP here, matching 'cup'/'final' and solo's own
  // report-first layout. The table and the two results sections mirror solo's own
  // two-column result screen (season.js's `.season`): your own group-stage form on the
  // right (14 matches, not 70), the small universally-relevant playoffs bracket
  // beneath it, never the full round-robin dumped in one flat list.
  const your = roomYourResults(m);
  const playoffsHtml = roomPlayoffsHtml(m);
  // [A153] The same verdict block as solo: your finishing badge, or your champion's moment.
  const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
  const myRow = m.table.find(r => r.you);
  const champRow = m.table.find(r => r.name === m.champion);
  const you = me ? {name: me.kit ? me.kit.name : (myRow ? myRow.name : me.name),
                    crest: me.crest || (myRow && myRow.crest) || null, kit: me.kit || null} : null;
  const hero = seasonHeroHtml({
    youChampion: m.you_champion, you, row: myRow, teams: m.table.length,
    champion: champRow ? {name: champRow.name, crest: champRow.crest, kit: champRow.kit}
                       : {name: m.champion},
    finishLine: myRow ? `Finished ${myRow.pos}${['th','st','nd','rd'][(myRow.pos % 100 - 20) % 10]
      || ['th','st','nd','rd'][myRow.pos] || 'th'} in the league, then won the final.` : '',
  });
  el.innerHTML = `${hero}
    <div class="season">
      <div class="season-wide">
        <div class="panel-glow"></div>
        <div class="panel-head"><h3>Points table</h3>
          <div class="stat"><b>${m.table.length}</b><span>teams</span></div></div>
        ${roomTableHtml(m)}
      </div>
      <div>
        <div class="panel-glow"></div>
        ${your.html ? `<div class="panel-head"><h3>Your matches</h3>
          <div class="stat"><b>${your.won} won</b><span>${your.lost} lost</span></div></div>${your.html}` : ''}
      </div>
      <div>
        <div class="panel-glow"></div>
        <div class="panel-head"><h3>Honours</h3></div>
        ${capRowHtml(m.orange_cap, m.orange_cap_runs, m.purple_cap, m.purple_cap_wickets,
                     m.orange_cap_side, m.purple_cap_side)}
        ${playoffsHtml ? `<div class="col-head" style="margin:26px -18px 0">
          <span>🏆 Playoffs</span></div>${playoffsHtml}` : ''}
      </div>
    </div>
    <div class="foot-actions room-actions">${playAgainBtn}${journeyBtn}
      <button class="act" onclick="openRoomAnalysis(this)">Season analysis</button></div>
    ${ROOM && ROOM.game !== 'draft' ? '<div id="roomVerdictHost" class="auc-verdict-host"></div>' : ''}`;
  // [A232] An auction room: the season's verdict on each seat's buys, fetched once.
  if (ROOM && ROOM.game !== 'draft' && typeof loadAuctionVerdict === 'function' && !roomIsWatching())
    loadAuctionVerdict(`/api/rooms/${ROOM_CODE}/auction/verdict?`
      + new URLSearchParams({player_id: MY_PID}), $('#roomVerdictHost'),
      `room:${ROOM_CODE}:${m.champion}:${m.results.length}`);
}


// Only ever reached from the league branch above -- `final` and `cup` are one and three
// matches, and a Manhattan over three innings is a scorecard drawn sideways (the API
// refuses those formats for the same reason).
async function openRoomAnalysis(ctrl){
  await busyClick(ctrl, 'Reading the season…', async () => {
    try {
      renderAnalysis(await api(
        `/api/rooms/${ROOM_CODE}/analysis?player_id=${encodeURIComponent(MY_PID)}`),
        $('#anHost'));
      go('analysis');
    } catch(e){ slip(e.message || 'Could not read the season.'); }
  });
}

async function roomPlayAgain(ctrl){
  await busyClick(ctrl, 'Resetting…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/play-again`, {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({player_id: MY_PID})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      resetRoomMatchState();
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

// A fresh lobby, or a fresh run of the tournament, has no match of its own yet -- cleared
// explicitly rather than left stale, so a later completion can never be masked by the last
// game's leftovers (renderRoomResult's own "if ROOM_MATCH_DATA, skip the fetch" shortcut
// would otherwise show the game just finished instead of the new one).
function resetRoomMatchState(){
  ROOM_MATCH_DATA = null; ROOM_MATCH_AT = -1; ROOM_MATCH_FETCHED = 0;
  ROOM_PENDING = null; ROOM_REVEAL_ACTIVE = null;
  ROOM_REVEALED = new Set(); ROOM_REVEAL_SYNCED = false;
  ROOM_SPECTATE_SHOWN = false; ROOM_LEAGUE_REVEALED_THROUGH = 0;
  ROOM_SAVE_ATTEMPTED = false;
}

// [A311] A Pro room's host plays a fresh tournament with the same squads.
async function roomRunBack(ctrl){
  await busyClick(ctrl, 'Starting…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/match/run-back`, {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({player_id: MY_PID})});
      if (myGen !== ROOM_GEN) return;
      applyRoom(room);
      resetRoomMatchState();
      renderRoom();
    } catch(e){ slip(e.message); }
  });
}

function showRoomJourneyCard(){
  // ROOM_MATCH_DATA already carries the journey card's own numbers once complete --
  // no second fetch, same reasoning as solo's own showJourneyCard.
  if (!ROOM_MATCH_DATA || !ROOM_MATCH_DATA.squad){ slip('Play the match first.'); return; }
  // [A151] Your own side, as the room knows it: a franchise's crest in an auction room, the
  // kit in a draft room.
  const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
  const side = me ? {name: me.kit ? me.kit.name : (me.franchise || me.name),
                     crest: me.crest || null, kit: me.kit || null} : null;
  drawJourneyCard(ROOM_MATCH_DATA, 'ROOM ' + ROOM_CODE, side);
  $('#cardOverlay').classList.remove('hide');
}

async function roomAdvanceMatch(ctrl){
  await busyClick(ctrl, 'Continuing…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const m = await api(`/api/rooms/${ROOM_CODE}/match/advance`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({player_id: MY_PID})});
      if (myGen !== ROOM_GEN) return;
      ROOM_MATCH_DATA = m;
      showRoomMatch(m);
    } catch(e){ slip(e.message); }
  });
}

async function roomStartMatches(ctrl){
  await busyClick(ctrl, 'Starting…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const m = await api(`/api/rooms/${ROOM_CODE}/match/start`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({player_id: MY_PID})});
      if (myGen !== ROOM_GEN) return;
      ROOM_MATCH_DATA = m;
      showRoomMatch(m);
    } catch(e){ slip(e.message); }
  });
}

// `through` is the TARGET cursor, not an increment, so one round trip moves it any
// distance -- the auto-advance countdown sends `revealed + 1` per fixture. Skipping the
// group stage no longer comes through here at all: it needs to resolve whatever the room
// is waiting on rather than only the reveal cursor, so it goes to `roomSkipTo`.
async function roomLeagueAdvance(through, ctrl){
  await busyClick(ctrl, 'Revealing…', async () => {
    const myGen = ++ROOM_GEN;
    try {
      const m = await api(`/api/rooms/${ROOM_CODE}/match/league-advance`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({player_id: MY_PID, through})});
      if (myGen !== ROOM_GEN) return;
      ROOM_MATCH_DATA = m;
      showRoomMatch(m);
    } catch(e){ slip(e.message); }
  });
}

// 'group_stage' | 'tournament'. Replaces the old client-side advance loop, which walked
// `/match/advance` while `advance_ready` held -- and `advance_ready` is false whenever a
// fixture is still waiting on a real toss, so it stalled there and could never actually
// reach the end of a tournament. One server call now resolves whatever the room is waiting
// on, of whatever kind, so "skip to the end" means it.
async function roomSkipTo(target, ctrl){
  const label = target === 'group_stage' ? 'Skipping group stage…' : 'Simulating…';
  await busyClick(ctrl, label, async () => {
    const myGen = ++ROOM_GEN;
    // Any countdown belongs to the step we are about to blow past; leaving it armed would
    // fire an advance into a room that has already moved on.
    roomDisarmAuto();
    try {
      const m = await api(`/api/rooms/${ROOM_CODE}/match/skip`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({player_id: MY_PID, target})});
      if (myGen !== ROOM_GEN) return;
      ROOM_MATCH_DATA = m;
      // A skip is a decision to stop watching, so it must not land back in a reveal.
      // ROOM_REVEALED/ROOM_LEAGUE_REVEALED_THROUGH are what showRoomMatch consults
      // to decide whether a fixture still owes this viewer an animation; without moving
      // them forward, skipping to the end would immediately start playing the final.
      ROOM_REVEAL_ACTIVE = null;
      if (m.league_total != null) ROOM_LEAGUE_REVEALED_THROUGH = m.league_total;
      (m.results || []).forEach(e => ROOM_REVEALED.add(e.stage));
      go('room');
      showRoomMatch(m);
    } catch(e){ slip(e.message); }
  });
}

async function boot(){
  loadMe();   // fire-and-forget -- the auth control fills in whenever it resolves
  const m = await loadMeta();
  renderDeckStats(m);
}

function roomCodeFromPath(){
  const parts = location.pathname.split('/').filter(Boolean);   // ['rooms', 'ABC123']
  return (parts[0] === 'rooms' && parts[1]) ? parts[1].toUpperCase() : null;
}

// This page is resume-only -- it never creates or joins a room itself (that's /rooms's
// job). A visitor lands here either seconds after rooms.html's own create/join saved a
// matching session and navigated over, or on a reload/bookmark. Either way the server
// is the only source of truth: a saved session is verified against the URL's own code
// before anything is shown, and any mismatch or failure bounces to /rooms with the code
// pre-filled rather than guessing.
restoreOverSpeed();
boot().then(async () => {
  const urlCode = roomCodeFromPath();
  if (!urlCode){ location.href = '/rooms'; return; }
  // [A373] A seat this device holds here comes first, whatever the session slot says --
  // the slot may hold a watcher's id, or another room's.
  const seat = await liveSeat(urlCode);
  if (seat){ enterRoom(urlCode, seat.pid); return; }
  let saved;
  try { saved = JSON.parse(localStorage.getItem(ROOM_STORAGE_KEY) || 'null'); }
  catch(e){ saved = null; }
  if (!saved || !saved.code || saved.code !== urlCode || !saved.playerId){
    location.href = '/rooms?code=' + encodeURIComponent(urlCode);
    return;
  }
  let room;
  try {
    room = await api(`/api/rooms/${urlCode}?player_id=${encodeURIComponent(saved.playerId)}`);
  } catch(e){
    if (e.status === 404) clearRoomSession();
    location.href = '/rooms?code=' + encodeURIComponent(urlCode);
    return;
  }
  if (!room.players.some(p => p.player_id === saved.playerId) && !room.you_watch){
    clearRoomSession();   // the seat itself is gone (kicked, or a stale entry) -- for good
    location.href = '/rooms?code=' + encodeURIComponent(urlCode);
    return;
  }
  enterRoom(urlCode, saved.playerId);
});


// --- scheduling, ready and the host [A361] ---------------------------------------------------
//
// A host may set when the room is planned to start. The time is shown to everybody in their
// own time zone (and in Indian time beside it, since that is where most of the site plays),
// with a live countdown and a calendar file -- and the room still starts only when somebody
// presses Start.

let ROOM_SCHED_EDITING = false;

// India by offset, not by zone name: browsers name it Asia/Kolkata or Asia/Calcutta, and
// India keeps no daylight saving, so +5:30 all year is the whole test.
function roomTimeZoneIsIndia(){
  const jan = new Date(2026, 0, 1).getTimezoneOffset(), jul = new Date(2026, 6, 1).getTimezoneOffset();
  return jan === -330 && jul === -330;
}

function roomWhen(at, opts){
  return new Date(at * 1000).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short',
    hour: 'numeric', minute: '2-digit', ...opts});
}

function roomCountdownText(at){
  const s = Math.round(at - (Date.now() / 1000 + ROOM_CLOCK_OFFSET));
  if (s <= 0) return null;
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600),
        m = Math.floor(s % 3600 / 60), sec = s % 60;
  if (d) return `${d}d ${h}h ${m}m`;
  if (h) return `${h}h ${String(m).padStart(2, '0')}m`;
  return `${m}m ${String(sec).padStart(2, '0')}s`;
}

function roomTickCountdown(){
  const el = document.getElementById('lobbyCountdown');
  if (!el || !ROOM || !ROOM.scheduled_at) return;
  const left = roomCountdownText(ROOM.scheduled_at);
  el.textContent = left ? `Starts in ${left}`
    : (MY_PID === ROOM.host_id ? "It's time — start when everyone's here" : "It's time — waiting for the host to start");
  el.dataset.due = left ? '0' : '1';
  el.classList.toggle('due', !left);
}
setInterval(roomTickCountdown, 1000);

// The value a datetime-local input wants: local time, to the minute.
function roomLocalInput(at){
  const d = new Date(at * 1000);
  const z = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
}

function renderLobbySchedule(r){
  const box = $('#lobbySchedule');
  if (!box) return;
  // Never redraw an open editor under the host's fingers (a poll lands every second or two).
  const editor = box.querySelector('.lb-sched.edit');
  if (ROOM_SCHED_EDITING && editor && editor.contains(document.activeElement)) return;
  const amHost = MY_PID === r.host_id;
  const what = r.game === 'draft' ? 'Draft' : 'Auction';
  const claim = r.you_can_claim ? `<div class="lb-claim">The host hasn't turned up.
      <button class="act lead" onclick="claimRoomHost(this)">Take over as host</button></div>` : '';
  if (ROOM_SCHED_EDITING && amHost){
    const at = r.scheduled_at || (Math.ceil(Date.now() / 3600000) * 3600 + 3600);
    box.innerHTML = `<div class="lb-sched edit">
        <label class="lb-sched-label" for="lobbySchedInput">${what} starts</label>
        <input id="lobbySchedInput" type="datetime-local" value="${roomLocalInput(at)}"
               min="${roomLocalInput(Date.now() / 1000 + 120)}">
        <div class="lb-sched-acts">
          <button class="act lead" onclick="saveRoomSchedule(this)">Set time</button>
          <button class="act" onclick="ROOM_SCHED_EDITING=false; renderLobbySchedule(ROOM)">Cancel</button>
        </div>
        <p class="lb-sched-note">Shown to everyone in their own time. The room still starts only when you press Start.</p>
      </div>`;
    return;
  }
  if (!r.scheduled_at){
    box.innerHTML = amHost ? `<button class="act lb-sched-add" onclick="ROOM_SCHED_EDITING=true; renderLobbySchedule(ROOM)">
        <span aria-hidden="true">🗓</span> Schedule a start time</button>` + claim : claim;
    return;
  }
  const local = roomWhen(r.scheduled_at);
  const ist = roomTimeZoneIsIndia() ? '' : `<span class="lb-sched-ist">${esc(roomWhen(r.scheduled_at,
      {timeZone: 'Asia/Kolkata', weekday: undefined}))} IST</span>`;
  box.innerHTML = `<div class="lb-sched">
      <div class="lb-sched-label">${what} starts</div>
      <div class="lb-sched-when">${esc(local)}</div>${ist}
      <div class="lb-countdown" id="lobbyCountdown"></div>
      <div class="lb-sched-acts">
        ${roomCountdownText(r.scheduled_at) ? `<button class="act minor" onclick="roomCalendarFile()">Add to calendar</button>` : ''}
        ${amHost ? `<button class="act minor" onclick="ROOM_SCHED_EDITING=true; renderLobbySchedule(ROOM)">Change</button>
          <button class="act minor" onclick="saveRoomSchedule(this, true)">Clear</button>` : ''}
      </div>
    </div>${claim}`;
  roomTickCountdown();
}

async function saveRoomSchedule(ctrl, clear){
  let at = null;
  if (!clear){
    const v = $('#lobbySchedInput') && $('#lobbySchedInput').value;
    if (!v){ slip('Choose a date and time.'); return; }
    at = new Date(v).getTime() / 1000;   // the input is local time; the server stores an instant
  }
  await busyClick(ctrl, clear ? 'Clearing…' : 'Saving…', async () => {
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/schedule`, {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({player_id: MY_PID, at})});
      ROOM_SCHED_EDITING = false;
      applyRoom(room); renderRoom();
    } catch(e){ slip(e.message); }
  });
}

async function toggleRoomReady(ctrl){
  const me = ROOM && ROOM.players.find(p => p.player_id === MY_PID);
  if (!me) return;
  await busyClick(ctrl, '…', async () => {
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/ready`, {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({player_id: MY_PID, on: !me.ready})});
      applyRoom(room); renderRoom();
    } catch(e){ slip(e.message); }
  });
}

async function handRoomHost(target, ctrl){
  const p = ROOM && ROOM.players.find(x => x.player_id === target);
  if (!p || !confirm(`Make ${p.name} the host? They will start the room and run it.`)) return;
  await busyClick(ctrl, '…', async () => {
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/host/hand`, {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({player_id: MY_PID, target})});
      applyRoom(room); renderRoom();
    } catch(e){ slip(e.message); }
  });
}

async function claimRoomHost(ctrl){
  await busyClick(ctrl, 'Taking over…', async () => {
    try {
      const room = await roomApi(`/api/rooms/${ROOM_CODE}/host/claim`, {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({player_id: MY_PID})});
      applyRoom(room); renderRoom();
      slip("You're the host now. Start the room when everyone's here.");
    } catch(e){ slip(e.message); }
  });
}

// A calendar file, made in the page: nothing to fetch, and it works on every calendar app.
function roomCalendarFile(){
  if (!ROOM || !ROOM.scheduled_at) return;
  const stamp = t => new Date(t * 1000).toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
  const what = ROOM.game === 'draft' ? 'draft' : 'auction';
  const link = `${typeof SITE_ORIGIN !== 'undefined' ? SITE_ORIGIN : location.origin}/rooms/${ROOM_CODE}`;
  const ics = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Fine Leg XI//Rooms//EN', 'BEGIN:VEVENT',
    `UID:${ROOM_CODE}-${Math.round(ROOM.scheduled_at)}@fineleg.app`, `DTSTAMP:${stamp(Date.now() / 1000)}`,
    `DTSTART:${stamp(ROOM.scheduled_at)}`, `DTEND:${stamp(ROOM.scheduled_at + 7200)}`,
    `SUMMARY:Fine Leg XI ${what} · room ${ROOM_CODE}`,
    `DESCRIPTION:Join at ${link} -- the host starts the ${what} when everyone is in.`,
    `URL:${link}`, 'END:VEVENT', 'END:VCALENDAR'].join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([ics], {type: 'text/calendar'}));
  a.download = `fineleg-${what}-${ROOM_CODE}.ics`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

// --- seats once the bidding has started [A374] ----------------------------------------------
//
// The host may hand a person's seat to someone who arrived (every auction room), and in a Pro
// room remove a person or give a computer team's franchise away. Who is waiting reaches only
// the host, by handle; the bar itself is auction.js's `renderSeatBar`.
let ROOM_SEAT_INFO = {ops: [], arrivals: []};
function roomSeatChanges(room){
  if (ROOM && room.code !== ROOM.code) return;
  ROOM_SEAT_INFO = {ops: room.seat_ops || [], arrivals: room.arrivals || []};
  if (ROOM && ROOM.status === 'auctioning' && typeof renderSeatBar === 'function') renderSeatBar();
}
window.roomSeatInfo = () => {
  if (!ROOM) return null;
  return {
    ops: ROOM_SEAT_INFO.ops, arrivals: ROOM_SEAT_INFO.arrivals, me: MY_PID,
    people: ROOM.players.filter(p => !p.is_cpu && p.player_id !== ROOM.host_id)
                        .map(p => ({id: p.player_id, name: p.name, franchise: p.franchise})),
    cpu: ROOM.players.filter(p => p.is_cpu && p.franchise).map(p => p.franchise),
  };
};
window.roomSeatChange = async body => {
  const myGen = ++ROOM_GEN;
  const room = await roomApi(`/api/rooms/${ROOM_CODE}/auction/seat`, {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({player_id: MY_PID, ...body})});
  if (myGen !== ROOM_GEN) return;
  applyRoom(room); renderRoom();
};
function renderRoomWaitSeat(r){
  $('#roomWaitSeat').innerHTML = `
    <div class="rw-card">
      <div class="kicker">Room ${esc(r.code)}</div>
      <h2>The auction is under way</h2>
      <p>You're in the room without a seat. <b>${esc(r.host_name || 'The host')}</b> can hand you one:
         your own franchise back if you lost your seat, or one a player is leaving.</p>
      <p class="note">Keep this page open. It moves to the auction floor the moment you have a seat.</p>
      <div class="actions"><button class="act minor" onclick="leaveRoomAndGoHome()">Leave</button></div>
    </div>`;
}

// Presence moves without moving the room's version (a poll is not a state change, A119), so
// a payload applyRoom would discard as not newer still carries who is here now. This copies
// just that across and touches only the dots and the take-over notice.
function roomPresence(room){
  if (!ROOM || room.code !== ROOM.code || room.version !== ROOM.version) return;
  const byId = new Map(room.players.map(p => [p.player_id, p]));
  for (const p of ROOM.players){
    const q = byId.get(p.player_id);
    if (q) p.online = q.online;
  }
  const claimChanged = ROOM.you_can_claim !== room.you_can_claim;
  ROOM.host_online = room.host_online; ROOM.host_away = room.host_away;
  ROOM.you_can_claim = room.you_can_claim;
  document.querySelectorAll('#lobbyPlayers .lb-seat[data-pid]').forEach(el => {
    const q = byId.get(el.dataset.pid);
    el.classList.toggle('online', !!(q && q.online));
  });
  if (claimChanged && ROOM.status === 'lobby') renderLobbySchedule(ROOM);
}
