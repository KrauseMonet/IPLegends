// Cross-feature utilities shared by every page (home, draft, season, rooms, room).
// Deliberately minimal: only functions with no dependency on any page-specific global
// (DRAFT_MODE, ROOM_CODE, SEASON_STATE, etc.) live here. Anything whose behavior varies
// by page (e.g. ratingBadge's draft-mode gating) stays defined per-page instead, even at
// the cost of a little duplication -- see CLAUDE.md's own "no premature abstraction"
// stance and SPEC.md's "no heavyweight framework" line, which this split follows rather
// than reaching for a templating/module system this project has never used.

const $ = s => document.querySelector(s);

// The site's own address, for links that will be PASTED somewhere else (a share line, a copied
// link): they must name the real site, not whatever host this page is served from. The one
// copy of it in the browser; `game/site.py` holds the Python side and a test keeps them equal.
const SITE_ORIGIN = 'https://fineleg.app';

// Every request that ever hung indefinitely -- diagnosed as drafts intermittently
// freezing on a pick, the whole panel dimmed by busyClick's own busy-wait with no way
// out -- did so because nothing here ever gave up on it. The server now fails a stuck
// request fast on its own (web/app.py's lock_timeout/connect_timeout), but a request
// can still stall in flight (a slow network, a cold path the server-side bound doesn't
// cover) with nothing to time IT out from this side. API_TIMEOUT_MS bounds that: past
// it the fetch is aborted and rejects with a clear, retryable message instead of
// leaving the caller waiting on a promise that may never settle. Comfortably above a
// normal round trip (every request here is at least one Neon hop) but well under
// anything a user would sit through without assuming something broke.
const API_TIMEOUT_MS = 15000;

// Headers every request from this page carries, beneath any a caller passes itself. Empty
// on every page but the daily, which sends a signed-out player's device id with each call
// -- including the draft calls draft.js makes, which is why it lives here and not there.
let API_HEADERS = {};

// A request that never got an answer -- the browser's bare "Failed to fetch", a timeout,
// or a 502/503/504 from a function that was cold or a database that was waking -- is
// sent ONCE more before the player hears about it. Most of these are one bad moment on a
// long India-to-US path, and the second attempt usually lands.
//
// Only where a repeat cannot do anything twice: every GET, and a POST whose caller passes
// `retry: true` because the move is a pure function of the state in its URL (a solo pick,
// a season toss) or is idempotent by a database key (saving a season, the daily submit).
// A room's poll passes `retry: false` -- its next poll IS the retry, and a poll that took
// twice as long would break the one-in-flight rule A146 depends on. Room MOVES never come
// through this path's retry at all: roomPost has its own, built on moves that name what
// they were about.
const API_RETRY_DELAY_MS = 600;
const API_RETRY_STATUS = new Set([502, 503, 504]);

async function api(path, opts){
  const method = ((opts && opts.method) || 'GET').toUpperCase();
  const retry = opts && opts.retry !== undefined ? opts.retry : method === 'GET';
  try {
    return await apiOnce(path, opts);
  } catch(e){
    if (!retry || !(e.network || e.timeout || API_RETRY_STATUS.has(e.status))) throw e;
    await new Promise(res => setTimeout(res, API_RETRY_DELAY_MS));
    return await apiOnce(path, opts);
  }
}

// [A180] Why requests fail, as this browser saw it. "Couldn't reach the server" covers a
// dropped connection, a timeout and a server error alike, and only the browser can tell
// them apart -- a request that never arrived leaves no trace on the server. Each failure
// is kept on the device and sent the next time a request SUCCEEDS (sending it while the
// connection is down would fail the same way), or when the page is closed, together with
// how many requests succeeded meanwhile so it reads as a rate. Refusals (4xx: outbid, a
// closed lot) are the game working and are not recorded. Stored in client_failure_reports;
// `uv run python -m tools.failures` prints the summary.
const FAIL_KEY = 'iplegends_failures', FAIL_MAX = 50;
let FAIL_OK = 0, FAIL_SENDING = false;
function failQueue(){
  try { return JSON.parse(localStorage.getItem(FAIL_KEY) || '[]'); } catch(e){ return []; }
}
function failSave(q){
  try { localStorage.setItem(FAIL_KEY, JSON.stringify(q.slice(-FAIL_MAX))); } catch(e){}
}
// No query string, and a long segment (a draft or season state) collapsed to ':state', so
// paths group together and nothing a player typed is sent.
function failPath(path){
  return String(path).split('?')[0].replace(/\/[^/]{25,}/g, '/:state').slice(0, 200);
}
function noteFailure(kind, method, path, status, started, extra){
  const q = failQueue();
  q.push({t: Date.now(), kind, method, path: failPath(path), status: status || null,
          ms: Math.round(Date.now() - started), online: navigator.onLine,
          net: (navigator.connection && navigator.connection.effectiveType) || null,
          visible: document.visibilityState === 'visible', ...(extra || {})});
  failSave(q);
}
function noteSuccess(){
  FAIL_OK++;
  if (!FAIL_SENDING && failQueue().length) sendFailures(false);
}
function sendFailures(closing){
  const q = failQueue().slice(-FAIL_MAX);
  if (!q.length) return;
  const body = JSON.stringify({page: location.pathname.slice(0, 100), ok: FAIL_OK, failures: q});
  if (closing){
    // A closing page cannot wait for an answer; sendBeacon outlives it.
    if (navigator.sendBeacon &&
        navigator.sendBeacon('/api/client-failures', new Blob([body], {type: 'application/json'}))){
      failSave([]); FAIL_OK = 0;
    }
    return;
  }
  FAIL_SENDING = true;
  // A plain fetch, not api(): a report must never be retried or recorded as a failure itself.
  fetch('/api/client-failures', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                 body, keepalive: true})
    .then(r => { if (r.ok){ failSave(failQueue().slice(q.length)); FAIL_OK = 0; } })
    .catch(() => {})
    .finally(() => { FAIL_SENDING = false; });
}
addEventListener('pagehide', () => sendFailures(true));

function timeoutError(){
  const err = new Error('That took too long to respond -- the server may be busy. Try again.');
  err.timeout = true;
  return err;
}
// fetch rejects (rather than resolving with an error status) only when no response
// arrived at all -- a dropped connection, a phone between networks. Each browser words
// it differently ("Failed to fetch", "Load failed", "NetworkError when..."), and none
// of them means anything to a player, so it is said plainly instead.
function networkError(){
  const err = new Error("Couldn't reach the server -- check your connection and try again.");
  err.network = true;
  return err;
}
// `.status` carried on the thrown Error, not just the message text -- lets a caller
// (room-session resume, elsewhere) tell "this is genuinely gone" (404) apart from "the
// server is busy" or a transient network blip, without parsing prose. The whole body
// too: a room's 409 carries the room as it now is [A146].
// A refusal's `detail` is usually a sentence, but a request the server could not read at all
// (FastAPI's 422) carries a LIST of objects, which as a message printed "[object Object]".
function detailText(detail, fallback){
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length)
    return 'The server could not read that request (' + detail.map(d => (d && d.msg) || '').filter(Boolean).join('; ') + ').';
  return fallback;
}
function statusError(r, body){
  const err = new Error(detailText(body.detail, r.statusText || 'Request failed'));
  err.status = r.status;
  err.body = body;
  return err;
}

// [A243] A 200 whose body was cut off on the way (a connection dropped mid-download) used to
// read as `{}` -- an empty success -- and the career page took that for the new state of a
// career and stored nothing in its place, losing the career for good. A body that cannot be
// read is BODY_CUT unless the response was meant to be empty (204) or was a refusal anyway,
// where `{}` only loses the server's wording.
const BODY_CUT = Symbol('body cut off');
async function readBody(r){
  try { return await r.json(); }
  catch(e){ return r.ok && r.status !== 204 ? BODY_CUT : {}; }
}

async function apiOnce(path, opts){
  if (opts && opts.hedge && hedgeBackups().length) return apiHedged(path, opts);
  const started = Date.now();
  const method = ((opts && opts.method) || 'GET').toUpperCase();
  const ctrl = new AbortController();
  // `timeoutMs` lets a live move (a bid, a pick) give up sooner than a page load would,
  // so it can be retried while its clock is still running [A146].
  const timer = setTimeout(() => ctrl.abort(), (opts && opts.timeoutMs) || API_TIMEOUT_MS);
  const {retry, timeoutMs, hedge, ...fetchOpts} = opts || {};
  let r;
  try {
    r = await fetch(path, {...fetchOpts, headers: {...API_HEADERS, ...fetchOpts.headers},
                           signal: ctrl.signal});
  } catch(e){
    clearTimeout(timer);
    if (e.name === 'AbortError'){
      noteFailure('timeout', method, path, null, started);
      throw timeoutError();
    }
    noteFailure('network', method, path, null, started);
    throw networkError();
  }
  // The body is read inside the same timeout, and a body that does not arrive whole is a
  // failed request rather than an empty answer [A243].
  const body = await readBody(r).finally(() => clearTimeout(timer));
  if (body === BODY_CUT){
    noteFailure(ctrl.signal.aborted ? 'timeout' : 'network', method, path, r.status, started);
    throw ctrl.signal.aborted ? timeoutError() : networkError();
  }
  if (r.status >= 500) noteFailure('server', method, path, r.status, started);
  if (!r.ok) throw statusError(r, body);
  noteSuccess();
  return body;
}

// --- hedged requests [A231] -----------------------------------------------------------
//
// Measured on production on 2026-10-27: a connection to Vercel's Mumbai edge that is
// kept open freezes for 15 seconds or more every minute or two, on every Vercel address,
// even for a plain static file -- while a FRESH connection made during the freeze mostly
// gets through (6 of 8 times), and vercel.com and Google on the same network never froze.
// A room page keeps one connection open and polls on it every second, which is the worst
// case: players sat through two 8-second timeouts in a row, about every couple of minutes,
// and missed the lot they were bidding on.
//
// A page cannot ask the browser for a new connection to the same site. It CAN get one by
// asking a different hostname, so a request that has had no answer for HEDGE_AFTER_MS is
// sent again through a backup hostname and whichever answer comes first is used. It must
// be a hostname the browser cannot fold onto the frozen connection. A browser folds a name
// onto an open connection only when that connection's certificate covers it AND the name
// resolves to the connection's address, so a `*.fineleg.app` name qualifies only with an
// address of its own (see HEDGE_BACKUPS); the project's `vercel.app` address has a
// different certificate altogether.
//
// Only for requests that are safe to send twice: polls, and the moves that name what they
// are about (a pick its pick count, a bid its lot and price), whose repeat the server
// refuses or ignores [A146]. Callers opt in with `hedge: true`.
const HEDGE_AFTER_MS = 2000;
// [A236] The backups, in order: a stuck request goes to the first after HEDGE_AFTER_MS and
// to the next after another HEDGE_AFTER_MS. Measured on 2026-10-28: each kept-open
// connection freezes for 15 s about every one to two minutes, and never two at the same
// moment, so the one backup A231 added was itself mid-freeze for about a fifth of the
// resends (26 of 112 on 2026-10-27 ended with both copies stuck). A third copy on a third
// connection makes that rare. `api.fineleg.app` is covered by fineleg.app's own wildcard
// certificate, which would let a browser fold it onto the main connection -- but only if it
// resolves to an address that connection uses, so it has its own DNS record pointing at
// Vercel's fixed 76.76.21.21, which fineleg.app does not resolve to.
const HEDGE_BACKUPS = {'fineleg.app': ['https://iplegends.vercel.app', 'https://api.fineleg.app']};
// The name a report gives the copy that answered: this page's own hostname, then each
// backup by its place in HEDGE_BACKUPS (so 'second' always means the same hostname).
const HEDGE_NAMES = ['first', 'second', 'third'];
// If a backup cannot be reached at all (blocked by a network, or a server not yet
// answering it), stop trying it for this page after this many failures in a row -- but
// only if it has NEVER answered on this page [A236]. Once it has answered, a failure is
// the freeze itself, not a blocked hostname: on 2026-10-27 the backup failed fast twice in
// a row during a freeze, the page gave it up, and 156 of 177 room-poll timeouts that
// evening came after that, with nothing left to resend through.
const HEDGE_GIVE_UP_AFTER = 2;
let HEDGE_PREFER = '';            // the hostname that answered the last hedge ('' = this page's)
const HEDGE_STATE = {};           // backup -> {fails, worked}

function hedgeBackups(){
  // A test or a local check may point the backups somewhere else.
  const all = (typeof window !== 'undefined' && window.HEDGE_BACKUP_ORIGINS !== undefined)
    ? window.HEDGE_BACKUP_ORIGINS : (HEDGE_BACKUPS[location.host] || []);
  return all.filter(o => {
    const s = HEDGE_STATE[o];
    return !s || s.worked || s.fails < HEDGE_GIVE_UP_AFTER;
  });
}

function hedgeName(origin){
  if (!origin) return HEDGE_NAMES[0];
  const all = (typeof window !== 'undefined' && window.HEDGE_BACKUP_ORIGINS !== undefined)
    ? window.HEDGE_BACKUP_ORIGINS : (HEDGE_BACKUPS[location.host] || []);
  return HEDGE_NAMES[all.indexOf(origin) + 1] || 'second';
}

function apiHedged(path, opts){
  const started = Date.now();
  const method = ((opts && opts.method) || 'GET').toUpperCase();
  const {retry, timeoutMs, hedge, ...fetchOpts} = opts || {};
  // Start where the last hedge was won, so a frozen connection is not asked first again;
  // then this page's own hostname, then the backups in order.
  const order = ['', ...hedgeBackups()];
  if (order.includes(HEDGE_PREFER)) order.sort((a, b) => (b === HEDGE_PREFER) - (a === HEDGE_PREFER));
  return new Promise((resolve, reject) => {
    let done = false, live = 0, next = 0, timer = null;
    const ctrls = [];
    const finish = (ok, value, origin) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      clearTimeout(limit);
      ctrls.forEach(c => c && c.abort());
      if (ctrls.length > 1) noteFailure('hedge', method, path, null, started,
                                        {won: origin === undefined ? 'none' : hedgeName(origin)});
      if (origin !== undefined && ctrls.length > 1) HEDGE_PREFER = origin;
      (ok ? resolve : reject)(value);
    };
    const failed = (err) => {
      live--;
      if (next < order.length) return launch();     // a copy failed fast: send the next now
      if (live === 0){
        if (err.status) noteFailure('server', method, path, err.status, started);
        else noteFailure('network', method, path, null, started);
        finish(false, err);
      }
    };
    const launch = () => {
      if (done || next >= order.length) return;
      const origin = order[next++];
      clearTimeout(timer);
      if (next < order.length) timer = setTimeout(launch, HEDGE_AFTER_MS);
      const ctrl = new AbortController();
      ctrls.push(ctrl);
      live++;
      fetch(origin + path, {...fetchOpts, headers: {...API_HEADERS, ...fetchOpts.headers},
                            signal: ctrl.signal})
        .then(async r => ({r, body: await readBody(r)}))
        .then(({r, body}) => {
          if (done) return;
          if (body === BODY_CUT) return failed(networkError());     // [A243] cut off: try another copy
          if (origin) HEDGE_STATE[origin] = {fails: 0, worked: true};
          if (r.status >= 500) return failed(statusError(r, body));
          if (!r.ok) return finish(false, statusError(r, body), origin);
          noteSuccess();
          finish(true, body, origin);
        }, () => {
          if (done) return;
          if (origin){
            const s = HEDGE_STATE[origin] || (HEDGE_STATE[origin] = {fails: 0, worked: false});
            s.fails++;
          }
          failed(networkError());
        });
    };
    const limit = setTimeout(() => {
      noteFailure('timeout', method, path, null, started);
      finish(false, timeoutError());
    }, timeoutMs || API_TIMEOUT_MS);
    launch();
  });
}
// --- end hedged requests

// [A136] A season can come from a draft ('7-3:4.0:12') or an auction ('A662026-KKR-...');
// the season, journey card and copy-link all label and link it by where it came from.
// The season page's `?enter=` instruction for each "Simulate" choice. Shared by the draft and
// the auction, which both hand a finished twelve to /season: one mapping, so the two
// finish screens cannot drift apart on what a choice means [A148].
function seasonEnterFor(mode){
  return mode === 'matchbymatch' ? 'reveal' : mode === 'groupstage' ? 'groupstage' : 'whole';
}

function isAuctionState(state){ return (state || '').startsWith('A'); }
function stateLabel(state){
  const head = (state || '').split('-')[0];
  return isAuctionState(state) ? 'Auction ' + head.replace(/^\D+/, '') : 'Seed ' + head;
}

function slip(msg){
  const t = document.createElement('div');
  t.className = 'slip'; t.textContent = msg;
  document.body.appendChild(t); setTimeout(() => t.remove(), 4000);
}

// --- the slot picker, for a draft on a phone ------------------------------------------------
//
// On a phone the draft's columns stack, so the batting order a pick is placed into sits
// ~1,300px below the player list -- tapping Take lit up rows nobody could see, twelve times
// a draft. This panel brings the choice to the thumb instead: the slots the player can
// actually fill, pinned to the bottom of the screen. Shared by the solo/daily draft and
// the room draft so the two cannot drift; each supplies its own state and callbacks.
//
// Wide screens keep the order sheet beside the list, where the existing flow already works.

const STACKED_DRAFT = window.matchMedia('(max-width:900px)');

function slotLabel(slot){
  return slot === 12 ? 'Impact' : `No. ${slot}`;
}

function closeSlotSheet(){
  const el = document.getElementById('slotSheet');
  if (el) el.remove();
  document.removeEventListener('keydown', slotSheetKey);
}

let SLOT_SHEET_CANCEL = null;
function slotSheetKey(e){ if (e.key === 'Escape' && SLOT_SHEET_CANCEL) SLOT_SHEET_CANCEL(); }

// `slots` are the open slots this player may fill, in batting order with Impact last.
// `onChoose(slot)` commits; `onCancel()` must clear the page's own pending selection.
// Choosing never happens by itself -- even one legal slot is a tap, the same two-step
// confirm the order sheet has always required.
function openSlotSheet({name, status, slots, onChoose, onCancel}){
  closeSlotSheet();
  SLOT_SHEET_CANCEL = () => { closeSlotSheet(); onCancel(); };
  const el = document.createElement('div');
  el.id = 'slotSheet';
  el.className = 'slot-sheet';
  el.innerHTML = `
    <div class="slot-sheet-back"></div>
    <div class="slot-sheet-panel" role="dialog" aria-label="Choose where he bats">
      <div class="slot-sheet-head">
        <div><span>Place</span><b></b></div>
        <button class="slot-sheet-x" aria-label="Cancel">Cancel</button>
      </div>
      <div class="slot-sheet-status"></div>
      <div class="slot-sheet-grid">${slots.map(s =>
        `<button class="slot-sheet-slot${s === 12 ? ' impact' : ''}" data-slot="${s}">${slotLabel(s)}</button>`
      ).join('')}</div>
    </div>`;
  // Set as text, never interpolated: a player's name is data, not markup.
  el.querySelector('.slot-sheet-head b').textContent = name;
  el.querySelector('.slot-sheet-status').textContent = status || '';
  el.querySelector('.slot-sheet-back').onclick = SLOT_SHEET_CANCEL;
  el.querySelector('.slot-sheet-x').onclick = SLOT_SHEET_CANCEL;
  el.querySelectorAll('.slot-sheet-slot').forEach(b => {
    b.onclick = () => { closeSlotSheet(); onChoose(Number(b.dataset.slot)); };
  });
  document.body.appendChild(el);
  document.addEventListener('keydown', slotSheetKey);
}

// Real feedback for a click that waits on the network (every request here is at least
// one round trip to Neon through Vercel, never truly instant): freeze the entire screen
// the control lives on so a second click can't fire a second request, and relabel the
// control itself so the wait is visibly registered rather than looking dead. `busyLabel`
// only ever replaces a <button>'s text -- a clicked row (a "Take" target, an order-sheet
// slot) can be a complex element with its own child spans, and blanking its content to
// plain text would be a worse flash than just dimming it via the section-wide freeze;
// pass null for those callers and rely on the freeze alone.
// `ctrl` may be null: some calls are made by a timer rather than a click (a room's own
// auto-advance countdown), and those have no button to dim or relabel. The busy scope
// still applies -- the request is just as real -- so the page still shows it is working.
async function busyClick(ctrl, busyLabel, fn){
  const scope = (ctrl && ctrl.closest('section')) || document.body;
  scope.classList.add('busy-wait');
  const relabel = busyLabel && ctrl && ctrl.tagName === 'BUTTON';
  const prevText = ctrl ? ctrl.textContent : null;
  if (relabel) ctrl.textContent = busyLabel;
  try { await fn(); }
  finally {
    scope.classList.remove('busy-wait');
    if (relabel) ctrl.textContent = prevText;
  }
}

// META is fetched once per page load and used by whichever page-specific code needs it
// (home's own stat row, draft's deck size references, etc.) -- loadMeta() does only the
// fetch; each page's own boot does its own page-specific rendering with the result.
let META = null;
// `/api/meta` is the deck's SHAPE -- season range, squad count, twelve size, overseas cap.
// It changes only when the ETL chain re-runs and the site is redeployed, yet this is a
// multi-page app, so every Home -> Draft -> Season -> Rooms navigation is a full page load
// that was paying a serverless round trip for it. Worse, the four content pages
// (about/faq/terms/privacy) are otherwise pure static and were waking the function purely
// to fill a masthead pill.
//
// Cache-first with background revalidation, NOT a plain TTL cache: the cached copy renders
// immediately and a fresh copy is fetched anyway, so a stale value can survive at most the
// one page view that displayed it, and the next navigation is already correct. That
// matters because `meta` carries board constants, not just decoration -- the point of
// serving them (A19: no second copy of the rules in JavaScript) would be lost if a cache
// could pin an old shape indefinitely.
// v2: the shape grew `showcase` and `crests` for the home page. A new key rather than a
// tolerant reader, so a copy cached before them is never rendered as though complete.
// v3: `kits` and `kit_default`, the team-kit palette [A151].
// v4: pass colours in `kits`, each marked `premium` [A314].
const META_CACHE_KEY = 'iplegends_meta_v4';
const META_TTL_MS = 6 * 60 * 60 * 1000;

function readMetaCache(){
  try {
    const raw = localStorage.getItem(META_CACHE_KEY);
    if (!raw) return null;
    const {at, meta} = JSON.parse(raw);
    return (Date.now() - at) < META_TTL_MS ? meta : null;
  } catch(e){ return null; }   // private browsing, disabled storage, corrupt entry
}

function writeMetaCache(meta){
  try { localStorage.setItem(META_CACHE_KEY, JSON.stringify({at: Date.now(), meta})); }
  catch(e){ /* caching is an optimisation; failing to cache must never fail a page */ }
}

async function loadMeta(){
  const cached = readMetaCache();
  if (cached){
    META = cached;
    // Revalidate anyway. Deliberately not awaited: the caller renders off the cached copy
    // now, and this corrects the stored copy for the next navigation.
    api('/api/meta').then(fresh => {
      writeMetaCache(fresh);
      if (JSON.stringify(fresh) !== JSON.stringify(cached)){ META = fresh; renderDeckStats(fresh); }
    }).catch(() => { /* offline or cold: the cached copy is still serviceable */ });
    return META;
  }
  META = await api('/api/meta');
  writeMetaCache(META);
  return META;
}

// The two masthead/footer elements every page shares. Pulled out of the four callers so a
// background revalidation can repaint them without knowing which page it is on; a page
// that lacks either element simply skips it.
function renderDeckStats(m){
  const s = m.seasons;
  const pill = $('#deckPill'), foot = $('#footStats');
  if (pill) pill.textContent = `${s[0]}–${s[s.length-1]} · ${m.franchise_seasons} squads`;
  if (foot) foot.textContent =
    `${m.cards.toLocaleString()} player-seasons · ${m.franchise_seasons} squads · ${s.length} seasons`;
}

// A bat, a ball, both, a glove. Drawn at 16x16 on a shared grid so they sit on one
// baseline; the ball is the only filled mark, which is what makes a bowler scannable.
const BAT  = '<path d="M10.6 2.2 13.4 5 7.2 11.2 4.4 8.4Z"/><path d="M4.4 8.4 2.4 12.6l4.2-1.4"/>';
const BALL = '<circle cx="8" cy="8" r="5.4"/><path d="M4.6 4.1a9 9 0 0 1 0 7.8M11.4 4.1a9 9 0 0 0 0 7.8"/>';
const GLOVE= '<path d="M4.4 13.4V6.8a1.4 1.4 0 0 1 2.8 0V4.2a1.4 1.4 0 0 1 2.8 0v1.2a1.4 1.4 0 0 1 2.4 1v6a2 2 0 0 1-2 2H6.4a2 2 0 0 1-2-2Z"/>';
function svg(inner){ return `<svg viewBox="0 0 16 16" aria-hidden="true">${inner}</svg>`; }
const ICON = {
  batter:     `<span class="ic bat" title="Batter">${svg(BAT)}</span>`,
  bowler:     `<span class="ic ball" title="Bowler">${svg(BALL)}</span>`,
  allrounder: `<span class="ic all" title="All-rounder">${svg(
      '<path d="M9.6 1.6 12 4 7 9 4.6 6.6Z"/><path d="M4.6 6.6 2.8 10.4l3.8-1.3"/>' +
      '<circle cx="11.4" cy="11.4" r="3.2" fill="currentColor"/>')}</span>`,
  keeper:     `<span class="ic glove" title="Wicketkeeper">${svg(GLOVE)}</span>`,
  unrated:    `<span class="ic none" title="Not rated"></span>`,
};

// [A77, A244] A bowler or all-rounder who can keep wicket (by trade, or from another IPL
// season) still counts toward the squad's keeper requirement -- invisible otherwise, so
// this small secondary glove marks it wherever the primary icon isn't already "keeper".
// A batter who can keep shows the gloves as his main icon instead.
const KEEPER_BADGE =
  `<span class="ic glove-badge" title="Can keep wicket">${svg(GLOVE)}</span>`;
function keeperBadge(card){
  return (card.keeper_eligible && card.kind !== 'keeper') ? KEEPER_BADGE : '';
}

// `forceReveal` bypasses the draft_mode gate entirely -- used once the squad is done,
// on the squad-review screen, where the whole point is to finally show every rating
// regardless of how the draft itself was played. Every other call site omits it and
// keeps today's behaviour exactly. `effectiveDraftMode` is deliberately NOT defined
// here -- each page that draws cards (draft/season/room) defines its own, since what
// it reads from (a local DRAFT_MODE, or a room's shared mode) is page-specific.
// A103-era scale runs 70-99 (A58/A60), so every card's badge sat in a 30-point band and
// they all rendered identically -- a 99 and a 74 were the same small green chip, which
// threw away the one number the draft is actually played on. Four tiers, because the
// interesting question a drafter asks is "is this one special", not "what exactly is it":
// the figure itself is still there for anyone who wants it.
function ratingTier(v){
  if (v >= 95) return ' elite';    // top ~1% of the deck; four seasons ever reach 99
  if (v >= 88) return ' strong';
  if (v >= 80) return ' good';
  return '';
}

function ratingBadge(card, forceReveal){
  return ((forceReveal || effectiveDraftMode() === 'stat') && card.rating != null)
    ? `<span class="rating-badge${ratingTier(card.rating)}">${card.rating}</span>` : '';
}

// [A265] A card's skills (A258), lowest tier first, as small chips coloured by tier. Gated
// exactly like the rating: in memory mode a skill would give away the rating that mode
// hides, since a tier only opens at a rating.
const SKILL_TIER = {1: 'Style', 2: 'Special', 3: 'Elite'};
function skillChips(card, forceReveal){
  const sk = card && card.skills;
  if (!sk || !sk.length) return '';
  const shown = forceReveal || (typeof effectiveDraftMode === 'function' && effectiveDraftMode() === 'stat');
  if (!shown) return '';
  return `<span class="skills">${sk.map(s =>
    `<span class="sk t${s.tier}" title="${esc(SKILL_TIER[s.tier] + ' skill: ' + s.blurb)}">${esc(s.label)}</span>`).join('')}</span>`;
}

// The card's best skill as plain words, for places that have room for one (a canvas).
function topSkill(card){
  const sk = card && card.skills;
  return sk && sk.length ? sk[sk.length - 1].label : null;
}

// Shared by solo's finished-draft screen and a room's squad-review screen -- both sit on
// an object exposing the same three fields (`overall_rating`/`batting_rating`/
// `bowling_rating`), from `SessionOut` and `RoomPlayerOut` respectively. `--` for a null
// bucket (A33/A43's own rule: no evidence is a dash, never a fabricated 0).
function teamRatingsHtml(d){
  const tiles = [[d.batting_rating, 'BATTING'], [d.bowling_rating, 'BOWLING'], [d.overall_rating, 'OVERALL']];
  return tiles.map(([v, label]) => `<div><b>${v == null ? '--' : v}</b><span>${label}</span></div>`).join('');
}

// A slot-machine flourish for the moment a franchise-season lands on screen: a quick
// flicker through a handful of OTHER real teams before settling on the actual deal,
// fast at first and slowing down like a wheel losing momentum, so it reads as landing
// rather than a jump-cut. Purely cosmetic -- the flickered names are never the real
// deal (the actual year/team are set only on the final step), so nobody can mistake a
// mid-roll frame for the real one even on a slow connection. Shared by solo dealing and
// a room's own deal card (showRoomDeal).
const ROLL_FLAVOUR = [
  'Mumbai Indians', 'Chennai Super Kings', 'Kolkata Knight Riders',
  'Royal Challengers Bangalore', 'Delhi Capitals', 'Rajasthan Royals',
  'Punjab Kings', 'Sunrisers Hyderabad', 'Gujarat Titans', 'Lucknow Super Giants',
  'Deccan Chargers', 'Pune Warriors', 'Gujarat Lions', 'Rising Pune Supergiants',
  'Kochi Tuskers Kerala',
];
const ROLL_STEP_MS = [55, 65, 80, 95, 120, 150, 190];   // decelerating; ~755ms total
const ROLL_TIMERS = new Map();   // teamEl -> pending timeout, so overlapping calls on
                                  // the same slot cancel each other rather than racing

function rollDeal(yearEl, teamEl, finalYear, finalTeam, crest){
  clearTimeout(ROLL_TIMERS.get(teamEl));
  // The crest and the team colours belong to the franchise-season that LANDS, so they are
  // withheld while the names flicker and arrive together with the final name: the panel
  // turning Kolkata purple before the roll stops would give the result away.
  const panel = teamEl.closest('.fixture');
  let img = panel && panel.querySelector('.deal-crest');
  if (panel && !img){
    img = document.createElement('img');
    img.className = 'deal-crest'; img.alt = '';
    panel.prepend(img);
  }
  if (panel){
    panel.className = panel.className.replace(/\bcrest-[A-Z]+\b/g, '').trim();
    panel.classList.remove('landed');
    img.classList.remove('in');
  }
  let i = 0;
  const step = () => {
    if (i >= ROLL_STEP_MS.length){
      yearEl.textContent = finalYear;
      teamEl.textContent = finalTeam;
      ROLL_TIMERS.delete(teamEl);
      if (panel){
        const cls = crestClass(crest);
        if (cls) panel.classList.add(cls);
        panel.classList.add('landed');
        if (crest){ img.src = crest; img.classList.add('in'); }
      }
      return;
    }
    yearEl.textContent = 2008 + Math.floor(Math.random() * 19);
    teamEl.textContent = ROLL_FLAVOUR[Math.floor(Math.random() * ROLL_FLAVOUR.length)];
    ROLL_TIMERS.set(teamEl, setTimeout(step, ROLL_STEP_MS[i]));
    i++;
  };
  step();
}

/* --- per-player season stat popover -- shared by draft, season and room, all of
   which include the same #statOverlay/#statName/#statSub/#statBody markup. --- */
function oversStr(balls){ return Math.floor(balls / 6) + '.' + (balls % 6); }

function statTile(n, label){
  return `<div class="stat"><div><b>${n}</b><span>${label}</span></div></div>`;
}

function cardStatHtml(card){
  let out = '';
  if (card.bat_balls){
    out += statTile(card.bat_runs, 'runs') + statTile(card.bat_balls, 'balls')
         + statTile(card.bat_strike_rate.toFixed(1), 'strike rate');
  }
  if (card.bowl_balls){
    out += statTile(card.bowl_wickets, 'wickets') + statTile(oversStr(card.bowl_balls), 'overs')
         + statTile(card.bowl_economy.toFixed(2), 'economy');
  }
  return out || '<div class="note">No batting or bowling record this season.</div>';
}

// [A298] The 2027 mini auction shows no ratings: each card carries where its player stands
// going in instead, and only a 2026 season's figures.
const CARD_STATUS = {
  played: {short: 'IPL 2026', long: 'Played in IPL 2026: these are his figures'},
  unsold: {short: 'Unsold 2026', long: 'Unsold at the 2026 auction'},
  new:    {short: 'New', long: 'New to the auction list this year'},
  idle:   {short: 'No 2026 games', long: 'In a 2026 squad without playing a match'},
};

function showStat(card){
  if (!card) return;
  const st = card.status && CARD_STATUS[card.status];
  $('#statName').textContent = card.name;
  $('#statSub').textContent = st ? st.short : [card.franchise, card.season_year].filter(Boolean).join(' · ');
  $('#statBody').innerHTML = st && card.status !== 'played'
    ? `<div class="note">${esc(st.long)}.</div>` : cardStatHtml(card);
  $('#statOverlay').classList.remove('hide');
}

function hideStat(e){
  if (e && e.target !== e.currentTarget) return;
  $('#statOverlay').classList.add('hide');
}

/* --- the field wheel: this site's signature device (see style.css for the why) ---------
   A cricket field drawn as a fielding map / wagon wheel, used as real UI rather than
   decoration: one marker per SEAT, set evenly around the boundary the way a captain sets
   a field, filled when the seat is taken. Lives here rather than in rooms-setup.js because
   the same object serves the lobby at 300px and a room list row at 34px. */

const FORMAT_SEATS = {final: 2, cup: 4, league: 10, auction: 10};

function fieldWheel(seats, filled, opts){
  const o = opts || {};
  const cx = 100, cy = 100, R = 88;
  let spokes = '', dots = '';
  for (let i = 0; i < seats; i++){
    // Start at the top and go clockwise, so seat 1 is always at 12 o'clock however many
    // seats there are -- a field that re-centres itself as the format changes reads as a
    // different diagram rather than the same one gaining fielders.
    const a = (-90 + i * 360 / seats) * Math.PI / 180;
    const x = cx + R * Math.cos(a), y = cy + R * Math.sin(a);
    const on = i < filled;
    spokes += `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(2)}" y2="${y.toFixed(2)}"
      class="wheel-spoke${on ? ' on' : ''}"/>`;
    // Staggered entry: the field "sets" one fielder at a time instead of all at once.
    dots += `<circle cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="${on ? 6.5 : 5}"
      class="wheel-dot${on ? ' on' : ''}" style="animation-delay:${(i * 45)}ms"/>`;
  }
  const chrome = o.mini ? '' : `
    <circle cx="100" cy="100" r="52" class="wheel-inner"/>
    <line x1="88" y1="78" x2="112" y2="78" class="wheel-crease"/>
    <line x1="88" y1="122" x2="112" y2="122" class="wheel-crease"/>
    <rect x="95" y="76" width="10" height="48" rx="1" class="wheel-pitch"/>`;
  return `<svg viewBox="0 0 200 200" class="wheel${o.mini ? ' wheel-mini' : ''}" aria-hidden="true">
    <defs><radialGradient id="wheelGrass" cx="50%" cy="42%">
      <stop offset="0%" stop-color="rgba(51,160,209,.10)"/>
      <stop offset="100%" stop-color="rgba(5,11,26,0)"/>
    </radialGradient></defs>
    <circle cx="100" cy="100" r="88" class="wheel-grass"/>
    <circle cx="100" cy="100" r="88" class="wheel-rope"/>
    ${spokes}${chrome}${dots}
  </svg>`;
}


/* --- tips ---------------------------------------------------------------------------------
   UPI rather than a hosted platform: this site's visitors are overwhelmingly IPL fans, i.e.
   overwhelmingly in India, where UPI is the default way money moves and a platform button
   is friction plus a cut. It also needs no backend at all, which matters here -- the API is
   stateless and serverless (A62), so a real payments integration would mean secrets, a
   webhook route and a table, for something a link and an image do.

   SET THIS to a real VPA to switch the feature on. While it is empty every entry point stays
   hidden rather than showing a half-built panel or, worse, a QR nobody owns. The QR itself is
   a committed static file generated by `tools/make_upi_qr.py` -- a VPA never changes, so
   generating it per request (or shipping a QR library to the browser) would be work done
   forever to produce the same bytes. */
const UPI_ID = 'mishrakoustav01-1@okaxis';
const UPI_PAYEE = 'Fine Leg XI';

function tipsEnabled(){ return !!UPI_ID; }

// `upi://pay` opens the payer's own UPI app directly. No amount is set: this is a tip, so
// the payer decides, and a fixed amount would need one QR per amount.
function upiLink(){
  return `upi://pay?pa=${encodeURIComponent(UPI_ID)}`
       + `&pn=${encodeURIComponent(UPI_PAYEE)}&cu=INR`;
}

function ensureTipChrome(){
  if (document.getElementById('tipOverlay')) return;
  const el = document.createElement('div');
  el.id = 'tipOverlay';
  el.className = 'card-overlay hide';
  el.setAttribute('onclick', 'closeTipModal(event)');
  el.innerHTML = `
    <div class="scorecard-shell tip-frame">
      <div class="scorecard-frame">
        <div class="tip-hero">
          <div class="tip-eyebrow">Support Fine Leg XI</div>
          <div class="tip-title">Buy me a ball</div>
          <p class="tip-sub">This runs on a database, a host and a domain, paid for by one
            person. Anything you send covers those. Everything you can play today stays
            free — a tip buys you no advantage, just keeps the lights on.</p>
        </div>
        <div class="tip-body">
          <img class="tip-qr" src="/static/upi-qr.png" alt="UPI QR code" width="188" height="188">
          <div class="tip-id">
            <span class="tip-id-label">UPI ID</span>
            <code id="tipUpiId">${UPI_ID}</code>
            <button class="act" onclick="copyUpiId(this)">Copy</button>
          </div>
          <a class="act lead tip-open" href="${upiLink()}">Open your UPI app</a>
          <p class="tip-note">Scan on a laptop, or tap to open your UPI app on a phone.</p>
        </div>
      </div>
      <div class="scorecard-close"><button class="act" onclick="closeTipModal()">Close</button></div>
    </div>`;
  document.body.appendChild(el);
}

function openTipModal(){
  if (!tipsEnabled()) return;
  ensureTipChrome();
  document.getElementById('tipOverlay').classList.remove('hide');
}

function closeTipModal(e){
  if (e && e.target !== e.currentTarget) return;   // a click inside the frame stays open
  const el = document.getElementById('tipOverlay');
  if (el) el.classList.add('hide');
}

function copyUpiId(ctrl){
  navigator.clipboard.writeText(UPI_ID)
    .then(() => slip('UPI ID copied.'))
    .catch(() => slip(UPI_ID));   // same fallback shape copyLink/copyRoomCode already use
}

/* --- promos [A354] -------------------------------------------------------------------------
   One popup for two jobs: what a pass adds, opened by a locked control a player pressed, and
   where to go next, offered once after a game is finished. A pressed control always opens its
   card; an unprompted card (a "nudge") obeys every rule in promoMayNudge, because a popup
   nobody asked for is only welcome at the end of something:
     - at most one unprompted card per visit;
     - never to a visitor who arrived from another site (a search landing is the page Google
       judges, and AdSense reviews), so only after moving around the site;
     - once seen, a pass card rests PROMO_SNOOZE_DAYS and a "next game" card never returns;
     - a pass card never reaches a pass holder, nor anybody before it is known who they are.
   Never on the Almanack, articles or history pages: none of them calls a nudge. */
const PROMO_STORE_KEY = 'iplegends_promo_v1';        // {key: ms until it may show again, or -1: never}
const PROMO_VISIT_KEY = 'iplegends_promo_visit';     // sessionStorage: a nudge showed this visit
const PROMO_SNOOZE_DAYS = 7;
const PROMO_DELAY_MS = 1800;

// What every pass adds, one line each. Each line names a feature that exists (A310-A314,
// A319, A331, A345); a card leads with its own moment and lists these beneath it.
const PASS_PERKS = [
  ['🏏', 'Career boosts: a second ceiling spin, one release survived, faster focus work'],
  ['💾', 'Five careers kept on your account, and every league match watched ball by ball'],
  ['🏟️', 'Pro rooms for everyone you invite: house rules, a second legend, Run it back'],
  ['🎨', 'Six metallic team colours and the Pass edition career card'],
  ['🔁', 'What-if swaps on any real IPL match since 2008'],
];

// The moments a locked control opens, by key. Title and lead only: the rest is shared.
const PASS_MOMENTS = {
  'career-watch': {kicker: 'Watch every match', title: 'Every ball of your season',
    lead: 'With a pass, every league match of your career plays ball by ball, not just the playoffs and the big moments.'},
  'career-keep': {kicker: 'Keep this career', title: 'Five careers, any device',
    lead: 'This career lives in this browser only. A pass keeps up to five on your account, opens them on any device, and starts a club dynasty.'},
  'career-end': {kicker: 'Your career is over', title: 'Start a dynasty',
    lead: 'With a pass, your next career joins a club dynasty: titles, eras and legends that carry from one career to the next, and five careers kept on your account.'},
  'room-pro': {kicker: 'Pro room', title: 'One pass, the whole room',
    lead: 'The host\'s pass makes it a Pro room, and everyone in it gets the perks: house rules, a second legend each, three trades, Run it back, and voice chat in a room joined by code.'},
  'room-watch': {kicker: 'Host without playing', title: 'Run the auction, free a seat',
    lead: 'In a Pro room the host can run the auction without a franchise, and anyone with the link can watch the bidding, every squad and every match.'},
  'room-rules': {kicker: 'House rules', title: 'Your auction, your rules',
    lead: 'In a Pro room the host sets the clocks, trades, retentions, purse, squad size, overseas places, eras and rival bidding.'},
  'kit': {kicker: 'Pass colours', title: 'Wear a metallic kit',
    lead: 'Rose gold, bronze, crimson, midnight, aurora and obsidian come with a pass, and stay yours even after it ends.'},
  'whatif': {kicker: 'What if?', title: 'Rewrite any IPL match',
    lead: 'Take a player out of either side and bring in any player-season since 2008. The engine plays it and gives you the odds.'},
};

function promoStore(){
  try { return JSON.parse(localStorage.getItem(PROMO_STORE_KEY) || '{}') || {}; }
  catch(e){ return {}; }
}
function promoRemember(key, until){
  const s = promoStore(); s[key] = until;
  try { localStorage.setItem(PROMO_STORE_KEY, JSON.stringify(s)); } catch(e){ /* blocked storage */ }
}
function promoShownThisVisit(){
  try { return sessionStorage.getItem(PROMO_VISIT_KEY) === '1'; } catch(e){ return false; }
}

// A visit that began on another site: the referrer names a different origin. No referrer
// (a bookmark, a typed address, the installed app) is not a landing from search.
function promoFromAway(ref, origin){
  if (!ref) return false;
  try { return new URL(ref).origin !== origin; } catch(e){ return false; }
}

// Whether an unprompted card may show now. `pass` cards need to know who is looking.
function promoMayNudge(key, pass, now){
  if (document.querySelector('.promo')) return false;
  if (promoShownThisVisit()) return false;
  const until = promoStore()[key];
  if (until === -1 || (typeof until === 'number' && until > now)) return false;
  if (promoFromAway(document.referrer, location.origin)) return false;
  if (pass){
    if (typeof ME === 'undefined' || ME === null) return false;
    if (ME.premium) return false;
  }
  return true;
}

// An unprompted card, after PROMO_DELAY_MS so the screen it follows is read first. Once
// shown it is remembered: a pass card for PROMO_SNOOZE_DAYS, a next-game card for good.
function promoNudge(key, card, pass){
  setTimeout(() => {
    if (!promoMayNudge(key, pass, Date.now())) return;
    try { sessionStorage.setItem(PROMO_VISIT_KEY, '1'); } catch(e){ /* blocked storage */ }
    promoRemember(key, pass ? Date.now() + PROMO_SNOOZE_DAYS * 864e5 : -1);
    promoOpen(card);
  }, PROMO_DELAY_MS);
}

function promoClose(){
  const el = document.querySelector('.promo');
  if (el) el.remove();
}

// A card: {kind: 'pass'|'next', kicker, title, lead, perks?, passes?, tiles?, crest?}.
function promoOpen(card){
  promoClose();
  const el = document.createElement('div');
  el.className = `promo promo-${card.kind}`;
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.setAttribute('aria-labelledby', 'promoTitle');
  const perks = (card.perks || []).map(([i, t]) =>
    `<li><span class="promo-ico" aria-hidden="true">${i}</span><span>${esc(t)}</span></li>`).join('');
  const tiles = (card.tiles || []).map(t => `
      <a class="promo-tile${t.crest ? ' crest-' + esc(t.crest) : ''}" href="${esc(t.href)}">
        <span class="promo-tile-ico" aria-hidden="true">${t.icon || ''}</span>
        <b>${esc(t.title)}</b><span>${esc(t.text)}</span><i>${esc(t.go || 'Play')} →</i></a>`).join('');
  el.innerHTML = `<div class="promo-box">
      <button class="promo-x" type="button" aria-label="Close" onclick="promoClose()">✕</button>
      <div class="promo-head">
        <div class="promo-glow" aria-hidden="true"></div>
        <div class="promo-kicker">${card.kind === 'pass' ? '★ ' : ''}${esc(card.kicker)}</div>
        <h2 class="promo-title" id="promoTitle">${esc(card.title)}</h2>
        <p class="promo-lead">${esc(card.lead)}</p>
      </div>
      ${perks ? `<div class="promo-body"><div class="promo-label">Every pass also gives you</div>
        <ul class="promo-perks">${perks}</ul></div>` : ''}
      ${tiles ? `<div class="promo-tiles">${tiles}</div>` : ''}
      ${card.kind === 'pass' ? `<div class="promo-passes" id="promoPasses">
        <a class="promo-pass" href="/premium"><b>See the passes</b><span>from ₹99</span></a></div>
        <p class="promo-fine">Paid by UPI, once. Switched on by hand when the payment is checked.
        The daily challenge, the puzzles, the draft, the auction, seasons and joining any room stay free.</p>` : ''}
      <div class="promo-foot"><button class="act quiet" type="button" onclick="promoClose()">Not now</button></div>
    </div>`;
  el.addEventListener('click', e => { if (e.target === el) promoClose(); });
  document.body.appendChild(el);
  const first = el.querySelector('.promo-tile, .promo-pass');
  if (first) first.focus();
  if (card.kind === 'pass') promoLoadPasses();
}

// The prices and the Founder count, read when the card opens -- never on page load. If the
// request fails the card keeps its plain "See the passes" link.
async function promoLoadPasses(){
  let data;
  try { data = await api('/api/premium'); } catch(e){ return; }
  const box = document.getElementById('promoPasses');
  if (!box || !data || !data.passes) return;
  const live = data.passes.filter(p => !p.unavailable);
  if (!live.length) return;
  box.innerHTML = live.map(p => promoPassTile(p)).join('');
}

function promoPassTile(p){
  const ends = p.ends_on ? `until ${new Date(p.ends_on + 'T00:00:00').toLocaleDateString('en-IN', {day: 'numeric', month: 'short', year: 'numeric'})}` : 'never ends';
  const left = p.limit != null ? `<em>${p.left} of ${p.limit} left</em>` : '';
  return `<a class="promo-pass pm-${esc(p.kind)}" href="/premium#pass-${esc(p.kind)}">
    <b>${esc(p.name)}</b><span class="promo-price">₹${p.rupees}</span><span>${esc(ends)}</span>${left}</a>`;
}

// A locked control's card: always opens, because the player asked.
function passPromo(moment){
  const m = PASS_MOMENTS[moment];
  if (!m) return;
  promoOpen({kind: 'pass', ...m, perks: PASS_PERKS});
}

// The same card unprompted, under every nudge rule.
function passNudge(moment){
  const m = PASS_MOMENTS[moment];
  if (m) promoNudge('pass:' + moment, {kind: 'pass', ...m, perks: PASS_PERKS}, true);
}

// Where to go after each finished game. Inline on the finish screen and, once per device,
// as a card. Tiles only link to things that exist, and never back to the game just played.
const UP_NEXT = {
  season: [
    {icon: '🔨', title: 'Run an auction', text: 'Ten franchises, one purse each. Bid for your twelve.', href: '/auction', go: 'Bid'},
    {icon: '🌟', title: 'Build a career', text: 'One player, real seasons, every choice yours.', href: '/career', go: 'Start'},
    {icon: '👥', title: 'Draft with friends', text: 'A room, a snake draft, one league to win.', href: '/rooms?play=draft', go: 'Open a room'},
  ],
  auction: [
    {icon: '🌟', title: 'Build a career', text: 'One player, real seasons, every choice yours.', href: '/career', go: 'Start'},
    {icon: '👥', title: 'Auction with friends', text: 'Bid against people, not just the computer.', href: '/rooms?play=auction', go: 'Open a room'},
    {icon: '📅', title: "Today's daily challenge", text: 'One match, one target, everyone on the same board.', href: '/daily', go: 'Play'},
  ],
  daily: [
    {icon: '🧩', title: "Today's puzzles", text: 'Five quick daily puzzles and one streak.', href: '/puzzles', go: 'Play'},
    {icon: '🃏', title: 'Draft a season', text: 'Twelve picks, fourteen matches, a title.', href: '/draft', go: 'Draft'},
    {icon: '🌟', title: 'Build a career', text: 'One player, real seasons, every choice yours.', href: '/career', go: 'Start'},
  ],
};
const UP_NEXT_TITLE = {
  season: 'Season done. What next?',
  auction: 'Squad built. What next?',
  daily: "Today's challenge done. What next?",
};

function upNextHtml(from){
  const tiles = UP_NEXT[from];
  if (!tiles) return '';
  return `<div class="upnext"><div class="upnext-head">Up next</div>
    <div class="upnext-tiles">${tiles.map(t => `
      <a class="upnext-tile" href="${esc(t.href)}"><span class="promo-tile-ico" aria-hidden="true">${t.icon}</span>
        <b>${esc(t.title)}</b><span>${esc(t.text)}</span><i>${esc(t.go)} →</i></a>`).join('')}</div></div>`;
}

// The once-per-device card after a finished game.
function upNextNudge(from){
  if (!UP_NEXT[from]) return;
  promoNudge('next:' + from, {kind: 'next', kicker: 'Up next', title: UP_NEXT_TITLE[from],
    lead: 'There is more on Fine Leg XI than the game you just played.', tiles: UP_NEXT[from]}, false);
}

if (typeof document !== 'undefined')
  document.addEventListener('keydown', e => { if (e.key === 'Escape') promoClose(); });
/* --- end promos ------------------------------------------------------------------------- */

// Written by JS rather than sitting in ten copies of the markup, so an unset UPI_ID means
// it simply never appears. Deliberately NOT joined into the About/FAQ/Terms/Privacy row
// with a separator -- those are legal boilerplate you scan past, and sharing their row made
// this read as a fifth one. It is the only thing in the footer that DOES something, so it
// gets its own line and looks like a button.
function mountTipFooterLink(){
  if (!tipsEnabled()) return;
  document.querySelectorAll('.imprint').forEach(imp => {
    if (imp.querySelector('.tip-foot')) return;
    const row = document.createElement('div');
    row.className = 'tip-foot-row';
    row.innerHTML = `
      <button type="button" class="tip-foot" onclick="openTipModal()">
        <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.4"/>
          <path d="M4.6 4.1a9 9 0 0 1 0 7.8M11.4 4.1a9 9 0 0 0 0 7.8"/></svg>
        Support this project
      </button>`;
    imp.insertBefore(row, imp.firstChild);
  });
}

document.addEventListener('DOMContentLoaded', mountTipFooterLink);

// The shared nav is identical markup on every page (tools.shell), so which link is the
// current page is decided here, from the path: each link names the paths it owns.
// --- crests ---------------------------------------------------------------------------------
// The API hands out a crest as a URL (web/crests.py decides which, per franchise and
// season). Its team colours live in crests.css as `.crest-KEY`, KEY being the file name's
// stem -- so any element given crestClass(url) can use var(--team), var(--team-deep) and
// var(--team-ink) without a second lookup table here.
const KIND_SHORT = {batter: 'BAT', bowler: 'BOWL', allrounder: 'AR', keeper: 'WK'};
function crestKey(url){
  const m = url && url.match(/\/crests\/([A-Z]+)-[0-9a-f]+\.webp$/);
  return m ? m[1] : null;
}
function crestClass(url){ const k = crestKey(url); return k ? 'crest-' + k : ''; }
// A crest image, or -- for a side that is no single franchise, e.g. your own drafted one --
// the fallback the caller passes, so a missing crest never leaves an empty hole.
function crestImg(url, cls = 'crest-img', fallback = ''){
  return url ? `<img class="${cls}" src="${url}" alt="" loading="lazy">` : fallback;
}

// --- team kits [A151] -----------------------------------------------------------------------
//
// A drafted twelve is a mix of franchises, so it has no crest; it wears a kit instead -- a
// team name, a 1-3 letter monogram and a colour from the palette `/api/meta` serves (web/
// kit.py). Each colour carries the same three shades a crest does (--team, --team-deep,
// --team-ink), so anything tinted by a crest can be tinted by a kit through kitStyle().
//
// Your own kit lives in this browser and, when you are signed in, on your account -- the
// account copy wins, since it is the one that follows you between devices. It never goes
// into a draft state: that string is the replay contract and a saved game's identity.

const KIT_STORE_KEY = 'iplegends_kit_v1';

// Every user-typed string drawn as markup goes through this -- a team name is data.
function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
}

// [A252] The short form of a player's name for tight spots -- the live crease, a phone
// scorecard, the auction feed: the first name cut to its initial, everything after it
// kept ("Wanindu Hasaranga" -> "W Hasaranga", "Quinton de Kock" -> "Q de Kock"). A name
// that already leads with initials ("MS Dhoni", "AB de Villiers") or is one word is left
// alone. Derived, never stored: the full name is the only one anybody maintains.
function shortName(name){
  const s = String(name == null ? '' : name).trim();
  const words = s.split(/\s+/);
  if (words.length < 2 || /^[A-Z]{1,4}$/.test(words[0])) return s;
  return words[0][0] + ' ' + words.slice(1).join(' ');
}

// The full name on a wide screen and the short one on a phone (style.css .nm-full/.nm-short),
// both escaped. Where the two are the same there is nothing to swap.
function nameSwap(name){
  const full = esc(name), short = esc(shortName(name));
  return full === short ? full
    : `<span class="nm-full">${full}</span><span class="nm-short">${short}</span>`;
}

function kitPalette(){ return (META && META.kits) || []; }
function kitColour(key){
  const p = kitPalette();
  return p.find(c => c.key === key) || p[0] || null;
}
function kitStyle(kit){
  const c = kit && kitColour(kit.colour);
  return c ? `--team:${c.team};--team-deep:${c.deep};--team-ink:${c.ink}` : '';
}
function kitBadge(kit, cls = ''){
  if (!kit) return '';
  const pass = kitColour(kit.colour)?.premium ? ' kit-premium' : '';
  return `<span class="kit-badge${pass} ${cls}" style="${kitStyle(kit)}" title="${esc(kit.name)}"
    >${esc(kit.monogram)}</span>`;
}
// [A314] May this viewer choose a pass colour? With a pass, or when the kit already wears
// it (a lapsed pass never strips a kit). The server decides; this only draws the lock.
function kitColourOpen(c, wearing){
  if (!c.premium) return true;
  const me = (typeof ME !== 'undefined') ? ME : null;
  return !!(me && me.premium) || c.key === wearing;
}

function localKit(){
  try { const k = JSON.parse(localStorage.getItem(KIT_STORE_KEY)); return k && k.name ? k : null; }
  catch(e){ return null; }
}

// The kit your drafted side wears: your account's, else this browser's, else the default.
function myKit(){
  const me = (typeof ME !== 'undefined') ? ME : null;
  return (me && me.kit) || localKit() || (META && META.kit_default)
    || {name: 'Your eleven', monogram: 'YOU', colour: 'gold'};
}

// Only a kit you actually chose -- never the default. A room gives a seat with no kit of its
// own a distinct default, which beats every such seat arriving as a gold 'YOU'.
function savedKit(){
  const me = (typeof ME !== 'undefined') ? ME : null;
  return (me && me.kit) || localKit();
}

async function saveMyKit(kit){
  try { localStorage.setItem(KIT_STORE_KEY, JSON.stringify(kit)); } catch(e){ /* private mode */ }
  const me = (typeof ME !== 'undefined') ? ME : null;
  if (me && me.account_id){
    const saved = await api('/api/account/kit', {method:'PUT',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify(kit)});
    me.kit = saved;
    document.dispatchEvent(new Event('kitchange'));
    return saved;
  }
  document.dispatchEvent(new Event('kitchange'));
  return kit;
}

// Called once you are known to be signed in: an account that has never had a kit takes
// the one this browser already has, so choosing one before signing up is not lost.
function syncKitToAccount(){
  const me = (typeof ME !== 'undefined') ? ME : null;
  const local = localKit();
  if (!me || !me.account_id || me.kit || !local) return;
  api('/api/account/kit', {method:'PUT', headers:{'Content-Type':'application/json'},
    body: JSON.stringify(local)}).then(k => { me.kit = k; }).catch(() => {});
}

// The monogram a name suggests -- web/kit.py `initials`, mirrored only to pre-fill the
// editor as you type; the server decides what is accepted.
function kitInitials(name){
  const words = String(name).split(/\s+/).map(w => w.replace(/[^A-Za-z0-9]/g, '')).filter(Boolean);
  if (!words.length) return 'XI';
  return (words.length > 1 ? words.map(w => w[0]).join('') : words[0]).toUpperCase().slice(0, 3);
}

// A modal to choose a kit. `onSave(kit)` does the saving and may throw -- its message is
// shown and the editor stays open. Returns nothing; closes itself on success.
function openKitEditor({kit, title, note, onSave}){
  closeKitEditor();
  const cur = {...(kit || myKit())};
  // The monogram follows the name as you type until you edit it yourself -- a default kit's
  // 'YOU' counts as untouched, and so does a saved one that is still just its initials.
  const isDefault = META && META.kit_default && cur.name === META.kit_default.name
    && cur.monogram === META.kit_default.monogram;
  let monoTouched = !isDefault && cur.monogram !== kitInitials(cur.name);
  const el = document.createElement('div');
  el.id = 'kitEditor';
  el.className = 'kit-editor';
  el.innerHTML = `
    <div class="kit-editor-back"></div>
    <div class="kit-editor-panel" role="dialog" aria-label="Your team kit">
      <div class="kit-editor-head"><b></b><button class="kit-editor-x" aria-label="Close">Close</button></div>
      <div class="kit-preview"></div>
      <label class="room-label" for="kitName">Team name</label>
      <input id="kitName" class="room-input" maxlength="24" autocomplete="off">
      <label class="room-label" for="kitMono">Monogram</label>
      <input id="kitMono" class="room-input kit-mono-input" maxlength="3" autocomplete="off">
      <span class="room-label">Colour</span>
      <div class="kit-swatches">${kitPalette().filter(c => !c.premium).map(c =>
        `<button class="kit-swatch" data-colour="${c.key}" title="${c.label}" aria-label="${c.label}"
          style="--team:${c.team};--team-deep:${c.deep}"></button>`).join('')}</div>
      <span class="room-label kit-pass-label">Pass colours</span>
      <div class="kit-swatches">${kitPalette().filter(c => c.premium).map(c => {
        const open = kitColourOpen(c, cur.colour);
        return `<button class="kit-swatch kit-swatch-pass${open ? '' : ' locked'}" data-colour="${c.key}"
          title="${c.label}${open ? '' : ' (comes with a pass)'}" aria-label="${c.label}${open ? '' : ', comes with a pass'}"
          style="--team:${c.team};--team-deep:${c.deep}"></button>`; }).join('')}</div>
      <p class="room-note kit-note"></p>
      <div class="actions"><button class="act lead kit-save">Save kit</button></div>
    </div>`;
  el.querySelector('.kit-editor-head b').textContent = title || 'Your team kit';
  el.querySelector('.kit-note').textContent = note || '';
  const name = el.querySelector('#kitName'), mono = el.querySelector('#kitMono');
  name.value = cur.name; mono.value = cur.monogram;
  const paint = () => {
    el.querySelector('.kit-preview').innerHTML =
      `<div class="kit-preview-card" style="${kitStyle(cur)}">${kitBadge(cur, 'kit-badge-lg')}
        <div><b>${esc(cur.name || ' ')}</b><em>${esc(kitColour(cur.colour)?.label || '')}</em></div></div>`;
    el.querySelectorAll('.kit-swatch').forEach(b =>
      b.classList.toggle('sel', b.dataset.colour === cur.colour));
  };
  name.oninput = () => {
    cur.name = name.value;
    if (!monoTouched){ cur.monogram = kitInitials(cur.name); mono.value = cur.monogram; }
    paint();
  };
  mono.oninput = () => {
    mono.value = mono.value.toUpperCase().replace(/[^A-Z0-9]/g, '');
    cur.monogram = mono.value; monoTouched = true; paint();
  };
  el.querySelectorAll('.kit-swatch').forEach(b => b.onclick = () => {
    if (b.classList.contains('locked')){
      passPromo('kit');        // [A354]
      return;
    }
    cur.colour = b.dataset.colour; paint();
  });
  el.querySelector('.kit-editor-back').onclick = closeKitEditor;
  el.querySelector('.kit-editor-x').onclick = closeKitEditor;
  el.querySelector('.kit-save').onclick = async (e) => {
    const btn = e.currentTarget;
    const k = {name: cur.name.trim().replace(/\s+/g, ' '), monogram: cur.monogram, colour: cur.colour};
    if (!k.name){ slip('Give your team a name.'); return; }
    if (!k.monogram){ slip('A monogram needs at least one letter.'); return; }
    btn.disabled = true;
    try { await onSave(k); closeKitEditor(); }
    catch(err){ slip(err.message); btn.disabled = false; }
  };
  document.body.appendChild(el);
  document.addEventListener('keydown', kitEditorKey);
  paint();
  name.focus();
}
function kitEditorKey(e){ if (e.key === 'Escape') closeKitEditor(); }
function closeKitEditor(){
  const el = document.getElementById('kitEditor');
  if (el) el.remove();
  document.removeEventListener('keydown', kitEditorKey);
}

// A strip naming a drafted side by its kit, with an edit button where it is the viewer's
// own to change. Used on the finished draft (solo and daily) and in a room's lobby.
function kitStripHtml(kit, label, onEdit){
  return `<div class="kit-strip" style="${kitStyle(kit)}">${kitBadge(kit)}
    <div class="kit-strip-text"><em>${esc(label)}</em><b>${esc(kit.name)}</b></div>
    ${onEdit ? `<button class="kit-strip-edit" onclick="${onEdit}">Edit kit</button>` : ''}</div>`;
}

// Your own kit, for solo and the daily. Saved to your account when signed in, else here.
function editMyKit(){
  const me = (typeof ME !== 'undefined') ? ME : null;
  openKitEditor({
    kit: myKit(),
    note: me && me.account_id ? 'Saved to your account, so it follows you to any device.'
      : 'Saved in this browser. Sign in and it goes with you to any device.',
    onSave: saveMyKit,
  });
}

// One badge for any side, in order of what it genuinely is: a real franchise's crest, a
// drafted side's kit, or -- for a side that has neither -- a colour hashed from its name.
function sideBadge(side, cls = ''){
  if (side && side.crest) return `<img class="team-crest ${cls}" src="${side.crest}" alt="">`;
  if (side && side.kit) return kitBadge(side.kit, cls);
  const short = String((side && (side.short || side.name)) || '?');
  let h = 0;
  for (let i = 0; i < short.length; i++) h = (h * 33 + short.charCodeAt(i)) >>> 0;
  return `<span class="team-badge ${cls}" style="background:hsl(${h % 360} 60% 52%)">${esc(short.slice(0, 2).toUpperCase())}</span>`;
}

// `path` defaults to the page's own; the season page passes '/auction' for an auction's
// season, which lives at /season but belongs to the auction [A148].
// Whether a nav link's `data-match` ("/draft /season") covers this path: an exact match or
// anything beneath it. One predicate for both bars, and pure so it can be tested [A186].
// A token that starts with '=' matches that path alone, never what lies beneath it: the
// Almanack bar's own front page must not light on every one of its eight hundred pages [A383].
function navMatches(spec, path){
  return spec.split(' ').some(m => m.startsWith('=') ? path === m.slice(1)
                                                     : path === m || path.startsWith(m + '/'));
}

function markCurrentNav(path = location.pathname){
  document.querySelectorAll('.topnav-links a[data-match], .pznav a[data-match]').forEach(a => {
    const on = navMatches(a.dataset.match, path);
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    // A bar that scrolls sideways on a phone must show where you are, not leave the current
    // page half off the edge. Set on the bar itself: scrollIntoView would also scroll the page.
    if (on && a.closest('.pznav-in')){
      const bar = a.closest('.pznav-in');
      bar.scrollLeft = a.offsetLeft - (bar.clientWidth - a.offsetWidth) / 2;
    }
  });
}
markCurrentNav();


// --- installable app -----------------------------------------------------------------------
//
// Registered from `common.js` because every page loads it, so the worker is picked up
// wherever a visitor happens to land rather than only on the home page.
//
// Registered at '/sw.js' and NOT '/static/sw.js', which is not a tidiness preference: a
// worker's scope is its own directory, so one served from /static could only ever control
// /static and would never see a page request at all.
// iOS gets the button revealed on load, since the event that reveals it elsewhere never
// arrives there -- and hidden once the app is actually running standalone, where offering
// to install it again is nonsense.
window.addEventListener('load', () => {
  if (alreadyInstalled()) return;
  if (isIOS()) document.querySelectorAll('[data-install]').forEach(el => el.classList.remove('hide'));
});

if ('serviceWorker' in navigator){
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      // Not worth telling anyone about. Without a worker the site behaves exactly as it
      // always has -- it simply cannot be installed.
    });
  });
}

// Chrome and Edge fire this instead of showing their own prompt, so the invitation has to
// be ours. Captured rather than acted on: firing it unprompted is the pattern browsers
// added this event to stop.
let INSTALL_PROMPT = null;
window.addEventListener('beforeinstallprompt', e => {
  e.preventDefault();
  INSTALL_PROMPT = e;
  document.querySelectorAll('[data-install]').forEach(el => el.classList.remove('hide'));
});
window.addEventListener('appinstalled', () => {
  INSTALL_PROMPT = null;
  document.querySelectorAll('[data-install]').forEach(el => el.classList.add('hide'));
});

// iOS never fires `beforeinstallprompt` and has no programmatic install at all -- the only
// route is Share > Add to Home Screen, so there it is instructions or nothing.
function isIOS(){
  return /iP(hone|ad|od)/.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

function alreadyInstalled(){
  return window.matchMedia('(display-mode: standalone)').matches
    || window.navigator.standalone === true;
}

async function installApp(btn){
  if (INSTALL_PROMPT){
    INSTALL_PROMPT.prompt();
    try { await INSTALL_PROMPT.userChoice; } catch(e){ /* dismissed */ }
    INSTALL_PROMPT = null;
    return;
  }
  if (isIOS()){
    slip('In Safari: tap Share, then "Add to Home Screen".');
    return;
  }
  slip('Use your browser menu — look for "Install" or "Add to Home Screen".');
}

// [A344] Social. A username anywhere on a board links to that player's page, and a board
// remembers whether this browser last looked at Everyone or Following (a per-viewer
// convenience, so localStorage, and the page works without it).
function playerHref(username){ return '/u/' + encodeURIComponent(username); }

function playerLink(username, inner){
  return `<a class="player-link" href="${playerHref(username)}">${inner == null ? esc(username) : inner}</a>`;
}

const BOARD_SCOPE_KEY = 'iplegends_board_scope';
function boardScope(){
  try { return localStorage.getItem(BOARD_SCOPE_KEY) === 'following' ? 'following' : 'everyone'; }
  catch(e){ return 'everyone'; }
}
function setBoardScope(scope){
  try { localStorage.setItem(BOARD_SCOPE_KEY, scope); } catch(e){ /* blocked storage */ }
}

function boardScopeTabs(scope, onPick){
  return `<div class="board-scope" role="tablist">
    <button class="board-scope-b${scope === 'everyone' ? ' sel' : ''}" onclick="${onPick}('everyone')">Everyone</button>
    <button class="board-scope-b${scope === 'following' ? ' sel' : ''}" onclick="${onPick}('following')">Following</button>
  </div>`;
}

/* --- room seats [A373] ----------------------------------------------------------------------
 *
 * A seat id is the only proof of which seat you hold (A233), and it lives on this device
 * alone, never in a link. It used to live in ONE slot (`iplegends_room`), which is also
 * where a watcher's id goes -- so pressing Back, being refused a fresh join ("already
 * started"), and pressing Watch overwrote the seat for good. That happened in four of the
 * five full rooms of 11-12 December 2026. Seats are now also kept per room here, written
 * only once the server has confirmed the id is a seat, and never by watching. */
const ROOM_SEATS_KEY = 'iplegends_room_seats';
const ROOM_SEATS_KEEP_MS = 3 * 24 * 3600 * 1000;    // a room lives a day (ROOM_TTL_HOURS)
const ROOM_SEATS_MAX = 12;

function roomSeats(){
  let all;
  try { all = JSON.parse(localStorage.getItem(ROOM_SEATS_KEY) || '{}') || {}; }
  catch(e){ all = {}; }
  const now = Date.now();
  for (const code of Object.keys(all)){
    const s = all[code];
    if (!s || !s.pid || !(now - (s.at || 0) < ROOM_SEATS_KEEP_MS)) delete all[code];
  }
  return all;
}

function rememberSeat(code, pid){
  if (!code || !pid) return;
  const all = roomSeats();
  const known = all[code] && all[code].pid === pid;
  all[code] = {pid, at: Date.now()};
  // Newest first, and only so many: an old room is never worth crowding a new one out.
  const keep = Object.entries(all).sort((a, b) => b[1].at - a[1].at).slice(0, ROOM_SEATS_MAX);
  try { localStorage.setItem(ROOM_SEATS_KEY, JSON.stringify(Object.fromEntries(keep))); }
  catch(e){ /* storage off: resuming simply won't work, as before */ }
  return !known;
}

function forgetSeat(code){
  const all = roomSeats();
  if (!(code in all)) return;
  delete all[code];
  try { localStorage.setItem(ROOM_SEATS_KEY, JSON.stringify(all)); } catch(e){}
}

function seatFor(code){
  const s = code ? roomSeats()[code] : null;
  return s ? s.pid : null;
}

// The seat this device holds in `code`, if the server still has it: {pid, room}, else null.
// A seat the room no longer has is forgotten; a failed request keeps it (a blip is not
// evidence the seat is gone).
async function liveSeat(code){
  const pid = seatFor(code);
  if (!pid) return null;
  let room;
  try { room = await api(`/api/rooms/${code}?player_id=${encodeURIComponent(pid)}`, {retry: false}); }
  catch(e){
    if (e.status === 404) forgetSeat(code);
    return null;
  }
  if (!room.players.some(p => p.player_id === pid)){ forgetSeat(code); return null; }
  return {pid, room};
}
/* --- end room seats ------------------------------------------------------------------------ */

/* --- announcements strip [A380] ------------------------------------------------------------
   The newest post from /announcements, in one line under the top bar, on the reading pages
   only: never on a game screen, where it would take room on a phone mid-game. Read from a
   small JSON the CDN keeps for five minutes, so a new post reaches every page without
   rewriting any of them. Closing it remembers the post, so it comes back only for the next
   one; a post older than NEWS_MAX_AGE_DAYS is not news. */
const NEWS_PATHS = /^\/(?:$|almanack(?:\/|$)|seasons(?:\/|$)|teams(?:\/|$)|articles(?:\/|$)|guides(?:\/|$)|puzzles$|records$|about$|faq$|ipl-auction-2027$)/;
const NEWS_SEEN_KEY = 'iplegends_news_seen_v1';
const NEWS_MAX_AGE_DAYS = 30;
const NEWS_KINDS = {new: 'New', improved: 'Improved', fixed: 'Fixed', notice: 'Notice'};

function newsStripWanted(path){ return NEWS_PATHS.test(path); }

// The post to show, or null: the newest one, unless it was closed, is too old, or is the page
// being read. `now` in ms, `seen` the slug last closed.
function newsToShow(data, path, seen, now){
  const post = data && Array.isArray(data.posts) ? data.posts[0] : null;
  if (!post || !post.slug || !post.path || !post.title) return null;
  if (post.slug === seen || path === post.path) return null;
  const age = (now - Date.parse(post.date + 'T00:00:00Z')) / 86400000;
  if (!(age <= NEWS_MAX_AGE_DAYS)) return null;
  return post;
}

function newsStripHtml(post){
  const kind = NEWS_KINDS[post.kind] || 'News';
  return `<a class="news-link" href="${esc(post.path)}"><span class="news-kind news-${esc(post.kind)}">${kind}</span>`
    + `<b>${esc(post.title)}</b><span class="news-more">Read &rarr;</span></a>`
    + `<button type="button" class="news-close" aria-label="Close this announcement">&times;</button>`;
}

async function mountNewsStrip(){
  if (!newsStripWanted(location.pathname)) return;
  const nav = document.querySelector('nav.topnav');
  if (!nav || document.querySelector('.news-strip')) return;
  let data;
  try {
    const r = await fetch('/announcements/latest.json');
    if (!r.ok) return;
    data = await r.json();
  } catch(e){ return; }
  let seen = null;
  try { seen = localStorage.getItem(NEWS_SEEN_KEY); } catch(e){}
  const post = newsToShow(data, location.pathname, seen, Date.now());
  if (!post) return;
  const el = document.createElement('div');
  el.className = 'news-strip';
  el.setAttribute('role', 'region');
  el.setAttribute('aria-label', 'Latest announcement');
  el.innerHTML = newsStripHtml(post);
  el.querySelector('.news-close').addEventListener('click', () => {
    try { localStorage.setItem(NEWS_SEEN_KEY, post.slug); } catch(e){}
    el.remove();
  });
  nav.insertAdjacentElement('afterend', el);
}
document.addEventListener('DOMContentLoaded', mountNewsStrip);
/* --- end announcements strip --------------------------------------------------------------- */
