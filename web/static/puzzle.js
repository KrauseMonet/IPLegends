// What every puzzle game shares [A183]: where its progress is kept, how a streak is counted,
// how a player's name is searched, and how a result is shared. Bingo and Guess the Player
// each had (or would have had) their own copy of these; a third would have been a third place
// for A130's streak rule to drift, so they live here.
//
// Nothing here knows about a particular game. A game passes its own storage key and its own
// text, and keeps its own rules.

// A shared link has to work for whoever reads it, so it names the real site rather than
// whatever host this page happens to be on (A129).
const PZ_ORIGIN = SITE_ORIGIN;
const PZ_JSON = {'Content-Type': 'application/json'};

// --- storage: one JSON object per game, in this browser only ------------------------------

function pzStore(key){
  try { return JSON.parse(localStorage.getItem(key) || '{}') || {}; }
  catch(e){ return {}; }
}
function pzSave(key, patch){
  try { localStorage.setItem(key, JSON.stringify(Object.assign(pzStore(key), patch))); }
  catch(e){ /* private window, quota: the game still plays, it just will not resume */ }
}

// --- streak -------------------------------------------------------------------------------
// A streak is not broken until a day has actually been MISSED (A130): playing yesterday and
// not yet today leaves it alive, because nothing has been lost, only not yet extended. And
// "consecutive" means the next calendar DAY, not the next day-of-month.

function pzDayNum(iso){ return Math.round(Date.parse(iso + 'T00:00:00Z') / 86400000); }

function pzStreaks(days, todayIso){
  const set = new Set(days.map(pzDayNum));
  const today = pzDayNum(todayIso);
  let cur = 0, d = set.has(today) ? today : today - 1;
  while (set.has(d)){ cur++; d--; }
  let best = 0, run = 0, prev = null;
  for (const n of [...set].sort((a, b) => a - b)){
    run = prev !== null && n === prev + 1 ? run + 1 : 1;
    best = Math.max(best, run); prev = n;
  }
  return {cur, best};
}
// --- end streak

// The line under a daily's tabs. `kind` is what finishing means in this game ("grid",
// "puzzle"), so the nudge reads right.
function pzStreakHtml(days, todayIso, kind){
  const {cur, best} = pzStreaks(days, todayIso);
  if (!cur) return best ? `Best streak: ${best} days.` : '';
  const s = `Streak: <b>${cur}</b> day${cur === 1 ? '' : 's'}.`;
  return days.includes(todayIso) ? s : `${s} Finish today's ${kind} to keep it.`;
}

// --- names --------------------------------------------------------------------------------

function pzNorm(s){
  return s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
          .replace(/[^a-z0-9 ]/g, ' ').trim();
}

let PZ_PLAYERS = null;
async function pzPlayers(){
  if (!PZ_PLAYERS){
    const list = await api('/api/puzzles/players');
    // [A252] Either name finds him: the one shown, or the archive's initials form.
    PZ_PLAYERS = list.map(p => ({id: p.id, name: p.name,
                                 forms: [p.name, p.aka].filter(Boolean)
                                   .map(n => pzNorm(n).split(/\s+/))}));
  }
  return PZ_PLAYERS;
}

// The best eight matches for what was typed, each token a prefix of some word of the name,
// a surname match ranking first. `whyNot(p)` returns a reason a player cannot be chosen
// ("on the grid", "tried here"), or '' -- those are listed but disabled, so the player can
// see WHY a name will not go in rather than wondering where it went. `active` is the first
// choosable one.
// One of a player's clubs: its crest with the short code printed under it, because the
// crests cannot be told apart at puzzle size and a hover title never shows on a phone.
// `c` is {crest, code, name}; `extra` adds a class (Guess the Player's "shared"). [A336]
function pzClubHtml(c, size, extra){
  const cls = extra ? ' ' + extra : '';
  const name = esc(c.name || c.code || '');
  const code = esc(c.code || (c.name || '').slice(0, 3));
  const img = c.crest
    ? `<img class="gp-club${cls}" src="${esc(c.crest)}" alt="" width="${size}" height="${size}">` : '';
  return `<span class="gp-tag${cls}" title="${name}">${img}<b>${code}</b></span>`;
}

// A player's clubs from a puzzle response. `clubs` carries the codes; a response from before
// A336 has only crest URLs, which still draw, without a code.
function pzClubsHtml(p, size){
  const clubs = p.clubs && p.clubs.length ? p.clubs : (p.crests || []).map(u => ({crest: u}));
  return clubs.map(c => pzClubHtml(c, size)).join('');
}

function pzMatches(query, whyNot){
  const q = pzNorm(query);
  if (!q || !PZ_PLAYERS) return {list: [], active: 0};
  const toks = q.split(/\s+/);
  const scored = [];
  for (const p of PZ_PLAYERS){
    let best = -1;
    for (const words of p.forms){
      let score = 0;
      for (const t of toks){
        const k = words.findIndex(w => w.startsWith(t));
        if (k < 0){ score = -1; break; }
        score += k === words.length - 1 ? 0 : 1;      // a surname match ranks first
      }
      if (score >= 0 && (best < 0 || score < best)) best = score;
    }
    if (best >= 0) scored.push({p, score: best});
  }
  scored.sort((a, b) => a.score - b.score || a.p.name.localeCompare(b.p.name));
  const list = scored.slice(0, 8).map(x => ({p: x.p, why: whyNot ? whyNot(x.p) : ''}));
  const active = Math.max(0, list.findIndex(x => !x.why));
  return {list, active};
}

// The result list's markup, shared so both games' pickers look and behave alike. `pick` is
// the name of the global function a click calls with the person id.
function pzResultsHtml(m, pick, emptyNote){
  if (!m.list.length) return `<li class="bg-none">${emptyNote}</li>`;
  return m.list.map((x, k) => `<li><button class="${k === m.active ? 'act-row' : ''}"
      ${x.why ? 'disabled' : ''} onclick="${pick}('${esc(x.p.id)}')">${esc(x.p.name)}${
      x.why ? `<em>${x.why}</em>` : ''}</button></li>`).join('');
}

// --- sharing ------------------------------------------------------------------------------
// The text is the server's, never assembled here, so its wording cannot drift from the
// scoring (A129). The ladder: the phone's share sheet, then the clipboard, then showing the
// text so it can still be copied by hand.

async function pzShare(text, copied){
  if (!text){ slip('Finish it first.'); return; }
  if (navigator.share){
    try { await navigator.share({text}); return; }
    catch(e){ if (e && e.name === 'AbortError') return; }    // closing the sheet is not an error
  }
  try { await navigator.clipboard.writeText(text); slip(copied || 'Result copied. It has no names in it, so post it anywhere.'); }
  catch(e){ slip(text); }
}

async function pzCopyLink(url){
  try { await navigator.clipboard.writeText(url); slip('Link copied.'); }
  catch(e){ slip(url); }
}

// --- ranking [A188] -----------------------------------------------------------------------
// A signed-in player's finished DAILY is sent to the server as its moves, never as a score: the
// server replays them and records what it computes. Signed out, every game plays as before and
// simply is not ranked -- the page says so, with the way to fix it.

async function pzSignedIn(){
  if (typeof ME === 'undefined') return false;
  if (ME === null){ try { await loadMe(); } catch(e){ return false; } }
  return !!(ME && ME.account_id);
}

const PZ_GAME_NAMES = {bingo: 'Bingo', guess: 'Guess the Player', xi: 'Name the XI',
                       common: 'Common Ground', trio: 'Three to Make', overall: 'Overall'};

// A time TAKEN, rounded down as every share line does (game.ground.clock, game.trio.clock).
function pzFmtTime(ms){
  const s = Math.floor(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// One board row. `overall` rows carry a per-game share; a game's own rows carry what it found.
function pzBoardRowHtml(r, game){
  const side = {short: r.username, name: r.username, kit: r.kit};
  let note = '';
  if (game === 'overall') note = `${r.played} game${r.played === 1 ? '' : 's'}`;
  else if (game === 'common') note = `${r.found}/${r.total}${r.solved && r.elapsed_ms != null ? ' · ' + pzFmtTime(r.elapsed_ms) : ''}`;
  else if (game === 'bingo') note = `${r.found}/${r.total}`;
  else if (game === 'xi') note = `${r.found}/${r.total}`;
  else if (game === 'guess') note = r.solved ? `${r.wrong + 1} guess${r.wrong ? 'es' : ''}` : 'not found';
  // Three to Make ranks on distance, so its number column is the distance, not points [A196].
  else if (game === 'trio') note = r.distance == null ? 'out of time'
    : `${r.elapsed_ms != null ? pzFmtTime(r.elapsed_ms) : ''}${r.bonus ? ' · rarity ' + r.bonus : ''}`;
  return `<div class="pzb-row${r.you ? ' you' : ''}${r.rank <= 3 ? ' top' : ''}">
    <span class="pzb-rank">${r.rank}</span>${sideBadge(side, 'pzb-badge')}
    <span class="pzb-name">${playerLink(r.username)}${r.you ? ' <em>you</em>' : followMiniHtml(r.username)}</span>
    <span class="pzb-note">${esc(note)}</span><b class="pzb-pts">${game === 'trio'
      ? (r.distance == null ? '–' : r.distance === 0 ? 'exact' : '±' + Number(r.distance).toLocaleString('en-IN'))
      : r.points}</b></div>`;
}

function pzBoardHtml(data, signedIn, scope){
  const game = data.game;
  const following = scope === 'following';
  // [A344] Signed in, a board can show just you and the players you follow.
  const tabs = signedIn ? boardScopeTabs(scope, 'pzPickScope') : '';
  const head = `<div class="pzb-head"><span>${esc(data.label)} · today</span>
    <em>${data.finished ? data.finished + (following ? ' you follow' : ' finished') : ''}</em></div>${tabs}`;
  if (!data.rows.length)
    return head + `<div class="pzb-empty">${following
      ? 'Nobody you follow has finished this today. Find players to follow from your <a href="/profile">profile</a>.'
      : `Nobody has finished ${game === 'overall' ? 'a puzzle' : 'this one'} today yet.
      ${signedIn ? 'Yours could be the first name here.' : 'Sign in and yours could be the first.'}`}</div>`;
  const rows = data.rows.map(r => pzBoardRowHtml(r, game)).join('');
  const me = data.me ? `<div class="pzb-gap">⋯</div>${pzBoardRowHtml(data.me, game)}` : '';
  return head + rows + me;
}

let PZ_BOARD_LAST = null;     // the last board drawn, so a tab can redraw it [A344]

async function pzLoadBoard(game, targetSel, date){
  const el = $(targetSel);
  if (!el) return null;
  PZ_BOARD_LAST = {game, targetSel, date};
  const signedIn = await pzSignedIn();
  const scope = signedIn ? boardScope() : 'everyone';
  if (signedIn) FOLLOWING_SET = await followingLoad();      // [A382] the rows' Follow buttons
  const params = [date ? 'date=' + date : '', scope === 'following' ? 'scope=following' : '']
    .filter(Boolean).join('&');
  try {
    const data = await api(`/api/puzzles/board/${game}${params ? '?' + params : ''}`);
    el.innerHTML = pzBoardHtml(data, signedIn, scope);
    return data;
  } catch(e){ el.innerHTML = ''; return null; }       // a board that will not load must not hide the result
}

function pzPickScope(scope){
  setBoardScope(scope);
  if (PZ_BOARD_LAST) pzLoadBoard(PZ_BOARD_LAST.game, PZ_BOARD_LAST.targetSel, PZ_BOARD_LAST.date);
}

// After a daily is finished: record it if signed in, say how it ranked, and show the board.
// `body` is the game's moves for /api/puzzles/submit. Idempotent on the server, so a reload of a
// finished page simply reports the result that was already recorded.
// One id per browser, shared with the daily challenge (same key): what a signed-out player's
// picks are counted under for rarity. It ranks nobody -- clearing the browser mints a new one,
// which is exactly why a signed-out result is never on a board.
const PZ_DEVICE_KEY = 'iplegends_daily_device';
function pzDeviceId(){
  let id = null;
  try { id = localStorage.getItem(PZ_DEVICE_KEY); } catch(e){ /* blocked storage */ }
  if (!/^[0-9a-f]{32}$/.test(id || '')){
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    id = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
    try { localStorage.setItem(PZ_DEVICE_KEY, id); } catch(e){ /* a per-visit id then */ }
  }
  return id;
}

// How rare the player's picks were. Until a slot has enough voters there is nothing to say, and
// the panel says when there will be rather than showing a zero that reads like a verdict.
// `tiebreak` is for Three to Make, where rarity is not added to anything and only orders a tie.
function pzRarityHtml(r, tiebreak){
  if (!r) return '';
  if (!r.enough)
    return `<div class="pzy-note">Rarity scoring starts once ${r.min_voters} players have finished today's
      puzzle. ${r.voters} so far.</div>`;
  const scored = r.picks.filter(p => p.share !== null).sort((a, b) => a.share - b.share);
  const rare = scored.slice(0, 3).map(p => `<span><b>${esc(p.name)}</b> ${Math.round(p.share * 100)}%</span>`).join('');
  const head = tiebreak ? `<i>Rarity</i><b>${r.bonus}</b><span>breaks a tie with anyone as close</span>`
    : `<i>Rarity</i><b>+${r.bonus}</b><span>for picks few others made</span>`;
  return `<div class="pzy"><div class="pzy-head">${head}</div>${rare ? `<div class="pzy-rare"><i>Your rarest</i>${rare}</div>` : ''}</div>`;
}

let PZ_RANK_ARGS = null;
// Somebody who finished while signed out and signs in on the same page is ranked right then.
document.addEventListener('signedin', () => { if (PZ_RANK_ARGS) pzRankDaily(...PZ_RANK_ARGS); });

// A signed-out finish is still COUNTED toward rarity (Bingo and Name the XI; Guess the Player has
// no picks), under this browser's id. It is never ranked.
async function pzCountPicks(game, body){
  if (game === 'guess') return null;
  try {
    const r = await api('/api/puzzles/picks', {method: 'POST', retry: true,
      headers: Object.assign({'X-Daily-Device': pzDeviceId()}, PZ_JSON),
      body: JSON.stringify(Object.assign({game}, body))});
    return r.rarity;
  } catch(e){ return null; }
}

async function pzRankDaily(game, body, date){
  const rankEl = $('#pzRank');
  if (!rankEl) return;
  PZ_RANK_ARGS = [game, body, date];
  const rarEl = $('#pzRarity');
  if (!(await pzSignedIn())){
    rankEl.innerHTML = `<div class="pzr-note">Sign in to be ranked on today's board.
      <button class="act minor" onclick="openAuthModal('login')">Sign in</button></div>`;
    pzLoadBoard(game, '#pzBoard', date);
    const rar = await pzCountPicks(game, body);
    if (rarEl) rarEl.innerHTML = pzRarityHtml(rar);
    return;
  }
  try {
    const r = await api('/api/puzzles/submit', {method: 'POST', retry: true,
      headers: Object.assign({'X-Daily-Device': pzDeviceId()}, PZ_JSON),
      body: JSON.stringify(Object.assign({game}, body))});
    rankEl.innerHTML = `<div class="pzr-chip"><i>Today's rank</i><b>#${r.rank}</b> of ${r.of}
      <span>${r.points} pts${r.bonus ? ` · ${r.score} + ${r.bonus} rarity` : ''}${r.recorded ? '' : ' · already recorded'}</span></div>`
      + pzResetHtml(game, body.seed);
    if (rarEl) rarEl.innerHTML = pzRarityHtml(r.rarity);
  } catch(e){
    rankEl.innerHTML = `<div class="pzr-note">${esc(e.message)}</div>` + pzResetHtml(game, body.seed);
  }
  pzLoadBoard(game, '#pzBoard', date);
}

// --- an admin's replay [A195] -------------------------------------------------------------
// An admin may discard their own result at today's puzzle and play it again, as the daily
// challenge already lets them. The server decides who may (`/api/puzzles/reset` is a 404 to
// anybody else), so the button showing is a convenience and nothing more.
//
// The page's own game registers where it keeps today's moves and how to start it again,
// because a replay has to forget BOTH copies: the server's result, and this browser's saved
// guesses -- otherwise the page would resume the finished game it just discarded. Common
// Ground's `anonDone` goes too, since it would otherwise refuse the ranked attempt (A190).
// The finished day stays in the streak: it was finished.

let PZ_RESET = null;
function pzOnReset(key, reload){ PZ_RESET = {key, reload}; }

function pzResetHtml(game, seed){
  if (!PZ_RESET || typeof ME === 'undefined' || !ME || !ME.is_admin) return '';
  return `<button class="act minor pzr-reset" onclick="pzReset(this, '${game}', ${Number(seed)})">Replay today · admin</button>`;
}

async function pzReset(ctrl, game, seed){
  if (!confirm("Discard your result at this puzzle and play it again? Your place on today's board goes with it.")) return;
  ctrl.disabled = true;
  try {
    await api('/api/puzzles/reset', {method: 'POST', retry: true, headers: PZ_JSON,
      body: JSON.stringify({game, seed})});
  } catch(e){ ctrl.disabled = false; slip(e.message); return; }
  pzSave(PZ_RESET.key, {daily: null, anonDone: null});
  PZ_RANK_ARGS = null;
  ['#pzRank', '#pzRarity', '#pzBoard'].forEach(sel => { const el = $(sel); if (el) el.innerHTML = ''; });
  slip('Result discarded. It is yours to play again.');
  PZ_RESET.reload();
}

// --- the daily games, the archive, and the one-time nudge [A339] ---------------------------
//
// Every daily game, in hub order, by the storage key it keeps its progress under (the same
// keys the hub reads). The archive page and the nudge below are the only readers here.
const PZ_DAILIES = [
  {key: 'iplegends_bingo_v1', game: 'bingo', name: 'Bingo', path: '/bingo',
   blurb: 'Fill a 3×3 grid with players who fit both the row and the column. Nine guesses.'},
  {key: 'iplegends_guess_v1', game: 'guess', name: 'Guess the Player', path: '/guess',
   blurb: 'One mystery IPL player and eight guesses, each telling you how close you are.'},
  {key: 'iplegends_cground_v1', game: 'common', name: 'Common Ground', path: '/common',
   blurb: 'Two players, four minutes: name everyone who was a teammate of both.'},
  {key: 'iplegends_xi_v1', game: 'xi', name: 'Name the XI', path: '/xi',
   blurb: 'A famous match with the names blanked out. Name the side from the scorecard.'},
  {key: 'iplegends_trio_v1', game: 'trio', name: 'Three to Make', path: '/trio',
   blurb: 'One target, ninety seconds: three players whose figures add up to it.'},
];

// A daily seed opened outside today's tab (from the archive) is practice: it counts toward no
// streak and no board. It is remembered in the game's own store as an archive day, so the
// archive can show it played.
function pzAfterFinish(key, puzzle, mode, fresh){
  if (mode !== 'daily' && puzzle.daily && puzzle.date){
    const done = pzStore(key).archive || [];
    if (!done.includes(puzzle.date)) pzSave(key, {archive: done.concat(puzzle.date).sort().slice(-400)});
  }
  if (mode === 'daily' && fresh) setTimeout(pzOfferUntried, PZ_OFFER_DELAY_MS);
}

// The line above an unplayed puzzle that came from a link: a shared practice puzzle, or a past
// daily from the archive.
function pzSentHtml(puzzle, tail){
  return puzzle.daily
    ? `From the archive: <b>${esc(puzzle.label)}</b>. It counts toward no streak or board.`
    : `Somebody sent you <b>${esc(puzzle.label)}</b>. ${tail}`;
}

// After a fresh daily finish, once per device per game: a game this browser has never opened.
// "Never opened" is a game with nothing saved at all, since every game saves on load -- which
// is also why the game just finished can never be offered: it has saved its own finish.
const PZ_OFFERED_KEY = 'iplegends_try_offered_v1';
const PZ_OFFER_DELAY_MS = 1800;

function pzUntried(){
  const offered = pzStore(PZ_OFFERED_KEY).keys || [];
  return PZ_DAILIES.find(g => !offered.includes(g.key)
                              && !Object.keys(pzStore(g.key)).length) || null;
}

function pzOfferUntried(){
  const g = pzUntried();
  if (!g || document.querySelector('.pz-try')) return null;
  pzSave(PZ_OFFERED_KEY, {keys: (pzStore(PZ_OFFERED_KEY).keys || []).concat(g.key)});
  const el = document.createElement('div');
  el.className = 'pz-try';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.setAttribute('aria-labelledby', 'pzTryTitle');
  el.innerHTML = `<div class="pz-try-box">
      <div class="over-line">Another daily puzzle</div>
      <h2 class="pz-try-title" id="pzTryTitle">Try ${esc(g.name)}</h2>
      <p>${esc(g.blurb)}</p>
      <div class="actions"><a class="act lead" href="${g.path}">Play today's</a>
        <button class="act" type="button" onclick="pzTryClose()">Not now</button></div>
    </div>`;
  el.addEventListener('click', e => { if (e.target === el) pzTryClose(); });
  document.body.appendChild(el);
  el.querySelector('.act.lead').focus();
  return g.key;
}

function pzTryClose(){
  const el = document.querySelector('.pz-try');
  if (el) el.remove();
}

if (typeof document !== 'undefined')
  document.addEventListener('keydown', e => { if (e.key === 'Escape') pzTryClose(); });
