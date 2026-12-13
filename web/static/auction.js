// The auction floor. [A136]
//
// The whole auction lives in the server's state string (web/auction_session.py) and the
// URL hash carries it, exactly like the draft. This file only draws and animates: every
// price, every rule and every computer bid comes back from the server, and the computer
// teams' limits never do -- the page sees the bidding, as a real auction room would.
//
// Two bidding styles over one engine: LIVE raises one step at a time against a countdown,
// LIMIT names a maximum and lets the auctioneer bid up to it. The server treats them
// identically (a clicker's last bid is exactly a maximum), so switching mid-auction is safe.

// [A139] The same floor serves an auction ROOM: room.html sets window.AUCTION_ROOM before
// loading this file, and room.js supplies `roomAuctionPost` (the network) and
// `roomAuctionDeadline` (the server's clock). The differences are all here, behind this flag:
// a room's moves go to /api/rooms/{code}/auction/*, its countdown is the server's deadline
// and never passes a lot for you, and a room's floor waits on other people.
const AUCTION_ROOM = !!window.AUCTION_ROOM;

// Ratings are always shown on the auction floor. On the room page room.js already defines
// `effectiveDraftMode` for the draft, so this one is only installed where it is alone.
if (!AUCTION_ROOM) window.effectiveDraftMode = () => 'stat';

// Team colours are no longer picked here: they are derived from each crest and served as
// `.crest-KEY` classes in crests.css (tools.build_crests), and an auction franchise's short
// code IS its crest key. The crest image itself comes from META.crests, through
// `teamCrestUrl`, which lives in squadsheet.js since A376 (the season page draws the sheet
// without loading this file).
const FRANCHISES = [
  ['CSK', 'Chennai Super Kings'], ['MI', 'Mumbai Indians'],
  ['RCB', 'Royal Challengers Bengaluru'], ['KKR', 'Kolkata Knight Riders'],
  ['RR', 'Rajasthan Royals'], ['DC', 'Delhi Capitals'], ['SRH', 'Sunrisers Hyderabad'],
  ['PBKS', 'Punjab Kings'], ['GT', 'Gujarat Titans'], ['LSG', 'Lucknow Super Giants'],
];
const LIVE_SECONDS = 8;
const STYLE_KEY = 'iplegends_auction_style';
const FORMAT_KEY = 'iplegends_auction_format';

let A = null;              // the last AuctionOut drawn
let CHOSEN_TEAM = null;
let BID_STYLE = 'live';
let FORMAT = 'mini';       // 'mini' = 2027 [A297]; 'mega' = retentions and RTM [A138]; 'open' = none
let RETAIN = [];           // pool indexes picked, in the order picked (the slab order)
let RETAIN_SEASON = {};    // person_id -> the pool index of the season showing for him
// [A363] Before a room's bidding a retention already made can be reopened and changed.
let EDITING_RETAIN = false;
let LIMIT = null;          // the limit being composed, in lakh
let BUSY = false;
let COUNTDOWN = null;
let TWELVE = null;         // [11 order indexes..., impact index] being edited
let TWELVE_SEL = null;     // position in TWELVE the user tapped, awaiting a swap

try { BID_STYLE = localStorage.getItem(STYLE_KEY) || 'live'; } catch(e) {}
try { FORMAT = localStorage.getItem(FORMAT_KEY) || 'mini'; } catch(e) {}

// --- money -----------------------------------------------------------------------------

function cr(lakh){
  if (lakh == null) return '—';
  return lakh >= 100 ? `₹${(lakh / 100).toFixed(2).replace(/\.?0+$/, '')} cr` : `₹${lakh}L`;
}
function increment(p){ return p < 100 ? 5 : p < 200 ? 10 : p < 300 ? 20 : 25; }
function stepUp(p){ return p + increment(p); }
function stepDown(p, floor){
  // the largest ladder price below p, never under floor
  let q = floor;
  while (stepUp(q) < p) q = stepUp(q);
  return q;
}

function chip(short, big){
  const url = teamCrestUrl(short);
  return `<span class="auc-chip crest-${short}${big ? ' big' : ''}">${
    url ? `<img src="${url}" alt="">` : ''}${short}</span>`;
}

// One franchise button, for the solo setup screen and an auction room's lobby alike.
function franchiseButton(s, name, attrs, inner){
  const url = teamCrestUrl(s);
  return `<button class="auc-fr crest-${s}" ${attrs}>
    ${url ? `<img class="auc-fr-crest" src="${url}" alt="">` : ''}
    <b>${s}</b>${inner ?? `<span>${name}</span>`}</button>`;
}

// --- setup -------------------------------------------------------------------------------

function renderSetup(){
  $('#aucFranchises').innerHTML = FRANCHISES.map(([s, name]) =>
    franchiseButton(s, name, `data-team="${s}" onclick="chooseTeam('${s}')" title="${name}"`)
  ).join('');
  setBidStyle(BID_STYLE);
  setFormat(FORMAT);
  show('aucSetup');
}

function chooseTeam(s){
  CHOSEN_TEAM = s;
  document.querySelectorAll('.auc-fr').forEach(b => b.classList.toggle('sel', b.dataset.team === s));
  $('#aucStartBtn').disabled = false;
}

function setBidStyle(style){
  BID_STYLE = style;
  try { localStorage.setItem(STYLE_KEY, style); } catch(e) {}
  // The setup screen's choice and the floor's own switch are the same setting.
  document.querySelectorAll('.room-choice[data-style]').forEach(b =>
    b.classList.toggle('sel', b.dataset.style === style));
  if (A && A.phase === 'bid') renderBidControls();
}

// [A297] What the setup screen says for each format.
const FORMAT_INTRO = {
  mini: ['IPL 2027 mini auction · 16 December',
         'The real retained squads and the money each franchise has left, and the BCCI\'s ' +
         'own list of 282 players in its own sets, at their real reserve prices. No ratings: ' +
         'you get each player\'s 2026 figures, or his Syed Mushtaq Ali Trophy, league and T20I ' +
         'figures if he has none, and the judging is yours.'],
  mega: ['Mega auction · 19 seasons in one room',
         '₹120 crore. Eighteen players. Every lot is one real season of one player, drawn at ' +
         'random, so the Kohli on offer might be 2016 or 2022. Nine franchises bid against you, ' +
         'and then your twelve play the season against them.'],
};
FORMAT_INTRO.open = FORMAT_INTRO.mega;

function setFormat(format){
  FORMAT = format;
  try { localStorage.setItem(FORMAT_KEY, format); } catch(e) {}
  document.querySelectorAll('#aucFormatChoices .room-choice').forEach(b =>
    b.classList.toggle('sel', b.dataset.format === format));
  const intro = FORMAT_INTRO[format] || FORMAT_INTRO.mega;
  if ($('#aucKicker')) { $('#aucKicker').textContent = intro[0]; $('#aucLede').textContent = intro[1]; }
}

// [A341] With friends: a room with the auction type chosen here ('open' is a room's 'auction').
function auctionWithFriends(){
  location.href = '/rooms?play=auction&game=' + (FORMAT === 'open' ? 'auction' : FORMAT);
}

function startAuction(ctrl){
  if (!CHOSEN_TEAM) return;
  busyClick(ctrl, 'Opening the room…', async () => {
    const d = await api('/api/auction', {method: 'POST', retry: true, headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify({team: CHOSEN_TEAM, mega: FORMAT === 'mega',
                                                               mini: FORMAT === 'mini'})});
    await apply(d, false);
  });
}

// --- screens -------------------------------------------------------------------------------

function show(id){
  // A room page carries only the floor, the fill round, the twelve and the wait panel.
  ['aucSetup', 'aucRetain', 'aucPreRetain', 'aucFloor', 'aucFill', 'aucTrade', 'aucAccel', 'aucTwelve', 'aucWait',
   'aucDone'].forEach(s => {
    const el = $('#' + s);
    if (el) el.classList.toggle('hide', s !== id);
  });
}

async function apply(d, animate){
  const prev = A;
  stopCountdown();
  stopPhaseClock();
  // The address bar carries the single-player auction's state. A room's URL is the room.
  if (!AUCTION_ROOM) history.replaceState(null, '', '#' + d.state);
  closeRtm();
  if (animate && prev && prev.phase === 'bid') await animateFrom(prev, d);
  else if (animate && prev && (isRtm(prev.phase) || prev.phase === 'rtm_watch'))
    await stampAfterRtm(prev, d);
  A = d;
  if (!d.pre_auction) EDITING_RETAIN = false;
  renderPauseBar(d);
  renderPreBar(d);
  renderFinishBar(d);                                                               // [A377]
  if (window.renderAccelBar) window.renderAccelBar(d);                            // [A370]
  // [A232] The hammer has fallen for the last time: the morning-after paper, once, as it
  // happens. A reload does not repeat it; the button on the twelve screen opens it again.
  if (prev && !squadsFull(prev) && squadsFull(d)) openAuctionReport(reportUrl());
  // [A141] A legend you claimed but another person's franchise had the better season of.
  if (d.retention_lost && d.retention_lost.length && !(prev && prev.retention_lost
      && prev.retention_lost.length)) d.retention_lost.forEach(m => slip(m));
  const editing = d.pre_auction && EDITING_RETAIN && (d.phase === 'wait' || d.phase === 'gate');
  if (d.phase === 'retain' || (editing && d.retention_pool && d.retention_pool.length)){
    renderRetain(); show('aucRetain');
  }
  else if (d.phase === 'preretain' || (editing && d.pre_retain)){
    renderPreRetain(); show('aucPreRetain');                                       // [A350]
  }
  else if (finishedNow(d) && !DONE_WATCH){ renderDone(); show('aucDone'); }        // [A377]
  else if (d.phase === 'bid' || isRtm(d.phase) || d.phase === 'rtm_watch'){
    const entering = $('#aucFloor').classList.contains('hide');
    show('aucFloor'); renderFloor();
    if (d.phase === 'bid' && opensSet(prev, d)) showSetCard(d.lot);
    // On a phone the masthead fills the first screen; bring the lot itself into view.
    if (entering && STACKED_DRAFT.matches) $('.auc-lotbar').scrollIntoView({block: 'start'});
    if (isRtm(d.phase)) openRtm();
  }
  else if (d.phase === 'fill'){ show('aucFill'); renderFill(); }
  else if (d.phase === 'trade' || d.phase === 'pretrade'){ show('aucTrade'); renderTrade(); }
  else if ((d.phase === 'accel_gate' || d.phase === 'nominate') && window.renderAccel){
    show('aucAccel'); window.renderAccel(d, prev);                                 // [A370]
  }
  else if (d.phase === 'wait' || d.phase === 'complete' || d.phase === 'gate'){
    renderWait(); show('aucWait');
  }
  else { renderTwelve(); show('aucTwelve'); }
  announceTrades(d);
}

// --- the animation between two server responses ----------------------------------------------
//
// Only what changed is played: the new bids on the lot you are in, and if that lot has
// just been decided, its hammer. Lots decided without you (a set you skipped, a player you
// could not buy) go straight into the feed rather than making you watch them.

function saleKey(s){ return s.round + ':' + s.lot; }
// Your own franchise's row. Not "the human team": in a room several teams are people.
function yourTeam(d){ return d.teams.find(t => t.short === d.you) || d.teams.find(t => t.human); }
// [A345] Watching a room: no franchise of your own, so the side panel follows a team of your
// choosing (a person's, until you click another), fetched on demand rather than carried in
// every poll.
let WATCH_TEAM = null, WATCH_SQUAD = null, WATCH_KEY = null;
function watching(){ return !!(AUCTION_ROOM && window.roomIsWatching && window.roomIsWatching()); }
function watchedTeam(d){
  return d.teams.find(t => t.short === WATCH_TEAM) || d.teams.find(t => t.human) || d.teams[0];
}
function followTeam(short){
  if (WATCH_TEAM === short) return;
  WATCH_TEAM = short; WATCH_SQUAD = null; WATCH_KEY = null;
  SQUAD_SEEN = new Set();
  if (A) renderSide();
}
async function loadWatchSquad(d, t){
  const key = `${t.short}:${t.players}:${t.purse}`;
  const draw = () => renderSquad({...d, squad: WATCH_SQUAD || [], you: t.short, brief: null,
                                  squad_size: t.size || d.squad_size}, t);
  draw();
  if (key === WATCH_KEY) return;
  WATCH_KEY = key;
  try {
    const r = await api(window.roomAuctionSquadUrl(t.short), {retry: false});
    if (WATCH_TEAM !== null && r.team !== WATCH_TEAM && r.team !== watchedTeam(A).short) return;
    WATCH_SQUAD = r.squad;
    if (A) draw();
  } catch(e){ WATCH_KEY = null; }   // tried again with the next update
}
function isRtm(phase){ return phase === 'rtm_use' || phase === 'rtm_match' || phase === 'rtm_raise'; }

// Once a Right to Match question is answered the lot is decided: show its hammer, which
// now carries who ended up with the player, without replaying bidding already watched.
// A lot still being decided (use -> match) is not in `recent` yet, so nothing stamps early.
async function stampAfterRtm(prev, next){
  const sale = next.recent.find(s => s.lot === prev.lot.lot && s.round === prev.lot.round);
  if (sale) await stamp(sale, isRecord(sale, prev));
}

async function animateFrom(prev, next){
  const lot = prev.lot;
  const sameLot = next.lot && next.lot.lot === lot.lot && next.lot.round === lot.round;
  const stillOpen = next.phase === 'bid' && sameLot;
  let bids, sale = null;
  if ((isRtm(next.phase) || next.phase === 'rtm_watch') && sameLot){
    // The hammer came down and a Right to Match question followed: play the bidding that
    // got there before the question opens, rather than jumping straight to the price.
    bids = next.bids;
  } else if (stillOpen){
    bids = next.bids;
  } else {
    sale = next.recent.find(s => s.lot === lot.lot && s.round === lot.round);
    bids = sale ? sale.bids : [];
  }
  const fresh = bids.slice(prev.bids.length);
  await playBids(fresh, bids.slice(0, prev.bids.length));
  if (sale) await stamp(sale, isRecord(sale, prev));
  else if (stillOpen && fresh.length) announceBid(next.leader, next.price);
}

function sleep(ms){ return new Promise(r => setTimeout(r, ms)); }

async function playBids(bids, before = []){
  if (!bids.length) return;
  const shown = before.slice();
  // A lot averages ~30 bids: the whole exchange plays in about two seconds however long
  // it is, a quick patter for a long war and a readable beat for a short one.
  const step = Math.max(55, Math.min(320, 2200 / bids.length));
  $('#aucPriceLabel').textContent = 'Current bid';
  let lastSound = 0;
  for (const b of bids){
    shown.push(b);
    setPrice(b.price);
    setLeader(b.team, true);
    renderTrail(shown, true);
    markRoom(shown, b.team, true);
    // A long war would machine-gun the speaker; a knock every ~90ms reads as a rattle.
    const now = performance.now();
    if (now - lastSound > 90 || b.team === (A && A.you)){
      play('bid', b.team === (A && A.you));
      lastSound = now;
    }
    await sleep(step);
  }
}

function setPrice(p){
  const el = showPrice(p);
  el.classList.remove('bump'); void el.offsetWidth; el.classList.add('bump');
}
function showPrice(p){
  const el = $('#aucPrice');
  el.textContent = cr(p);
  priceTier(el, p);
  return el;
}

// --- the bidding war ----------------------------------------------------------------------
//
// Presentation only: everything here reads bids the server already decided, and it runs
// inside playBids' two-second budget rather than adding time after it [A146].

// A price's colour rises with it, so a ₹25 cr war does not look like a ₹30L sale. The same
// scale colours the sold feed, which makes the big buys stand out when scanning it.
const PRICE_TIERS = [[2000, 'tier-hot'], [1000, 'tier-high']];   // lakh: ₹20 cr, ₹10 cr
function tierOf(p){ const t = p == null ? null : PRICE_TIERS.find(([at]) => p >= at); return t ? t[1] : ''; }
function priceTier(el, p){
  el.classList.remove('tier-high', 'tier-hot');
  const t = tierOf(p);
  if (t) el.classList.add(t);
}

// Swap an element's team colours: `.crest-KEY` classes carry --team/--team-deep/--team-ink.
function setTeamClass(el, short){
  el.className = el.className.replace(/\bcrest-[A-Z0-9]+\b/g, '').trim();
  if (short) el.classList.add('crest-' + short);
}

function setLeader(short, flash){
  const el = $('#aucLeader'), box = $('#aucBidBox');
  setTeamClass(box, short);
  box.classList.toggle('has-lead', !!short);
  if (!short){ el.innerHTML = ''; return; }
  const you = A && short === A.you;
  el.innerHTML = `${chip(short, true)}<span>${you ? 'You lead' : 'Leading'}</span>`;
  el.classList.toggle('you', !!you);
  if (flash){ box.classList.remove('lead-flash'); void box.offsetWidth; box.classList.add('lead-flash'); }
}

const TRAIL_SHOWN = 6;
function trailEl(){
  let el = $('#aucTrail');
  if (!el){
    // Built here rather than in the markup: auction.html and room.html both carry the floor.
    el = document.createElement('div');
    el.id = 'aucTrail';
    el.className = 'auc-trail';
    $('#aucBidBox .auc-bidrow').after(el);
  }
  return el;
}

// The last few bids as a strip, newest on the right, with a count that says what kind of
// fight it was: thirty bids between two teams is a war, thirty among six is a scramble.
function renderTrail(bids, fresh){
  const el = trailEl();
  if (!bids || !bids.length){
    el.innerHTML = '<span class="auc-trail-sum">No bids yet</span>';
    return;
  }
  const teams = [];
  bids.forEach(b => { if (!teams.includes(b.team)) teams.push(b.team); });
  const who = teams.length === 2 ? `${teams[0]} v ${teams[1]}`
            : teams.length === 1 ? teams[0] : `${teams.length} teams`;
  const last = bids.slice(-TRAIL_SHOWN);
  el.innerHTML = `<span class="auc-trail-sum"><b>${bids.length}</b> bid${bids.length === 1 ? '' : 's'} · ${who}</span>
    <span class="auc-trail-bids">${last.map((b, i) => {
      const url = teamCrestUrl(b.team);
      const isNew = fresh && i === last.length - 1;
      return `<span class="auc-trail-bid crest-${b.team}${isNew ? ' new' : ''}${b.team === (A && A.you) ? ' mine' : ''}"
        title="${b.team} ${cr(b.price)}">${url ? `<img src="${url}" alt="">` : `<i>${b.team}</i>`}${cr(b.price)}</span>`;
    }).join('')}</span>`;
}

// Light up the room panel: every team that has bid on this lot is marked as in it, the
// leader more strongly, and a team's row flashes the moment it raises the paddle.
function markRoom(bids, bidder, flash){
  const inLot = new Set((bids || []).map(b => b.team));
  const leader = bids && bids.length ? bids[bids.length - 1].team : null;
  document.querySelectorAll('#aucTeams .auc-team[data-team]').forEach(row => {
    const t = row.dataset.team;
    row.classList.toggle('in-lot', inLot.has(t));
    row.classList.toggle('leading', t === leader);
    if (flash && t === bidder){ row.classList.remove('bid-flash'); void row.offsetWidth; row.classList.add('bid-flash'); }
  });
}

async function stamp(sale, record){
  const el = $('#aucStamp');
  if (sale.team){
    const rtm = sale.rtm_holder
      ? `<em>${sale.rtm_matched ? 'Right to Match · ' + sale.rtm_holder + ' took him back'
                                 : sale.rtm_holder + ' played a card and did not match'}</em>` : '';
    const top = record ? '<i class="auc-record">Most expensive so far</i>' : '';
    el.innerHTML = `${top}<b>SOLD</b><span>${chip(sale.team)} ${cr(sale.price)}</span>${rtm}`;
    // The stamp takes the buyer's colour through its class, like every other team surface.
    el.className = el.className.replace(/\bcrest-[A-Z]+\b/g, '').trim();
    el.classList.add('crest-' + sale.team);
    el.style.setProperty('--stamp', 'var(--team)');
    el.classList.remove('unsold');
  } else {
    el.innerHTML = '<b>UNSOLD</b>';
    el.style.setProperty('--stamp', '#8a96b0');
    el.classList.add('unsold');
  }
  el.classList.remove('hide', 'on'); void el.offsetWidth; el.classList.add('on');
  clearClosing();
  // The gavel lands: the stage jolts once, and a buy of your own bursts in your colours.
  const stage = $('#aucStage');
  stage.classList.remove('gavel'); void stage.offsetWidth; stage.classList.add('gavel');
  if (sale.team && sale.team === (A && A.you)) burst(sale.team);
  play(sale.team ? 'sold' : 'unsold', sale.team === (A && A.you));
  announceSale(sale);
  await sleep(sale.team === (A && A.you) ? 1700 : 1150);
  el.classList.add('hide');
}


// --- the lot card and the sets [A156] --------------------------------------------------------
//
// Presentation only, like A155: none of this waits on anything or delays a lot. The set card
// and the burst sit over the stage with no pointer events, so the floor stays usable under
// them, and the countdown runs on regardless.

// The auctioneer's closing words on screen as well as spoken, in the same order (CLOSING).
const CLOSING_SHOWN = {3: 'Fair warning', 2: 'Going once', 1: 'Going twice'};
function stageOverlay(id, cls){
  let el = $('#' + id);
  if (!el){
    // Built here: auction.html and room.html each carry their own copy of the stage.
    el = document.createElement('div');
    el.id = id;
    el.className = cls;
    $('#aucStage').append(el);
  }
  return el;
}
function showClosing(whole){
  const el = stageOverlay('aucClosing', 'auc-closing');
  el.textContent = CLOSING_SHOWN[whole] || '';
  // Not `go`: that is the site's full-width button class, and it stretched this banner.
  el.classList.remove('on'); void el.offsetWidth; el.classList.add('on');
  $('#aucStage').classList.add('closing');
}
function clearClosing(){
  const el = $('#aucClosing');
  if (el){ el.textContent = ''; el.classList.remove('on'); }
  const stage = $('#aucStage');
  if (stage) stage.classList.remove('closing');
}

// A record beats every sale before it -- equalling the old record is not a new one. Compared
// with `prev` alone: the sale being stamped is the first to resolve after `prev`, while
// `next.top_price` may already include later lots (skipping a set resolves the whole set in
// one response), which would wrongly deny this one its record.
function isRecord(sale, prev){
  return !!(sale.team && (prev.top_price == null || sale.price > prev.top_price));
}

const BURST_PIECES = 22;
function burst(short){
  const stage = $('#aucStage');
  const el = document.createElement('div');
  el.className = 'auc-burst crest-' + short;
  let html = '';
  for (let i = 0; i < BURST_PIECES; i++){
    const angle = (360 / BURST_PIECES) * i + (i % 3) * 7;
    const dist = 110 + (i % 4) * 38;
    html += `<i style="--a:${angle}deg;--d:${dist}px;--delay:${(i % 5) * 18}ms"${i % 2 ? ' class="alt"' : ''}></i>`;
  }
  el.innerHTML = html;
  stage.append(el);
  setTimeout(() => el.remove(), 1400);
}

// A new set opens: on moving from one set (or round) to the next, and on the first lot of
// an auction reached from setup or retentions. A reload in the middle of a set shows none.
function opensSet(prev, d){
  const lot = d.lot;
  if (!lot) return false;
  if (prev && prev.lot && prev.phase !== 'retain'){
    // [A370] a round of named players runs across many sets: one card for the round
    if (d.accel && isAccel(lot)) return prev.lot.round !== lot.round;
    return prev.lot.set_code !== lot.set_code || prev.lot.round !== lot.round;
  }
  if (d.accel && isAccel(lot) && prev && !prev.lot) return true;
  return lot.lot === 0 && (!prev || prev.phase === 'retain' || !prev.lot);
}

// [A370] 'accelerated', 'accelerated-2', ...: every accelerated round, however it is run.
function isAccel(lot){ return !!(lot && lot.round && lot.round.startsWith('accelerated')); }
function accelRoundNo(lot){
  const m = /^accelerated-(\d+)$/.exec(lot.round || '');
  return m ? +m[1] : 1;
}
function showSetCard(lot){
  const accelerated = isAccel(lot);
  const el = stageOverlay('aucSetCard', 'auc-setcard');
  const count = lot.upcoming.length + 1;
  el.classList.toggle('accel', accelerated);
  const named = accelerated && A && A.accel;
  el.innerHTML = named
    ? `<em>Accelerated round ${accelRoundNo(lot)}</em><b>The players you named</b><span>${count} player${count === 1 ? '' : 's'} to come, in set order</span>`
    : accelerated
    ? `<em>Accelerated round</em><b>The unsold, again</b><span>Every unsold player comes up once more</span>`
    : `<em>Now opening</em><b>${esc(lot.set_label)}</b><span>${count} player${count === 1 ? '' : 's'} in this set</span>`;
  el.classList.remove('on'); void el.offsetWidth; el.classList.add('on');
}


// The sound and the auctioneer's voice [A143, A144] are in auction_sound.js, shared with
// Build a Career's mega-auction years [A218]; what stays here is what reads the floor (`A`).

function franchiseName(short){
  const team = A && A.teams.find(t => t.short === short);
  return team ? team.franchise : short;
}

function announceSale(sale){
  if (VOICE_STYLE !== 'british'){
    if (!sale.team){ speak(`${sale.name}. Unsold.`); return; }
    speak(`Sold! ${sale.name}, to ${franchiseName(sale.team)}, for ${priceWords(sale.price)}.`);
    return;
  }
  if (!sale.team){ speak([`${sale.name}.`, 'No bid. Passed.']); return; }
  const mine = sale.team === (A && A.you);
  speak(['Sold!', `${sale.name}.`,
         mine ? 'To you,' : `To ${franchiseName(sale.team)},`,
         `at ${priceSpoken(sale.price)}.`]);
}

// British only: where the bidding stands once an exchange settles and the lot is still
// open, the way an auctioneer tells the room whose bid it is.
function announceBid(short, price){
  if (VOICE_STYLE !== 'british' || !short) return;
  speak(short === (A && A.you)
    ? [`With you, at ${priceSpoken(price)}.`]
    : [`${priceSpoken(price)}.`, `With ${franchiseName(short)}.`]);
}

// British only: the classic close on the countdown's last three seconds.
const CLOSING = {3: 'Fair warning.', 2: 'Going once.', 1: 'Going twice.'};
function announceClosing(whole){
  if (VOICE_STYLE === 'british' && CLOSING[whole]) speak(CLOSING[whole]);
}

function setVoiceStyle(style){
  VOICE_STYLE = style === 'indian' ? 'indian' : 'british';
  try { localStorage.setItem(VOICE_STYLE_KEY, VOICE_STYLE); } catch(e) {}
  renderSoundControls();
  if (VOICE_ON) speak(VOICE_STYLE === 'british' ? ['Good evening.', 'Lot one.'] : 'Welcome to the auction.');
}

// Drawn into the floor's own header, on both the single-player page and a room.
// --- the sets [A172] -----------------------------------------------------------------------
// "This set": who is in the set being called now, with ratings. "All sets": every set in the
// order it is called, each a dropdown of its players. Fetched when opened (a room polls every
// second, and this is ~260 rows), and refreshed while open so sales appear as they happen.

let SETS_VIEW = null, SETS_TIMER = null, SETS_OPEN = new Set();

function renderSetButtons(){
  const bar = $('.auc-lotbar');
  if (!bar || $('#aucSetBtns')) return;
  bar.insertAdjacentHTML('beforeend', `<span class="auc-sound" id="aucSetBtns">
    <button class="auc-sound-btn on" onclick="openSets('set')" title="Every player in the set being called">This set</button>
    <button class="auc-sound-btn on" onclick="openSets('all')" title="Every set in calling order">All sets</button></span>`);
  document.body.insertAdjacentHTML('beforeend', `
    <div id="aucSetsOverlay" class="card-overlay hide" onclick="closeSets(event)">
      <div class="scorecard-shell auc-sets-shell">
        <div class="scorecard-frame" id="aucSetsBody"></div>
        <div class="scorecard-close"><button class="act" onclick="closeSets()">Close</button></div>
      </div>
    </div>`);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && SETS_VIEW) closeSets(); });
}

function setsUrl(){
  return AUCTION_ROOM ? window.roomAuctionSetsUrl() : `/api/auction/${A.state}/sets`;
}

async function openSets(view){
  SETS_VIEW = view;
  SETS_OPEN = new Set();
  $('#aucSetsBody').innerHTML = '<p class="auc-sets-empty">Loading the sets…</p>';
  $('#aucSetsOverlay').classList.remove('hide');
  await loadSets(true);
  clearInterval(SETS_TIMER);
  SETS_TIMER = setInterval(() => loadSets(false), 5000);
}

function closeSets(e){
  if (e && e.target !== e.currentTarget) return;
  SETS_VIEW = null;
  clearInterval(SETS_TIMER); SETS_TIMER = null;
  $('#aucSetsOverlay').classList.add('hide');
}

async function loadSets(first){
  if (!SETS_VIEW) return;
  let d;
  try { d = await api(setsUrl()); }
  catch(e){ if (first) $('#aucSetsBody').innerHTML = `<p class="auc-sets-empty">${esc(e.message)}</p>`; return; }
  if (!SETS_VIEW) return;
  // Keep whichever dropdowns the viewer opened across a refresh.
  document.querySelectorAll('#aucSetsBody details[data-set]').forEach(el => {
    if (el.open) SETS_OPEN.add(el.dataset.set); else SETS_OPEN.delete(el.dataset.set);
  });
  $('#aucSetsBody').innerHTML = SETS_VIEW === 'set' ? currentSetHtml(d) : allSetsHtml(d, first);
}

function setLotRow(x){
  const where = [x.franchise, x.season_year].filter(Boolean).join(' · ');
  const status = x.status === 'sold' ? `<b>${esc(x.team)}</b> ${cr(x.price)}`
               : x.status === 'unsold' ? 'Unsold'
               : x.status === 'current' ? '<b>On the block</b>'
               : `Base ${cr(x.base)}`;
  return `<tr class="auc-sets-${x.status}">
    <td class="auc-sets-rt">${x.rating != null ? `<span class="rating-badge${ratingTier(x.rating)}">${x.rating}</span>` : ''}</td>
    <td><div class="auc-sets-name">${ICON[x.kind] || ''}${esc(x.name)}${bandTag(x)}${x.overseas === true ? ' <span class="auc-tag os">OS</span>' : ''}</div>
      <div class="auc-sets-where">${x.history ? statusTag(x, true) : esc(where)}</div></td>
    <td class="auc-sets-st">${status}</td></tr>`;
}

function setTable(set){
  return `<table class="auc-sets-table"><tbody>${set.lots.map(setLotRow).join('')}</tbody></table>`;
}

function setCounts(set){
  const sold = set.lots.filter(x => x.status === 'sold').length;
  const left = set.lots.filter(x => x.status === 'upcoming' || x.status === 'current').length;
  return `${set.lots.length} players · ${sold} sold${left ? ` · ${left} to come` : ''}`;
}

function currentSetHtml(d){
  const set = d.sets.find(s => s.current);
  if (!set) return `<p class="auc-sets-empty">${d.sets.length
    ? 'No set is being called right now.' : 'The sets are drawn once retentions are done.'}</p>`;
  return `<div class="auc-sets-head"><span>This set</span><h3>${esc(set.label)}</h3>
    <em>${setCounts(set)}</em></div>${supplyHtml(d.band_supply, d.quality_mark)}${setTable(set)}`;
}

function allSetsHtml(d, first){
  if (!d.sets.length) return '<p class="auc-sets-empty">The sets are drawn once retentions are done.</p>';
  if (first && d.current_set) SETS_OPEN.add(d.current_set);
  return `<div class="auc-sets-head"><span>All sets · in calling order</span>
    <h3>${d.sets.length} sets</h3><em>Tap a set to see its players</em></div>
    ${supplyHtml(d.band_supply, d.quality_mark)}
    ${d.sets.map((s, i) => `<details class="auc-sets-set${s.current ? ' now' : ''}" data-set="${esc(s.code)}"${
      SETS_OPEN.has(s.code) ? ' open' : ''}>
      <summary><i>${i + 1}</i><span>${esc(s.label)}${s.current ? ' <b>Now</b>' : ''}</span>
        <em>${setCounts(s)}</em></summary>${setTable(s)}</details>`).join('')}`;
}

function renderSoundControls(){
  const bar = $('.auc-lotbar');
  if (!bar) return;
  let box = $('#aucSoundCtl');
  if (!box){
    bar.insertAdjacentHTML('beforeend', '<span class="auc-sound" id="aucSoundCtl"></span>');
    box = $('#aucSoundCtl');
  }
  box.innerHTML = `
    <button class="auc-sound-btn${SOUND_ON ? ' on' : ''}" onclick="setSound(${!SOUND_ON})"
      title="Gavel, bids and countdown">${SOUND_ON ? 'Sound on' : 'Sound off'}</button>
    <button class="auc-sound-btn${VOICE_ON ? ' on' : ''}" onclick="setVoice(${!VOICE_ON})"
      title="The auctioneer announces each sale">${VOICE_ON ? 'Voice on' : 'Voice off'}</button>
    <button class="auc-sound-btn${VOICE_ON ? ' on' : ''}" ${VOICE_ON ? '' : 'disabled'}
      onclick="setVoiceStyle('${VOICE_STYLE === 'british' ? 'indian' : 'british'}')"
      title="The auctioneer's style: a British auction room or an Indian English announcer">${
      VOICE_STYLE === 'british' ? 'British' : 'Indian'}</button>`;
}

// [A298] The 2027 mini auction shows no ratings: a player is known by his 2026 season, or by
// why he has none. `all` also tags a player who played, for lists without his figures.
function statusTag(c, all){
  // a catalogue row's `status` is how its lot went; its player's is `history`
  const st = c && (c.history || c.status), words = st && CARD_STATUS[st];
  if (!words || (st === 'played' && !all)) return '';
  return `<em class="auc-tag st-${st}" title="${esc(words.long)}">${esc(words.short)}</em>`;
}

// [A298] On the twelve screen, with no rating to read: his 2026 season in a few words, or
// the tag that says why there is none.
function miniLine(c){
  if (c.status !== 'played') return statusTag(c);
  const bits = [];
  if (c.bat_balls) bits.push(`${c.bat_runs} runs · SR ${c.bat_strike_rate.toFixed(0)}`);
  if (c.bowl_balls) bits.push(`${c.bowl_wickets} wkts · econ ${c.bowl_economy.toFixed(1)}`);
  return bits.length ? `<em class="auc-o-line">${bits.join(' · ')}</em>` : statusTag(c, true);
}

// --- the 2027 lot card [A359] ---------------------------------------------------------
// Facts only, no rating (A298): what the BCCI's list says of the player and his figures as
// counts, in his 2026 club's colours or, with no club, his country's (the server picks).

function miniTint(col){
  return col ? `--team:${col.team};--team-deep:${col.deep};--team-ink:${col.ink}` : '';
}

const MINI_STYLE = {
  'RIGHT ARM Off Spin': 'Off-spin', 'RIGHT ARM Leg Spin': 'Leg-spin',
  'LEFT ARM Slow Orthodox': 'Left-arm orthodox', 'LEFT ARM Unorthodox': 'Left-arm wrist-spin',
};
function miniBowling(text){
  if (!text) return '';
  if (MINI_STYLE[text]) return MINI_STYLE[text];
  const m = /^(RIGHT|LEFT) ARM (.+)$/i.exec(text);
  return m ? `${m[1][0].toUpperCase()}${m[1].slice(1).toLowerCase()}-arm ${m[2].toLowerCase().replace(/ /g, '-')}`
           : text;
}
const MINI_ROLE = {BATTER: 'Batter', BOWLER: 'Bowler', 'ALL-ROUNDER': 'All-rounder', WICKETKEEPER: 'Wicketkeeper'};

// Which columns a player's table shows, and in what order: his own discipline first.
function miniColumns(p){
  const f = p.figures || [];
  const bat = f.some(r => r.balls > 0), bowl = f.some(r => r.bowled >= 6);
  const B = ['runs', 'sr', 'hs'], W = ['wkts', 'econ', 'best'];
  if (p.specialism === 'BOWLER') return [...(bowl ? W : []), ...(bat ? B : [])];
  return [...(bat ? B : []), ...(bowl ? W : [])];
}
const MINI_HEAD = {runs: 'Runs', sr: 'SR', hs: 'HS', wkts: 'Wkts', econ: 'Econ', best: 'Best'};
function miniCell(r, col){
  const dash = '<span class="mc-dash">–</span>';
  switch (col){
    case 'runs': return r.balls ? r.runs : dash;
    case 'sr':   return r.balls ? (100 * r.runs / r.balls).toFixed(0) : dash;
    case 'hs':   return r.inn && r.balls ? `${r.hs}${r.hs_no ? '*' : ''}` : dash;
    case 'wkts': return r.bowled ? r.wkts : dash;
    case 'econ': return r.bowled >= 6 ? (6 * r.conceded / r.bowled).toFixed(2) : dash;
    case 'best': return r.best || dash;
  }
  return '';
}
const MINI_ROWS_SHOWN = 6;      // the most any player on the 2027 list carries
function miniFigures(p){
  const cols = miniColumns(p), rows = (p.figures || []).slice(0, MINI_ROWS_SHOWN);
  if (!cols.length || !rows.length) return '';
  // on a phone the table keeps runs, SR, wickets and economy (`x` columns fold away)
  const x = c => (c === 'hs' || c === 'best') ? ' class="x"' : '';
  const more = (p.figures || []).length - rows.length;
  return `<table class="mc-figs"><thead><tr><th class="mc-comp">Recent T20</th><th>M</th>${
      cols.map(c => `<th${x(c)}>${MINI_HEAD[c]}</th>`).join('')}</tr></thead><tbody>${
    rows.map(r => `<tr class="${r.comp === 'ipl' ? 'ipl' : ''}"><td class="mc-comp"><b>${esc(r.label)} ${
        r.season === 'career' ? '<i>career</i>' : esc(r.season)}</b>${
        r.team ? `<span>${esc(r.team)}</span>` : ''}</td><td${r.season === 'career'
          ? ' title="T20Is in the Cricsheet records we hold, which can miss a few"' : ''}>${r.m}</td>${
        cols.map(c => `<td${x(c)}>${miniCell(r, c)}</td>`).join('')}</tr>`).join('')}</tbody></table>${
    more > 0 ? `<div class="mc-more">+${more} more</div>` : ""}`;
}

function miniCardHtml(lot, c){
  const p = lot.profile, st = p.status && CARD_STATUS[p.status];
  const caps = p.test + p.odi + p.t20i;
  const intl = caps
    ? `<b>${p.t20i}</b><span>T20Is</span>${p.test || p.odi ? `<i>${p.test} Tests · ${p.odi} ODIs</i>` : ''}`
    : `<b>–</b><span>${p.capped === 'Associate' ? 'Associate' : 'Uncapped'}</span>`;
  const club = p.team_2026
    ? `<b class="mc-club">${crestImg(p.crest, 'mc-club-crest')}${esc(p.team_2026)}</b><span>${
        p.status === 'played' ? 'Played' : 'Did not play'}</span>`
    : `<b>–</b><span>No 2026 club</span>`;
  const roleBits = [MINI_ROLE[p.specialism] || '', p.batting === 'LHB' ? 'Left-hand bat' : p.batting ? 'Right-hand bat' : '',
                    miniBowling(p.bowling)].filter(Boolean);
  const figures = miniFigures(p);
  // with a table to read, the note keeps only its first line: why the player is here
  const note = lot.note ? (figures ? lot.note.split('\n')[0] : lot.note) : '';
  return `
    ${p.crest ? `<img class="auc-card-wm" src="${p.crest}" alt="">` : `<span class="mc-wm">${esc(p.code)}</span>`}
    <div class="mc-band">
      <span class="mc-code">${esc(p.code)}</span><span>${esc(p.country)}${p.state ? ` · ${esc(p.state)}` : ''}</span>
      ${c.overseas ? '<span class="auc-tag os">Overseas</span>' : ''}
      ${st ? `<em class="auc-tag st-${p.status}" title="${esc(st.long)}">${esc(st.short)}</em>` : ''}
    </div>
    <div class="auc-card-name">${esc(c.name)}</div>
    <div class="mc-role">${ICON[c.kind] || ''}${keeperBadge(c)}<span>${roleBits.map(esc).join(' · ')}</span></div>
    <div class="mc-facts">
      <div><b>${p.age != null ? Math.floor(p.age) : '–'}</b><span>Age</span></div>
      <div><b>${p.ipl}</b><span>IPL matches</span></div>
      <div>${intl}</div>
      <div>${club}</div>
    </div>
    ${figures}
    ${note ? `<div class="auc-card-note">${esc(note)}</div>` : ''}
    ${lotFoot(lot)}`;
}

// [A372] A player's figures can fill a phone screen and push Bid below the fold, so they
// fold away behind one switch. Remembered on this device, for every lot until changed;
// the name, role, base price and the bidding never fold.
const LOT_STATS_KEY = 'iplegends_auction_lot_stats';
let LOT_STATS = true;
try { LOT_STATS = localStorage.getItem(LOT_STATS_KEY) !== 'off'; } catch(e) {}
function lotFoot(lot){
  return `<div class="auc-card-foot"><div class="auc-card-base">Base price <b>${cr(lot.base)}</b></div>
    <button class="auc-stats-toggle" onclick="toggleLotStats()" aria-expanded="${LOT_STATS}">${
      LOT_STATS ? 'Hide stats ▴' : 'Show stats ▾'}</button></div>`;
}
function toggleLotStats(){
  LOT_STATS = !LOT_STATS;
  try { localStorage.setItem(LOT_STATS_KEY, LOT_STATS ? 'on' : 'off'); } catch(e) {}
  const card = $('#aucCard');
  card.classList.toggle('stats-off', !LOT_STATS);
  const b = card.querySelector('.auc-stats-toggle');
  if (b){ b.textContent = LOT_STATS ? 'Hide stats ▴' : 'Show stats ▾'; b.setAttribute('aria-expanded', LOT_STATS); }
}

// --- the floor ---------------------------------------------------------------------------

function renderFloor(){
  const d = A, lot = d.lot, c = lot.card;
  renderSoundControls();
  renderSetButtons();
  $('#aucSetLabel').textContent = d.accel && isAccel(lot)
    ? `Accelerated round ${accelRoundNo(lot)} · ${d.accel.called} of ${d.accel.rounds[accelRoundNo(lot) - 1] || '?'} named · ${lot.set_label}`
    : isAccel(lot) ? 'Accelerated round · the unsold, again' : lot.set_label;
  $('#aucLotNo').textContent = `Lot ${lot.lot + 1} of ${lot.lots_total}`;

  const tag = c.overseas === true ? '<span class="auc-tag os">Overseas</span>'
            : c.overseas === false ? '<span class="auc-tag">India</span>' : '';
  // The lot wears the colours of the season it comes from -- Pietersen 2012 is a Delhi
  // Daredevils lot whoever ends up buying him.
  const card = $('#aucCard');
  card.className = card.className.replace(/\bcrest-[A-Z]+\b/g, '').replace(/\bmc\b/g, '').trim()
                   + ' ' + crestClass(c.crest);
  card.removeAttribute('style');
  if (d.mini && lot.profile){
    card.classList.add('mc');
    card.style.cssText = miniTint(lot.profile.colours);
    card.innerHTML = miniCardHtml(lot, c);
  } else card.innerHTML = `
    ${c.crest ? `<img class="auc-card-wm" src="${c.crest}" alt="">` : ''}
    <div class="auc-card-top">
      <div>
        <div class="auc-card-season">${crestImg(c.crest, 'auc-card-crest')}${d.mini ? (c.franchise ? esc(c.franchise) + ' · ' : '') + '2027' : [c.franchise, c.season_year].filter(Boolean).join(' · ')}</div>
        <div class="auc-card-name">${c.name}</div>
        <div class="auc-card-meta">${ICON[c.kind] || ''}${keeperBadge(c)}
          <span>${roleLabel(c)}</span>${tag}${statusTag(c)}</div>
        ${skillChips(c, true)}
      </div>
      <div class="auc-card-rating">${ratingBadge(c, true)}</div>
    </div>
    ${d.mini && !c.bat_balls && !c.bowl_balls ? '' : `<div class="colophon stat-tiles auc-stats">${cardStatHtml(c)}</div>`}
    ${lot.note ? `<div class="auc-card-note">${esc(lot.note)}</div>` : ''}
    ${lotFoot(lot)}`;
  card.classList.toggle('stats-off', !LOT_STATS);

  if (isRtm(d.phase) || d.phase === 'rtm_watch'){
    $('#aucPriceLabel').textContent = 'Hammer';
    showPrice(d.rtm.price);
    setLeader(d.rtm.kind === 'rtm_raise' ? d.rtm.deciding || d.you : d.rtm.other);
  } else if (d.bids.length){
    $('#aucPriceLabel').textContent = 'Current bid';
    showPrice(d.price);
    setLeader(d.leader);
  } else {
    $('#aucPriceLabel').textContent = 'Base price';
    showPrice(lot.base);
    setLeader(null);
  }
  renderTrail(d.bids, false);

  const UPNEXT_SHOWN = 8, more = lot.upcoming.length - UPNEXT_SHOWN;
  $('#aucUpNext').innerHTML = lot.upcoming.length
    ? `<span>Still to come in this set</span><div class="auc-up-chips">${
        lot.upcoming.slice(0, UPNEXT_SHOWN).map(n => `<i class="auc-up">${esc(n)}</i>`).join('')}${
        more > 0 ? `<i class="auc-up more">+${more} more</i>` : ''}</div>`
    : '';
  renderSide();
  markRoom(d.bids, null, false);
  if (d.phase === 'bid') renderBidControls();
  else {
    stopCountdown();
    $('#aucNote').textContent = d.phase === 'rtm_watch'
      ? `${d.rtm.deciding} are deciding on a Right to Match…` : '';
    // In a room every decision runs on the server's clock; show it.
    if (AUCTION_ROOM && (d.phase === 'rtm_watch' || isRtm(d.phase))) startRoomCountdown();
  }
}

function roleLabel(c){
  const band = {top: 'top order', middle: 'middle order', finisher: 'finisher', tail: 'lower order'};
  const pos = c.positions && c.positions.length ? band[bandOf(c)] : '';
  const kind = {batter: 'Batter', bowler: 'Bowler', allrounder: 'All-rounder', keeper: 'Wicketkeeper'}[c.kind] || '';
  return [kind, pos].filter(Boolean).join(' · ');
}
function bandOf(c){
  if (!c.positions || !c.positions.length) return null;
  const lo = Math.min(...c.positions);
  return lo === 1 ? 'top' : lo === 3 ? 'middle' : lo === 5 ? 'finisher' : 'tail';
}
// [A158] Where a player can bat, as the squad panel and the twelve screen show it. A76 gives
// every card one band, so his positions are one unbroken run and a range says it exactly.
const BAND_ORDER = {top: 0, middle: 1, finisher: 2, tail: 3};
const BAND_SHORT = {top: 'Top', middle: 'Middle', finisher: 'Finisher', tail: 'Lower'};
function posRange(c){
  if (!c.positions || !c.positions.length) return '';
  const lo = Math.min(...c.positions), hi = Math.max(...c.positions);
  return lo === hi ? `${lo}` : `${lo}–${hi}`;
}
function bandTag(c){
  const b = bandOf(c);
  return b ? `<em class="auc-band band-${b}" title="${BAND_SHORT[b]} order: can bat at ${posRange(c)}"><span class="bn">${BAND_SHORT[b]} </span>${posRange(c)}</em>` : '';
}

// [A291] Who is still to be had in each batting band: catalogue players nobody has bought.
// A band reads "short" when it holds fewer players rated 85+ than there are teams still
// buying -- the moment somebody will have to settle for less there.
function supplyHtml(supply, mark){
  if (!supply || !supply.length) return '';
  if (A && A.ratings_hidden)        // [A298] a count of 85+ players is a rating too
    return `<div class="auc-supply"><span class="auc-supply-lbl">Still available</span>${supply.map(x =>
      `<span class="auc-band band-${x.band}" title="${x.available} ${BAND_SHORT[x.band].toLowerCase()}-order players unbought"><b>${x.available}</b> ${BAND_SHORT[x.band]}</span>`).join('')}</div>`;
  const buying = A && A.teams ? A.teams.filter(t => t.players < (A.squad_size || 18)).length : 0;
  return `<div class="auc-supply"><span class="auc-supply-lbl">Still available</span>${supply.map(x => {
    const short = buying && x.good < buying;
    return `<span class="auc-band band-${x.band}${short ? ' short' : ''}" title="${x.available} ${BAND_SHORT[x.band].toLowerCase()}-order players unbought, ${x.good} of them rated ${mark}+${short ? ` -- fewer than the ${buying} teams still buying` : ''}"><b>${x.available}</b> ${BAND_SHORT[x.band]} <i>${x.good} at ${mark}+</i></span>`;
  }).join('')}</div>`;
}

function renderSide(){
  const d = A;
  const watch = watching();
  const you = watch ? watchedTeam(d) : yourTeam(d);
  $('#aucYouShort').innerHTML = chip(watch ? you.short : d.you);
  const head = $('#aucYouShort').previousElementSibling;
  if (head) head.textContent = watch ? 'Following · click a team' : 'Your purse';
  $('#aucPurse').textContent = cr(you.purse);
  const open = (watch ? you.size || d.squad_size : d.squad_size) - you.players;
  const reserve = you.purse - d.max_bid;
  // [A297] A mini auction need only reach its minimum; the reserve is for those places.
  const owed = d.squad_min != null ? Math.max(0, d.squad_min - you.players) : open;
  $('#aucReserve').textContent = watch ? (open === 0 ? 'Squad complete'
      : `${open} place${open === 1 ? '' : 's'} open${you.owner ? ' · ' + you.owner : ' · computer team'}`)
    : open === 0 ? 'Squad complete'
    : owed > 1 ? `Must keep ${cr(reserve)} for ${owed - 1} more place${owed - 1 === 1 ? '' : 's'}`
    : d.squad_min != null ? `${open} place${open === 1 ? '' : 's'} open · ${owed ? 'one more to reach ' + d.squad_min : 'squad of ' + d.squad_min + ' reached'}`
    : 'Last place in your squad';
  $('#aucPurseBar').style.width = (100 * you.purse / d.purse_total) + '%';

  $('#aucTeams').innerHTML = d.teams.map(t => `
    <div class="auc-team${t.short === (watch ? you.short : d.you) ? ' you' : ''}${watch ? ' follow' : ''}" data-team="${t.short}"${
      watch ? ` onclick="followTeam('${t.short}')" title="Follow ${t.short}"` : ''}>
      ${chip(t.short)}${t.owner ? `<em class="auc-owner">${esc(t.owner)}</em>` : ''}
      <div class="auc-team-bar crest-${t.short}"><i style="width:${100 * t.purse / d.purse_total}%;background:var(--team)"></i></div>
      <b>${cr(t.purse)}</b>
      <span>${t.players}/${t.size || d.squad_size}${t.overseas ? ` · ${t.overseas} OS` : ''}${d.mega ? ` · ${t.rtm} RTM` : ''}</span>
    </div>`).join('');

  $('#aucSoldCount').textContent = d.sold;
  // Newest first, so a whisper -- which followed its sale -- is drawn above it [A232].
  $('#aucFeed').innerHTML = d.recent.slice().reverse().slice(0, 14).map(s => `
    ${(s.whispers || []).map(w => `<div class="auc-whisper">${esc(w)}</div>`).join('')}
    <div class="auc-feed-row${s.team ? '' : ' unsold'}${s.team === d.you ? ' mine' : ''}">
      <span class="auc-feed-name">${esc(shortName(s.name))} <em>${A && A.mini ? '' : s.season_year || ''}</em>${s.rtm_holder && s.rtm_matched ? ' <em class="auc-rtm-tag">RTM</em>' : ''}</span>
      ${s.team ? `${chip(s.team)}<b class="${tierOf(s.price)}">${cr(s.price)}</b>` : '<b class="dim">unsold</b>'}
    </div>`).join('') || '<div class="note">Nothing sold yet.</div>';

  if (watch) loadWatchSquad(d, you);
  else renderSquad(d, you);
}

// --- your squad ------------------------------------------------------------------------------
//
// The eighteen places read as a to-do list: what the squad still lacks for a legal twelve
// (a keeper, five bowling options) is written into the empty places, and the purse is shown
// split into what was kept, what was bought and what is left. The counts use the same
// predicates the twelve's legality check does -- `keeper_eligible` and `has_bowl` -- so
// "5/5 bowling" here cannot disagree with the twelve screen.

const KIND_ORDER = {keeper: 0, batter: 1, allrounder: 2, bowler: 3, unrated: 4};
let SQUAD_SEEN = new Set();   // person_ids already drawn, so only a new arrival animates

function squadNeedsEl(){
  let el = $('#aucSquadNeeds');
  if (!el){
    el = document.createElement('div');
    el.id = 'aucSquadNeeds';
    el.className = 'auc-squad-needs';
    $('#aucSquad').before(el);
  }
  return el;
}

function renderSquad(d, you){
  const cards = d.squad.map(s => s.card);
  const bowlNeed = (META && META.bowlers_needed) || 5;
  const keepers = cards.filter(c => c.keeper_eligible).length;
  const bowlers = cards.filter(c => c.has_bowl).length;
  const overseas = cards.filter(c => c.overseas === true).length;
  const osCap = d.squad_overseas_cap || 6;
  const open = d.squad_size - cards.length;

  const kept = d.squad.filter(s => s.retained).reduce((n, s) => n + s.price, 0);
  const bought = d.squad.filter(s => !s.retained).reduce((n, s) => n + s.price, 0);
  const pct = x => (100 * x / d.purse_total).toFixed(2) + '%';
  const pill = (label, have, need, cls) =>
    `<span class="auc-need ${cls}"><b>${have}/${need}</b>${label}</span>`;

  squadNeedsEl().innerHTML = `${aucBriefHtml(d.brief, true)}
    <div class="auc-spend crest-${d.you}">
      <div class="auc-spend-bar">
        ${kept ? `<i class="kept" style="width:${pct(kept)}"></i>` : ''}
        <i class="bought" style="width:${pct(bought)}"></i>
      </div>
      <div class="auc-spend-key">
        ${d.mega || kept ? `<span class="kept">Kept <b>${cr(kept)}</b></span>` : ''}
        <span class="bought">Bought <b>${cr(bought)}</b></span>
        <span class="left">Left <b>${cr(you.purse)}</b></span>
      </div>
    </div>
    <div class="auc-needs">
      ${pill('keeper', Math.min(keepers, 1), 1, keepers >= 1 ? 'ok' : 'want')}
      ${pill('bowling options', Math.min(bowlers, bowlNeed), bowlNeed, bowlers >= bowlNeed ? 'ok' : 'want')}
      ${pill('overseas', overseas, osCap, overseas >= osCap ? 'full' : '')}
      <span class="auc-need plain"><b>${open}</b>place${open === 1 ? '' : 's'} left</span>
    </div>
    <div class="auc-bands">${Object.keys(BAND_ORDER).map(b => {
      const n = cards.filter(c => bandOf(c) === b).length;
      return `<span class="auc-band band-${b}${n ? '' : ' none'}"><b>${n}</b> ${BAND_SHORT[b]}</span>`;
    }).join('')}</div>
    ${supplyHtml(d.band_supply, d.quality_mark)}`;

  $('#aucSquadCount').textContent = `${d.squad.length}/${d.squad_size}`;
  // Grouped by where they bat, top order first -- the order a twelve is built in.
  const filled = d.squad.slice().sort((a, b) =>
    (BAND_ORDER[bandOf(a.card)] ?? 9) - (BAND_ORDER[bandOf(b.card)] ?? 9)
    || (KIND_ORDER[a.card.kind] ?? 9) - (KIND_ORDER[b.card.kind] ?? 9) || b.price - a.price);
  // What the empty places are for, in the order a drafter would chase them.
  const wants = [];
  if (!keepers) wants.push('Keeper');
  for (let i = bowlers; i < bowlNeed; i++) wants.push('Bowler');

  const slots = filled.map(s => {
    const c = s.card, isNew = SQUAD_SEEN.size && !SQUAD_SEEN.has(c.person_id);
    return `
      <div class="auc-slot filled ${crestClass(c.crest)}${isNew ? ' new' : ''}"
        onclick='showStat(${JSON.stringify(c).replace(/'/g, "&#39;")})'>
        <div class="auc-slot-top">${ICON[c.kind] || ''}${c.overseas === true ? '<em class="auc-slot-os">OS</em>' : ''}
          ${c.rating != null ? `<i class="auc-slot-rt">${c.rating}</i>` : statusTag(c)}</div>
        <span>${esc(c.name)}</span>${bandTag(c)}<b class="${tierOf(s.price)}">${s.legend ? 'Legend · free' : cr(s.price) + (s.retained ? ' · kept' : '')}</b>
      </div>`;
  });
  for (let i = 0; i < open; i++){
    const want = wants[i];
    slots.push(want ? `<div class="auc-slot want"><span>${want}</span><em>needed</em></div>`
                    : '<div class="auc-slot"></div>');
  }
  $('#aucSquad').innerHTML = slots.join('');
  SQUAD_SEEN = new Set(cards.map(c => c.person_id));
  if (!SQUAD_SEEN.size) SQUAD_SEEN = new Set(['']);   // an empty squad has "seen" nothing yet
}

// --- bidding -------------------------------------------------------------------------------

function renderBidControls(){
  const d = A;
  document.querySelectorAll('.room-choice[data-style]').forEach(b =>
    b.classList.toggle('sel', b.dataset.style === BID_STYLE));
  const liveMode = BID_STYLE === 'live';
  $('#aucLive').classList.toggle('hide', !liveMode);
  $('#aucLimit').classList.toggle('hide', liveMode);
  const note = $('#aucNote');
  // [A345] A watcher sees the price, the leader and the clock, and nothing to press -- but
  // the host running the room without a seat keeps the skips.
  // [A377] Someone who has finished their own auction watches the floor the same way.
  const watch = watching() || !!d.you_finished;
  for (const el of [document.querySelector('#aucBidBox .auc-style-row'), $('#aucPassBtn')])
    if (el) el.classList.toggle('hide', watch);
  if (watch){
    $('#aucLive').classList.add('hide');
    $('#aucLimit').classList.add('hide');
    const who = d.you_finished ? "You've finished your auction." : "You're watching.";
    note.textContent = d.paused ? 'Paused by the host.'
      : d.leader ? `${d.leader} lead at ${cr(d.price)}. ${who}` : who;
    const host = window.roomIsHost && window.roomIsHost();
    for (const id of ['#aucSkipLotBtn', '#aucSkipSetBtn', '#aucSkipAllBtn']){
      const b = $(id);
      if (b) b.classList.toggle('hide', !host);
    }
    startCountdown();
    return;
  }

  if (!d.can_bid){
    $('#aucBidBtn').disabled = true;
    $('#aucLimitBtn').disabled = true;
    note.textContent = `You can bid at most ${cr(d.max_bid)} and still fill your squad.`;
  } else {
    $('#aucBidBtn').disabled = false;
    $('#aucLimitBtn').disabled = false;
    $('#aucBidBtn').textContent = `Bid ${cr(d.next_price)}`;
    const floor = Math.max(d.next_price, d.your_bid || 0);
    if (LIMIT == null || LIMIT < floor || (A._limitLot !== d.lot.lot)) LIMIT = floor;
    A._limitLot = d.lot.lot;
    renderLimit();
    note.textContent = d.your_bid
      ? `Outbid. You bid ${cr(d.your_bid)}; ${d.leader} lead at ${cr(d.price)}.`
      : (d.bids.length ? '' : 'Bidding opens at the base price.');
  }
  $('#aucPassBtn').textContent = d.your_bid ? 'Let him go' : 'Not interested';
  if (AUCTION_ROOM){
    if (d.leader === d.you) note.textContent = 'You lead. Waiting on the room…';
    else if (d.your_limit) note.textContent = `Your limit of ${cr(d.your_limit)} is bidding for you.`;
    // [A170] A Skip used to leave the floor looking open while the room had already
    // counted you out, so the other side's next bid hammered the lot on you.
    else if (d.you_skipping === 'set') note.textContent = 'The host skipped this set.';
    else if (d.you_skipping === 'all') note.textContent = 'The host skipped to the end.';
    else if (d.you_done) note.textContent = 'You passed on this one.';
    $('#aucPassBtn').disabled = d.you_done || d.leader === d.you;
    // [A171] Skipping a set or to the end moves the whole room on: the host's call alone.
    // [A249] So does skipping one player.
    const host = window.roomIsHost && window.roomIsHost();
    for (const id of ['#aucSkipLotBtn', '#aucSkipSetBtn', '#aucSkipAllBtn']){
      const b = $(id);
      if (b) b.classList.toggle('hide', !host);
    }
    if (d.paused) note.textContent = 'Paused by the host.';
    // In a room the clock is everyone's, whichever way you bid.
    startCountdown();
    return;
  }

  if (liveMode) startCountdown(); else stopCountdown();
}

function renderLimit(){
  $('#aucLimitVal').textContent = cr(LIMIT);
  // [A371] Never "Bid ₹X": a limit is a promise to stop there, and a button that read like
  // the live Bid at the same price is how a mis-tap lost players at the base price.
  $('#aucLimitBtn').textContent = `Set my limit: ${cr(LIMIT)}`;
}

function nudgeLimit(dir){
  const floor = Math.max(A.next_price, A.your_bid || 0);
  LIMIT = dir > 0 ? Math.min(stepUp(LIMIT), A.max_bid) : Math.max(stepDown(LIMIT, floor), floor);
  renderLimit();
}

function jumpLimit(lakh){
  let p = LIMIT;
  const target = Math.min(LIMIT + lakh, A.max_bid);
  while (stepUp(p) <= target) p = stepUp(p);
  LIMIT = p;
  renderLimit();
}

// Room mode: what a single-player move means as a ROOM move. Each names the lot on screen
// [A146], so one that arrives after that lot closed is refused rather than landing on the
// next player -- and so the room can safely retry it if the answer is lost.
function roomMove(path, body){
  const on = (A && A.lot) ? {lot: A.lot.lot, round: A.lot.round} : {};
  if (path === 'bid' && body.done) return ['limit', {max: body.ceiling, ...on}];
  if (path === 'bid') return ['bid', {price: body.ceiling, ...on}];
  if (path === 'pass') return ['pass', {...body, ...on}];
  // [A241] An answer names its question, so the room can resend it if the line is stuck.
  if (path === 'rtm') return ['rtm', {...body, ...on, kind: A.rtm && A.rtm.kind}];
  return [path, body];
}

async function send(path, body, ctrl){
  if (BUSY) return;
  BUSY = true;
  stopCountdown();
  // The controls lock while an exchange plays out, visibly: a click that lands mid-
  // animation used to be swallowed by the BUSY guard while a stale "Bid ₹2 cr" still
  // looked pressable -- found by clicking it, not by reading the code.
  $('#aucBidBox').classList.add('rolling');
  $('#aucNote').textContent = 'The auctioneer takes bids…';
  // Not busyClick: that dims the whole section, and the exchange that plays out next is
  // the one moment the floor most needs to be watched.
  try {
    const d = AUCTION_ROOM
      ? await window.roomAuctionPost(...roomMove(path, body))
      : await api(`/api/auction/${A.state}/${path}`, {method: 'POST', retry: true,
          headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    if (d) await apply(d, true);
  } catch(e){
    slip(e.message);
    if (A && A.phase === 'bid' && BID_STYLE === 'live') startCountdown();
  } finally {
    BUSY = false;
    $('#aucBidBox').classList.remove('rolling');
  }
}

function liveBid(ctrl){ send('bid', {ceiling: A.next_price, done: false}, ctrl); }
function limitBid(ctrl){ send('bid', {ceiling: LIMIT, done: true}, ctrl); }
function passLot(scope, ctrl){
  if (AUCTION_ROOM && scope === 'set'
      && !confirm('Skip the rest of this set for everyone in the room?')) return;
  if (scope === 'player' && !confirm(`Skip ${A.lot ? A.lot.card.name : 'this player'} for everyone? `
      + 'Every player passes and the computer teams finish the bidding.')) return;
  send('pass', {scope}, ctrl);
}
function skipRest(ctrl){
  if (!confirm(AUCTION_ROOM
      ? 'Skip to the end for everyone? Every player passes on all the lots left, and the fill round completes each squad at ₹30L a player.'
      : 'Pass on every player left? The fill round will complete your squad at ₹30L each.')) return;
  send('pass', {scope: 'all'}, ctrl);
}

// [A249] The host's pause. While paused nobody can act, so every button but the host's
// Resume is dimmed (`.paused`), and every clock on the page reads the time that was left.
let PAUSE_TICK = null;
function renderPauseBar(d){
  const bar = $('#aucPauseBar');
  if (!bar) return;
  clearInterval(PAUSE_TICK); PAUSE_TICK = null;
  const host = !!(window.roomIsHost && window.roomIsHost());
  const live = d.phase !== 'complete' && !d.pre_auction;    // [A363] nothing to pause yet
  $('#roomAuction').classList.toggle('paused', !!d.paused);
  bar.classList.toggle('hide', !(d.paused || (host && live)));
  bar.classList.toggle('on', !!d.paused);
  const btn = $('#aucPauseBtn');
  btn.classList.toggle('hide', !host);
  btn.textContent = d.paused ? 'Resume' : 'Pause the auction';
  renderSpeed(d, host && live);
  const fast = d.speed && d.speed !== 'standard';
  if (fast && live) bar.classList.remove('hide');          // [A369] everyone sees a changed speed
  const text = $('#aucPauseText');
  if (!d.paused){
    text.textContent = fast ? `${SPEED_NAMES[d.speed]} clock · ${d.lot_seconds}s a lot · a bid leaves ${d.bid_window}s`
      : 'Host controls';
    return;
  }
  const tick = () => {
    const s = Math.max(0, Math.ceil(window.roomAuctionDeadline()));
    text.textContent = `Paused by the host · carries on by itself in ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };
  tick();
  PAUSE_TICK = setInterval(tick, 1000);
}
// [A363] Before the bidding: what stage the room is in, the schedule, and the host's two
// buttons -- lock this stage, start the bidding (which locks anything still open). A person
// who joined late may move to another franchise a computer team holds; the host may remove
// a person, whose franchise goes back to a computer team.
function renderPreBar(d){
  if (!AUCTION_ROOM) return;
  let bar = document.getElementById('aucPreBar');
  if (!bar){
    bar = document.createElement('div');
    bar.id = 'aucPreBar';
    bar.className = 'auc-prebar hide';
    $('#aucPauseBar').insertAdjacentElement('beforebegin', bar);
  }
  if (!d.pre_auction){ bar.classList.add('hide'); bar.innerHTML = ''; return; }
  const host = !!(window.roomIsHost && window.roomIsHost());
  const info = (window.roomPreInfo && window.roomPreInfo()) || {};
  const stage = d.pre_stage;
  const label = stage === 'pretrade' ? 'Trade window' : stage === 'gate' ? 'Ready to bid'
    : 'Retentions';
  const waiting = d.waiting_on || [];
  const lock = stage === 'pretrade' ? 'Close trades'
    : (stage === 'retain' || stage === 'preretain') ? 'Lock retentions' : null;
  const free = (info.cpuFranchises || []);
  const keep = document.activeElement && bar.contains(document.activeElement);
  bar.classList.remove('hide');
  if (keep) return;                          // never redraw a select under the cursor
  bar.innerHTML = `
    <div class="pb-main">
      <span class="pb-stage">Before the bidding · ${label}</span>
      <span class="pb-note">No clock. ${waiting.length && stage !== 'gate'
        ? `Waiting on ${esc(waiting.join(', '))}.` : ''} The bidding starts when the host
        presses Start bidding.${info.scheduled ? ' ' + esc(info.scheduled) + '.' : ''}</span>
    </div>
    <div class="pb-acts">
      ${d.you && free.length ? `<select id="aucPreSwitch" aria-label="Move to a free franchise">
          <option value="">Move to…</option>${free.map(f => `<option value="${f}">${f}</option>`).join('')}
        </select><button class="act minor" onclick="preSwitch(this)">Move</button>` : ''}
      ${host && info.people && info.people.length ? `<select id="aucPreKick" aria-label="Remove a player">
          <option value="">Remove…</option>${info.people.map(p => `<option value="${esc(p.id)}">${esc(p.name)}${p.franchise ? ' · ' + p.franchise : ''}</option>`).join('')}
        </select><button class="act minor" onclick="preKick(this)">Remove</button>` : ''}
      ${host && lock ? `<button class="act" onclick="preLock(this)">${lock}</button>` : ''}
      ${host ? `<button class="act lead" onclick="preStartBidding(this)">Start bidding</button>` : ''}
    </div>`;
}
async function preLock(ctrl){
  ctrl.disabled = true;
  try { await window.roomAuctionPost('lock', {stage: A.pre_stage}); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}
async function preStartBidding(ctrl){
  const waiting = (A && A.pre_stage !== 'gate' && A.waiting_on) || [];
  if (waiting.length && !confirm(`${waiting.join(', ')} ${waiting.length === 1 ? 'has' : 'have'} not finished. `
      + `Anyone who has not chosen keeps what a computer team would. Start the bidding now?`)) return;
  ctrl.disabled = true;
  try { await window.roomAuctionPost('bid-start', {}); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}
async function preSwitch(ctrl){
  const short = $('#aucPreSwitch').value;
  if (!short) return;
  ctrl.disabled = true;
  try { await window.roomPreSwitch(short); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}
async function preKick(ctrl){
  const sel = $('#aucPreKick');
  const id = sel.value;
  if (!id) return;
  const name = sel.options[sel.selectedIndex].textContent;
  if (!confirm(`Remove ${name}? Their franchise goes back to a computer team.`)) return;
  ctrl.disabled = true;
  try { await window.roomPreKick(id); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}

// [A374] The host's seats bar, once the bidding has started: give a seat to someone who has
// arrived (their own back, or one a player is leaving), and in a Pro room remove a person (a
// computer team runs the franchise) or give a computer team's franchise away. Built here, as
// the pre-auction bar is; drawn on every poll, since an arrival moves no version.
function renderSeatBar(){
  if (!AUCTION_ROOM) return;
  let bar = document.getElementById('aucSeatBar');
  if (!bar){
    bar = document.createElement('div');
    bar.id = 'aucSeatBar';
    bar.className = 'auc-prebar auc-seatbar hide';
    $('#aucPauseBar').insertAdjacentElement('beforebegin', bar);
  }
  const info = (window.roomSeatInfo && window.roomSeatInfo()) || {ops: [], arrivals: []};
  const ops = info.ops || [];
  const pro = ops.includes('cpu');
  const arr = info.arrivals || [];
  if (!ops.length || (!pro && !arr.length) || (A && (A.pre_auction || A.phase === 'complete'))){
    bar.classList.add('hide'); bar.innerHTML = ''; return;
  }
  bar.classList.remove('hide');
  if (document.activeElement && bar.contains(document.activeElement)) return;
  const name = a => a.player_id === info.me ? 'You' : a.name;
  const people = info.people || [];
  const targets = people.map(p => `<option value="seat:${esc(p.id)}">${esc(p.franchise || '')} · ${esc(p.name)}</option>`)
    .concat(pro ? (info.cpu || []).map(f => `<option value="fr:${esc(f)}">${esc(f)} · computer team</option>`) : []);
  bar.innerHTML = `
    <div class="pb-main">
      <span class="pb-stage">Seats</span>
      <span class="pb-note">${arr.length
        ? `${arr.map(a => esc(name(a))).join(', ')} ${arr.length === 1 ? 'is' : 'are'} in the room without a seat.`
        : 'Anyone who joins with the room code now waits here for a seat.'}</span>
    </div>
    <div class="pb-acts">
      ${arr.length && targets.length ? `<span class="sb-row"><select id="aucSeatWho" aria-label="Who takes a seat">
          <option value="">Who…</option>${arr.map(a => `<option value="${esc(a.player_id)}">${esc(name(a))}</option>`).join('')}
        </select><select id="aucSeatTo" aria-label="Which seat">
          <option value="">Seat…</option>${targets.join('')}
        </select><button class="act minor" onclick="seatGive(this)">Give seat</button></span>` : ''}
      ${pro && people.length ? `<span class="sb-row"><select id="aucSeatOut" aria-label="Remove a player">
          <option value="">Remove…</option>${people.map(p => `<option value="${esc(p.id)}">${esc(p.franchise || '')} · ${esc(p.name)}</option>`).join('')}
        </select><button class="act minor" onclick="seatRemove(this)">Remove</button></span>` : ''}
    </div>`;
}
async function seatGive(ctrl){
  const who = $('#aucSeatWho'), to = $('#aucSeatTo');
  if (!who.value || !to.value){ slip('Choose who, and which seat.'); return; }
  const whoName = who.options[who.selectedIndex].textContent;
  const label = to.options[to.selectedIndex].textContent;
  const [kind, val] = [to.value.slice(0, to.value.indexOf(':')), to.value.slice(to.value.indexOf(':') + 1)];
  const body = kind === 'seat' ? {op: 'hand', seat: val, to: who.value}
                               : {op: 'seat', franchise: val, to: who.value};
  const msg = kind === 'seat'
    ? `Give ${label} to ${whoName}? The player there loses the seat; the squad and purse go with it.`
    : `Give ${val} to ${whoName}? They bid for it from now on, with the squad and purse it has.`;
  if (!confirm(msg)) return;
  ctrl.disabled = true;
  try { await window.roomSeatChange(body); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}
async function seatRemove(ctrl){
  const sel = $('#aucSeatOut');
  if (!sel.value) return;
  const label = sel.options[sel.selectedIndex].textContent;
  if (!confirm(`Remove ${label}? A computer team runs the franchise from now on.`)) return;
  ctrl.disabled = true;
  try { await window.roomSeatChange({op: 'cpu', seat: sel.value}); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}

// The seconds left on the current stage: frozen at what was left while paused.
function stageLeft(){ return A && A.paused ? A.paused_left : window.roomAuctionDeadline(); }
// [A369] The host's speed: three presets, from the next lot. Standard is the room's own
// clocks. Built here rather than in room.html, beside the pause button it sits with.
const SPEED_NAMES = {quick: 'Quick', standard: 'Standard', relaxed: 'Relaxed'};
function renderSpeed(d, show){
  let seg = document.getElementById('aucSpeed');
  if (!seg){
    seg = document.createElement('div');
    seg.id = 'aucSpeed';
    seg.className = 'auc-speed';
    seg.setAttribute('role', 'group');
    seg.setAttribute('aria-label', 'Auction speed');
    seg.innerHTML = Object.entries(SPEED_NAMES).map(([k, v]) =>
      `<button type="button" data-speed="${k}" onclick="setSpeed('${k}', this)">${v}</button>`).join('');
    $('#aucPauseBtn').insertAdjacentElement('beforebegin', seg);
  }
  seg.classList.toggle('hide', !show);
  seg.title = d.lot_seconds ? `Now ${d.lot_seconds}s a lot, a bid leaves ${d.bid_window}s. Changes from the next lot.` : '';
  seg.querySelectorAll('button').forEach(b => {
    const on = b.dataset.speed === (d.speed || 'standard');
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}
async function setSpeed(v, ctrl){
  if (!A || (A.speed || 'standard') === v) return;
  ctrl.disabled = true;
  try { await window.roomAuctionPost('speed', {speed: v}); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}

// --- [A377] finishing your own auction -------------------------------------------------------
//
// A person happy with their squad finishes without waiting for the host: they pass on every
// lot left, name nobody, have any place they still owe filled with the best player on offer,
// and see their squad while the room bids on. They can come back while lots are still being
// sold, and still pick their twelve with everyone else.

let DONE_WATCH = false;          // finished, but watching the floor rather than the squad

function finishedNow(d){
  return !!(AUCTION_ROOM && d && d.you_finished && !d.squad_final
            && !['twelve', 'trade', 'complete'].includes(d.phase));
}

// The places a squad still owes, as the fill round counts them: to the minimum in a mini
// auction, every open place otherwise.
function placesOwed(d){
  const have = (d.squad || []).length;
  return Math.max(0, (d.squad_min != null ? d.squad_min : d.squad_size) - have);
}

function renderFinishBar(d){
  const bar = $('#aucFinishBar');
  if (!bar) return;
  const finished = finishedNow(d);
  const show_ = AUCTION_ROOM && !watching() && (d.can_finish || (finished && DONE_WATCH));
  bar.classList.toggle('hide', !show_);
  if (!show_) return;
  const acts = $('#aucFinishActs');
  if (finished){
    $('#aucFinishText').textContent = "You've finished your auction";
    acts.innerHTML = `<button class="act minor" onclick="doneView(false)">Your squad sheet</button>${
      d.can_unfinish ? '<button class="act minor" onclick="finishAuction(false, this)">Back to bidding</button>' : ''}`;
  } else {
    $('#aucFinishText').textContent = 'Happy with your squad?';
    acts.innerHTML = '<button class="act minor" onclick="finishAuction(true, this)">Finish my auction</button>';
  }
}

function renderDone(){
  const d = A, owed = placesOwed(d);
  const lot = d.lot ? ` Lot ${d.lot.lot + 1} of ${d.lot.lots_total} is on the block.` : '';
  $('#aucDoneText').textContent = (owed
    ? `The room bids on without you. When the bidding ends, the fill round adds ${owed} `
      + `player${owed === 1 ? '' : 's'} at ₹30L each, the best on offer.`
    : 'The room bids on without you. Your squad is complete.')
    + ` You pick your twelve when everyone has finished.${lot}`;
  $('#aucDoneActs').innerHTML = `<button class="act" onclick="doneView(true)">Watch the floor</button>${
    d.can_unfinish ? '<button class="act" onclick="finishAuction(false, this)">Back to bidding</button>' : ''}`;
  ssRender('aucDone', true);
  if (!(d.squad || []).length)
    $('#aucDoneText').textContent = 'You have not bought anyone yet. ' + $('#aucDoneText').textContent;
}

function doneView(watchFloor){
  DONE_WATCH = !!watchFloor;
  if (A) apply(A, false);
}

async function finishAuction(on, ctrl){
  if (!A) return;
  if (on){
    const owed = placesOwed(A);
    if (!confirm('Finish your auction? You pass on every player left and stop being waited for.'
        + (owed ? ` The fill round will add ${owed} player${owed === 1 ? '' : 's'} at ₹30L, the best on offer.` : '')
        + ' You can come back while players are still being sold.')) return;
  }
  if (ctrl) ctrl.disabled = true;
  try {
    DONE_WATCH = false;
    await window.roomAuctionPost('finish', {on});
  } catch(e){ slip(e.message); }
  finally { if (ctrl) ctrl.disabled = false; }
}

async function togglePause(ctrl){
  if (!A) return;
  ctrl.disabled = true;
  try { await window.roomAuctionPost('pause', {on: !A.paused}); }
  catch(e){ slip(e.message); }
  finally { ctrl.disabled = false; }
}

// Live mode's countdown. Only the human is waited on -- the computer teams have already
// decided -- so the clock is pressure rather than fairness, and running out simply means
// "not going higher".
function startCountdown(){
  stopCountdown();
  if (!A || A.phase !== 'bid') return;
  if (AUCTION_ROOM) return startRoomCountdown();
  const ring = $('#aucRing'), fill = $('#aucRingFill'), num = $('#aucRingNum');
  const total = LIVE_SECONDS * 1000, start = performance.now(), C = 2 * Math.PI * 19;
  ring.classList.remove('hide');
  fill.style.strokeDasharray = C;
  let lastWhole = null;
  const tick = () => {
    const left = Math.max(0, total - (performance.now() - start));
    fill.style.strokeDashoffset = C * (1 - left / total);
    num.textContent = Math.ceil(left / 1000);
    const whole = Math.ceil(left / 1000);
    if (whole !== lastWhole && whole > 0 && whole <= 3){ play('tick'); announceClosing(whole); showClosing(whole); }
    lastWhole = whole;
    ring.classList.toggle('urgent', left < 3000);
    if (left <= 0){ stopCountdown(); passLot('lot', null); }
  };
  tick();
  COUNTDOWN = setInterval(tick, 100);
}
// A room's lot clock is the SERVER's deadline, the same for everybody; running out closes
// the lot on the server, never here -- this only shows how long is left.
function startRoomCountdown(){
  const ring = $('#aucRing'), fill = $('#aucRingFill'), num = $('#aucRingNum');
  const C = 2 * Math.PI * 19, total = Math.max(A.lot_seconds || 15, A.bid_window || 10);   // [A369]
  ring.classList.remove('hide');
  fill.style.strokeDasharray = C;
  let lastWhole = null;
  const tick = () => {
    const left = Math.max(0, stageLeft());
    fill.style.strokeDashoffset = C * (1 - Math.min(1, left / total));
    num.textContent = Math.ceil(left);
    const whole = Math.ceil(left);
    if (A.paused) clearClosing();
    else if (whole !== lastWhole && whole > 0 && whole <= 3){ play('tick'); announceClosing(whole); showClosing(whole); }
    if (whole > 3) clearClosing();
    lastWhole = whole;
    ring.classList.toggle('urgent', left < 4);
  };
  tick();
  COUNTDOWN = setInterval(tick, 200);
}

function stopCountdown(){
  clearInterval(COUNTDOWN); COUNTDOWN = null;
  clearClosing();
  const ring = $('#aucRing');
  if (ring) ring.classList.add('hide');
}

document.addEventListener('keydown', e => {
  if (!A || A.phase !== 'bid' || e.target.tagName === 'INPUT') return;
  if (e.key === 'b' || e.key === 'B' || e.key === ' '){
    e.preventDefault();
    if (!A.can_bid) return;
    BID_STYLE === 'live' ? liveBid($('#aucBidBtn')) : limitBid($('#aucLimitBtn'));
  } else if (e.key === 'n' || e.key === 'N'){
    passLot('lot', $('#aucPassBtn'));
  }
});

// --- retentions [A138] --------------------------------------------------------------------

function retentionPeople(){
  // The pool is strongest first; group it by player, keeping that order.
  const people = new Map();
  for (const p of A.retention_pool){
    if (!people.has(p.card.person_id)) people.set(p.card.person_id, []);
    people.get(p.card.person_id).push(p);
  }
  return [...people.values()];
}

function renderRetain(){
  const people = retentionPeople();
  // [A141] In a room the picks are sealed; say how a shared legend is settled.
  const note = $('#aucRetainRule');
  if (AUCTION_ROOM && !note){
    $('#aucRetain .auc-lede').insertAdjacentHTML('afterend', `<p class="auc-lede" id="aucRetainRule"
      style="margin-top:10px">Picks are sealed. If someone else keeps a player you keep too, he
      goes to the franchise that had his better season, and the place you lose becomes a
      Right to Match card.</p>`);
  }
  const picked = new Set(RETAIN);
  $('#aucRetainCount').textContent = `${people.length} players`;
  $('#aucRetainList').innerHTML = people.map(seasons => {
    const pid = seasons[0].card.person_id;
    const showing = RETAIN_SEASON[pid] ?? seasons[0].index;
    const cur = seasons.find(p => p.index === showing) || seasons[0];
    const kept = seasons.some(p => picked.has(p.index));
    const c = cur.card;
    const choose = seasons.length > 1
      ? `<select class="auc-season" onchange="pickSeason('${pid}', +this.value)" ${kept ? 'disabled' : ''}>
           ${seasons.map(p => `<option value="${p.index}" ${p.index === cur.index ? 'selected' : ''}>
             ${p.card.season_year} · ${p.card.rating}</option>`).join('')}
         </select>`
      : `<span class="auc-season-one">${c.season_year}</span>`;
    return `<div class="auc-retain-row${kept ? ' kept' : ''}">
      ${ICON[c.kind] || ''}${keeperBadge(c)}
      <span class="auc-retain-name" onclick='showStat(${JSON.stringify(c).replace(/'/g, "&#39;")})'>${c.name}
        ${bandTag(c)}${c.overseas ? '<em class="auc-tag os">Overseas</em>' : ''}${skillChips(c, true)}</span>
      ${choose}${ratingBadge(c, true)}
      <button class="act minor" onclick="toggleRetain(${cur.index})">${kept ? 'Release' : 'Keep'}</button>
    </div>`;
  }).join('');

  const slabs = A.retention_slabs;
  const byIndex = new Map(A.retention_pool.map(p => [p.index, p.card]));
  const spend = RETAIN.reduce((sum, _, i) => sum + slabs[i], 0);
  $('#aucRetainSpend').textContent = spend ? cr(spend) : '';
  $('#aucRetainSum').innerHTML = `
    ${RETAIN.map((i, n) => `<div class="auc-kept-row"><span>${n + 1}.</span>
        <b>${byIndex.get(i).name} ${bandTag(byIndex.get(i))}</b><em>${byIndex.get(i).season_year}</em><i>${cr(slabs[n])}</i></div>`).join('')
      || `<div class="note">${A.retention_slabs.length ? 'Nobody kept yet. You can start with a full purse and ' + Math.min(A.rtm_cards ?? A.rtm_places, A.rtm_places) + ' Right to Match cards.' : 'No retentions in this room: everybody starts with a full purse.'}</div>`}
    <div class="auc-retain-totals">
      <div><b>${cr(A.purse_total - spend)}</b><span>purse for the auction</span></div>
      <div><b>${Math.min(A.rtm_cards ?? A.rtm_places, A.rtm_places - RETAIN.length)}</b><span>Right to Match cards</span></div>
    </div>`;
  $('#aucRetainBtn').disabled = RETAIN.length === 0;
  if (AUCTION_ROOM && A.pre_auction){                       // [A363]
    $('#aucRetainBtn').textContent = 'Save my retentions';
    preCancelButton($('#aucRetainBtn'));
  }
}

// [A363] Leave a reopened retention as it was.
function preCancelButton(after){
  const old = document.getElementById('aucPreCancel');
  if (!EDITING_RETAIN){ if (old) old.remove(); return; }
  if (old || !after) return;
  const b = document.createElement('button');
  b.id = 'aucPreCancel';
  b.className = 'act';
  b.textContent = 'Keep what I had';
  b.onclick = () => { EDITING_RETAIN = false; apply(A, false); };
  after.parentNode.appendChild(b);
}

// --- retentions before a Pro mini room's auction [A350] --------------------------------------
//
// Keep or release your real retained squad, and re-sign players your franchise released after
// 2026, at their salaries. What the screen adds up is for you to see as you choose; the server
// checks the same limits again when you submit.

const PRE = {release: new Set(), resign: new Set()};

function preSection(){
  let el = $('#aucPreRetain');
  if (!el){
    el = document.createElement('section');
    el.id = 'aucPreRetain';
    el.className = 'hide';
    $('#aucRetain').insertAdjacentElement('afterend', el);
  }
  return el;
}

function preTotals(p){
  const out = p.squad.filter(x => PRE.release.has(x.person_id));
  const back = p.released.filter(x => PRE.resign.has(x.person_id));
  const kept = p.squad.filter(x => !PRE.release.has(x.person_id)).concat(back);
  const purse = p.purse + out.reduce((a, x) => a + x.salary, 0) - back.reduce((a, x) => a + x.salary, 0);
  const reserve = p.min_price * Math.max(0, p.squad_min - kept.length);
  const overseas = kept.filter(x => x.card.overseas).length;
  const problems = [];
  if (kept.length > p.squad_size) problems.push(`${kept.length} players: at most ${p.squad_size}`);
  if (overseas > p.overseas_cap) problems.push(`${overseas} overseas: at most ${p.overseas_cap}`);
  if (purse < reserve) problems.push(`${cr(Math.max(purse, 0))} left: you need ${cr(reserve)} to reach ${p.squad_min} players`);
  return {kept: kept.length, overseas, purse, reserve, problems};
}

function preRow(x, on, verb, offVerb, fn){
  const c = x.card;
  return `<div class="auc-retain-row${on ? ' kept' : ''}">
    ${ICON[c.kind] || ''}${keeperBadge(c)}
    <span class="auc-retain-name">${c.name}
      ${bandTag(c)}${c.overseas ? '<em class="auc-tag os">Overseas</em>' : ''}</span>
    <span class="auc-season-one">${cr(x.salary)}</span>
    <button class="act ${on ? 'lead' : 'minor'}" onclick="${fn}('${x.person_id}')">${on ? offVerb : verb}</button>
  </div>`;
}

function renderPreRetain(){
  const p = A.pre_retain;
  if (!p) return;
  for (const id of [...PRE.release]) if (!p.squad.some(x => x.person_id === id)) PRE.release.delete(id);
  for (const id of [...PRE.resign]) if (!p.released.some(x => x.person_id === id)) PRE.resign.delete(id);
  const t = preTotals(p);
  preSection().innerHTML = `
    <div class="auc-hero">
      <div class="auc-kicker">Before the auction · retentions</div>
      <h2 class="auc-title">Shape your <span>squad</span></h2>
      <p class="auc-lede">Release anyone: his salary goes back into your purse and he goes into
        the auction. Re-sign a player your franchise let go after 2026, at his 2026 salary.
        ${A.pre_auction ? 'Choices are sealed, and you can change them until the host starts the bidding.'
          : 'Choices are sealed, and running out of time keeps everyone.'} <b id="preClock">—</b></p>
    </div>
    <div class="auc-retain">
      <div class="col">
        <div class="col-head"><span>Your squad</span><em>${p.squad.length} players</em></div>
        <div class="col-scroll">${p.squad.map(x => preRow(x, PRE.release.has(x.person_id),
            'Release', 'Released · undo', 'preRelease')).join('')}</div>
        <div class="col-head" style="margin-top:14px"><span>Released by your franchise</span>
          <em>${p.released.length} players</em></div>
        <div class="col-scroll">${p.released.map(x => preRow(x, PRE.resign.has(x.person_id),
            'Re-sign', 'Re-signed · undo', 'preResign')).join('')
          || '<div class="note">Nobody your franchise released can be re-signed.</div>'}</div>
      </div>
      <div class="col">
        <div class="col-head"><span>Going into the auction</span></div>
        <div class="auc-retain-totals">
          <div><b>${cr(t.purse)}</b><span>purse</span></div>
          <div><b>${t.kept} / ${p.squad_size}</b><span>players</span></div>
          <div><b>${t.overseas} / ${p.overseas_cap}</b><span>overseas</span></div>
        </div>
        ${t.reserve ? `<div class="note">${cr(t.reserve)} of it is kept back to reach ${p.squad_min} players at ${cr(p.min_price)} each.</div>` : ''}
        ${t.problems.length ? `<div class="trd-errors">${t.problems.map(e => `<div>✕ ${esc(e)}</div>`).join('')}</div>` : ''}
        <div class="foot-actions">
          <button class="act lead" onclick="submitPre(this)" ${t.problems.length ? 'disabled' : ''}>${A.pre_auction ? 'Save my retentions' : 'Confirm and go to the auction'}</button>
          <button class="act" onclick="submitPre(this, true)">Keep everyone</button>
          ${A.pre_auction && EDITING_RETAIN ? `<button class="act" onclick="EDITING_RETAIN=false; apply(A, false)">Keep what I had</button>` : ''}
        </div>
      </div>
    </div>`;
  startPhaseClock('#preClock', 15, s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`);
}

function preRelease(id){ PRE.release.has(id) ? PRE.release.delete(id) : PRE.release.add(id); renderPreRetain(); }
function preResign(id){ PRE.resign.has(id) ? PRE.resign.delete(id) : PRE.resign.add(id); renderPreRetain(); }

function submitPre(ctrl, nobody){
  busyClick(ctrl, 'Sending…', async () => {
    try {
      const body = nobody ? {release: [], resign: []}
        : {release: [...PRE.release], resign: [...PRE.resign]};
      EDITING_RETAIN = false;
      const d = await window.roomAuctionPost('pre-retain', body);
      if (d) await apply(d, false);
    } catch(e){ slip(e.message); }
  });
}

function pickSeason(pid, index){ RETAIN_SEASON[pid] = index; renderRetain(); }

function toggleRetain(index){
  const pos = RETAIN.indexOf(index);
  if (pos >= 0){ RETAIN.splice(pos, 1); renderRetain(); return; }
  if (RETAIN.length >= A.retention_slabs.length){
    slip(A.retention_slabs.length ? `At most ${A.retention_slabs.length} retention${A.retention_slabs.length === 1 ? '' : 's'}.` : 'No retentions in this room.');
    return;
  }
  RETAIN.push(index);
  renderRetain();
}

function confirmRetain(ctrl, nobody){
  busyClick(ctrl, A && A.pre_auction ? 'Saving…' : 'Opening the auction…', async () => {
    try {
      const picks = nobody ? [] : RETAIN;
      EDITING_RETAIN = false;
      const d = AUCTION_ROOM ? await window.roomAuctionPost('retain', {picks})
        : await api(`/api/auction/${A.state}/retain`, {method: 'POST', retry: true,
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify({picks})});
      if (d) await apply(d, false);
    } catch(e){ slip(e.message); }
  });
}

// --- Right to Match [A138] ------------------------------------------------------------------

let RAISE = null;

function openRtm(){
  const d = A, r = d.rtm, c = d.lot.card;
  play('attention');
  const who = `<b>${c.name}</b> <em>${[c.franchise, c.season_year].filter(Boolean).join(' · ')}</em>`;
  let body;
  if (r.kind === 'rtm_use'){
    body = `
      <div class="over-line">Right to Match · ${cardsLeft(d)}</div>
      <div class="call">Your old player</div>
      <p>${who} has gone to ${chip(r.other)} for <b>${cr(r.price)}</b>.</p>
      <p class="room-note">Play a card and ${r.other} get one final raise. Match it and he is
        yours; don't, and they keep him at the raised price. A card is only spent if you match.</p>
      <div class="actions"><button class="act lead" onclick="answerRtm(true, this)">Use Right to Match</button>
        <button class="act" onclick="answerRtm(false, this)">Let him go</button></div>`;
  } else if (r.kind === 'rtm_match'){
    body = `
      <div class="over-line">Right to Match · the final raise</div>
      <div class="call">${r.other} raise to ${cr(r.price)}</div>
      <p>Match it and ${who} is yours for <b>${cr(r.price)}</b>.</p>
      <div class="actions"><button class="act lead" onclick="answerRtm(true, this)"
          ${d.max_bid < r.price ? 'disabled' : ''}>Match ${cr(r.price)}</button>
        <button class="act" onclick="answerRtm(false, this)">Decline</button></div>
      ${d.max_bid < r.price ? `<p class="room-note">You can pay at most ${cr(d.max_bid)} and still fill your squad.</p>` : ''}`;
  } else {
    RAISE = r.price;
    body = `
      <div class="over-line">Right to Match · against you</div>
      <div class="call">${r.other} want him back</div>
      <p>You bought ${who} for <b>${cr(r.price)}</b>, and ${r.other} have played a card. Make one
        final raise: if they match it they take him, if they don't you keep him at that price.</p>
      <div class="auc-limit">
        <button class="act minor" onclick="nudgeRaise(-1)">−</button>
        <div class="auc-limit-val"><span>Final price</span><b id="aucRaiseVal">${cr(RAISE)}</b></div>
        <button class="act minor" onclick="nudgeRaise(1)">+</button>
      </div>
      <div class="actions"><button class="act lead" onclick="answerRtm(true, this)">Raise to <span id="aucRaiseBtn">${cr(RAISE)}</span></button>
        <button class="act" onclick="answerRtm(false, this)">No raise</button></div>`;
  }
  $('#aucRtmBody').innerHTML = `<div class="auc-rtm">${body}</div>`;
  $('#aucRtm').classList.remove('hide');
}

function cardsLeft(d){
  const n = yourTeam(d).rtm;
  return `${n} card${n === 1 ? '' : 's'} left`;
}

function closeRtm(){ const el = $('#aucRtm'); if (el) el.classList.add('hide'); }

function nudgeRaise(dir){
  const floor = A.rtm.price, top = A.rtm.max_raise;
  RAISE = dir > 0 ? Math.min(stepUp(RAISE), top) : Math.max(stepDown(RAISE, floor), floor);
  $('#aucRaiseVal').textContent = cr(RAISE);
  $('#aucRaiseBtn').textContent = cr(RAISE);
}

function answerRtm(yes, ctrl){
  const body = {yes};
  if (A.rtm.kind === 'rtm_raise' && yes) body.price = RAISE;
  send('rtm', body, ctrl);
}

// --- the fill round [A174: rebuilt] -----------------------------------------------------------
//
// The squad's gaps first, then every option the rules allow, as cards a drafter can cut down
// by role, by where the player bats and by overseas, sorted and grouped the way they are
// looking. The index sent to the server is always the option's ORIGINAL place in
// `fill_options`, never its place on screen, so a filter can never take the wrong man.

const FILL_KEY = 'iplegends_fill_view';
let FILL_VIEW = {role: 'all', band: 'any', origin: 'any', sort: 'rating', need: false};
try { Object.assign(FILL_VIEW, JSON.parse(localStorage.getItem(FILL_KEY) || '{}')); } catch(e) {}
const ROLE_CHIPS = [['all', 'All'], ['batter', 'Batters'], ['keeper', 'Keepers'],
                    ['allrounder', 'All-rounders'], ['bowler', 'Bowlers']];
const BAND_CHIPS = [['any', 'Any'], ['top', 'Top 1–3'], ['middle', 'Middle 3–5'],
                    ['finisher', 'Finisher 5–8'], ['tail', 'Lower 8–11']];
const ORIGIN_CHIPS = [['any', 'Any'], ['domestic', 'Domestic'], ['overseas', 'Overseas']];
const FILL_SORTS = [['rating', 'Best rating'], ['position', 'By batting position'],
                    ['role', 'By role'], ['name', 'Name A–Z'], ['season', 'Newest season']];
// [A298] with ratings hidden there is no rating to sort on, and every card says 2027
const fillSorts = () => A && A.ratings_hidden
  ? FILL_SORTS.filter(([k]) => k !== 'rating' && k !== 'season') : FILL_SORTS;
const ROLE_NAME = {batter: 'Batters', keeper: 'Wicketkeepers', allrounder: 'All-rounders',
                   bowler: 'Bowlers', unrated: 'Others'};
const BAND_NAME = {top: 'Top order · bats 1–3', middle: 'Middle order · bats 3–5',
                   finisher: 'Finishers · bat 5–8', tail: 'Lower order · bats 8–11'};

function roleMatch(c, role){
  if (role === 'all') return true;
  if (role === 'keeper') return !!c.keeper_eligible;
  return c.kind === role;
}
function originMatch(c, origin){
  return origin === 'any' || (origin === 'overseas') === (c.overseas === true);
}
// What the squad still lacks for a legal twelve, from the predicates the twelve check uses.
function squadGaps(d){
  const cards = d.squad.map(s => s.card);
  const bowlNeed = (META && META.bowlers_needed) || 5;
  return {keeper: !cards.some(c => c.keeper_eligible), bowlNeed,
          bowlers: Math.max(0, bowlNeed - cards.filter(c => c.has_bowl).length)};
}
function fillsGap(c, gaps){
  const out = [];
  if (gaps.keeper && c.keeper_eligible) out.push('keeper');
  if (gaps.bowlers && c.has_bowl) out.push('bowling option');
  return out;
}
function setFillView(key, value){
  FILL_VIEW[key] = FILL_VIEW[key] === value && key === 'need' ? !value : value;
  try { localStorage.setItem(FILL_KEY, JSON.stringify(FILL_VIEW)); } catch(e) {}
  renderFill();
}
function chipRow(label, key, chips, counts){
  return `<div class="row"><span class="lbl">${label}</span>${chips.map(([v, t]) =>
    `<button class="fchip${FILL_VIEW[key] === v ? ' sel' : ''}" onclick="setFillView('${key}', '${v}')"
       ${counts && !counts[v] && v !== FILL_VIEW[key] ? 'disabled' : ''}>${t}${counts ? `<span class="n">${counts[v] || 0}</span>` : ''}</button>`).join('')}</div>`;
}

function fillToolsEl(){
  let el = $('#aucFillTools');
  if (!el){
    el = document.createElement('div');
    el.id = 'aucFillTools';
    el.className = 'auc-fill-tools';
    $('#aucFillList').before(el);
    const head = document.createElement('div');
    head.id = 'aucFillHead';
    head.className = 'auc-fill-head';
    el.before(head);
  }
  return el;
}

function renderFill(){
  const d = A;
  const you = yourTeam(d);
  // [A301] A mini auction's fill round only takes a squad to 18 (`squad_min`); the places
  // above that may stay open. Everywhere else every place must be filled.
  const need = (d.squad_min || d.squad_size) - you.players;
  const gaps = squadGaps(d);
  $('#aucFillLede').textContent = d.squad_min
    ? `The hammer has fallen and your squad needs ${need} more player${need === 1 ? '' : 's'} `
      + `to reach ${d.squad_min}. Every player here costs ₹30L, and every one keeps a legal `
      + `twelve within reach.`
    : `The hammer has fallen with ${need} place${need === 1 ? '' : 's'} `
      + `still open in your squad. Every player here costs ₹30L, and every one keeps a legal `
      + `twelve within reach.`;
  const tools = fillToolsEl();

  // The squad's gaps and its batting spread, as the floor's squad panel shows them.
  const cards = d.squad.map(s => s.card);
  const overseas = cards.filter(c => c.overseas === true).length;
  const pill = (txt, cls) => `<span class="auc-need ${cls}">${txt}</span>`;
  $('#aucFillHead').innerHTML = `
    <div class="auc-needs">
      ${pill(gaps.keeper ? '<b>0/1</b>keeper' : '<b>1/1</b>keeper', gaps.keeper ? 'want' : 'ok')}
      ${pill(`<b>${gaps.bowlNeed - gaps.bowlers}/${gaps.bowlNeed}</b>bowling options`, gaps.bowlers ? 'want' : 'ok')}
      ${pill(`<b>${overseas}/${d.squad_overseas_cap || 6}</b>overseas`, '')}
      ${pill(`<b>${need}</b>place${need === 1 ? '' : 's'} to fill`, 'plain')}
    </div>
    <div class="auc-bands">${Object.keys(BAND_ORDER).map(b => {
      const n = cards.filter(c => bandOf(c) === b).length;
      return `<span class="auc-band band-${b}${n ? '' : ' none'}"><b>${n}</b> ${BAND_SHORT[b]}</span>`;
    }).join('')}</div>
    ${AUCTION_ROOM ? '<span class="auc-fill-clock" id="aucFillClock"></span>' : ''}`;

  const opts = d.fill_options.map((c, i) => ({c, i}));
  const by = (key, pick) => {
    const counts = {};
    opts.forEach(o => { const k = pick(o.c); counts[k] = (counts[k] || 0) + 1; });
    return counts;
  };
  const roleCounts = {all: opts.length};
  ROLE_CHIPS.slice(1).forEach(([v]) => { roleCounts[v] = opts.filter(o => roleMatch(o.c, v)).length; });
  const bandCounts = {any: opts.length, ...by('band', bandOf)};
  const originCounts = {any: opts.length, overseas: opts.filter(o => o.c.overseas === true).length,
                        domestic: opts.filter(o => o.c.overseas !== true).length};
  const hasGap = gaps.keeper || gaps.bowlers;
  // [A298] a saved sort the mini auction cannot offer falls back to batting position
  const sortBy = fillSorts().some(([k]) => k === FILL_VIEW.sort) ? FILL_VIEW.sort : 'position';
  tools.innerHTML = `
    ${chipRow('Role', 'role', ROLE_CHIPS, roleCounts)}
    ${chipRow('Bats at', 'band', BAND_CHIPS, bandCounts)}
    <div class="row"><span class="lbl">Origin</span>${ORIGIN_CHIPS.map(([v, t]) =>
      `<button class="fchip${FILL_VIEW.origin === v ? ' sel' : ''}" onclick="setFillView('origin', '${v}')">${t}<span class="n">${originCounts[v]}</span></button>`).join('')}
      ${hasGap ? `<button class="fchip need${FILL_VIEW.need ? ' sel' : ''}" onclick="setFillView('need', true)"
          title="Only players who fill a gap a legal twelve needs">Fills a gap</button>` : ''}</div>
    <div class="row"><span class="lbl">Sort</span>
      <select class="fsort" onchange="setFillView('sort', this.value)" aria-label="Sort">
        ${fillSorts().map(([v, t]) => `<option value="${v}"${sortBy === v ? ' selected' : ''}>${t}</option>`).join('')}
      </select></div>`;

  let shown = opts.filter(o => roleMatch(o.c, FILL_VIEW.role)
    && (FILL_VIEW.band === 'any' || bandOf(o.c) === FILL_VIEW.band)
    && originMatch(o.c, FILL_VIEW.origin)
    && (!FILL_VIEW.need || !hasGap || fillsGap(o.c, gaps).length));
  const rating = c => (c.rating == null ? -1 : c.rating);
  // [A298] the server sends the options strongest first, so with ratings hidden a tie
  // must not fall back on that order: it would rank the list by the hidden rating
  const tie = d.ratings_hidden ? (a, b) => a.c.name.localeCompare(b.c.name)
                               : (a, b) => rating(b.c) - rating(a.c) || a.i - b.i;
  const sorts = {
    rating: (a, b) => rating(b.c) - rating(a.c) || a.i - b.i,
    position: (a, b) => (Math.min(...(a.c.positions || [12])) - Math.min(...(b.c.positions || [12])))
                        || tie(a, b),
    role: (a, b) => (KIND_ORDER[a.c.kind] ?? 9) - (KIND_ORDER[b.c.kind] ?? 9) || tie(a, b),
    name: (a, b) => a.c.name.localeCompare(b.c.name),
    season: (a, b) => (b.c.season_year || 0) - (a.c.season_year || 0) || tie(a, b),
  };
  shown.sort(sorts[sortBy] || sorts.position);

  // Grouped under headings when the sort is a grouping one; one block otherwise.
  const groups = [];
  const groupKey = sortBy === 'position' ? o => bandOf(o.c) || 'none'
                 : sortBy === 'role' ? o => o.c.kind : () => 'all';
  shown.forEach(o => {
    const k = groupKey(o);
    let g = groups.find(x => x.k === k);
    if (!g) groups.push(g = {k, items: []});
    g.items.push(o);
  });
  const title = k => k === 'all' ? `${shown.length} player${shown.length === 1 ? '' : 's'}`
    : sortBy === 'position' ? (BAND_NAME[k] || 'Anywhere') : (ROLE_NAME[k] || k);

  const list = $('#aucFillList');
  list.className = 'auc-fill-groups';
  list.innerHTML = shown.length ? groups.map(g => `
    <div class="auc-fill-group">
      <h4>${title(g.k)}${g.k !== 'all' ? `<em>${g.items.length}</em>` : ''}</h4>
      <div class="auc-fill-grid">${g.items.map(({c, i}) => {
        const fills = fillsGap(c, gaps);
        return `
        <div class="fcard ${crestClass(c.crest)}${fills.length ? ' wanted' : ''}">
          <div class="top">${ICON[c.kind] || ''}${keeperBadge(c)}${bandTag(c)}
            ${c.overseas ? '<span class="auc-tag os">OS</span>' : ''}
            <span class="rt">${ratingBadge(c, true) || statusTag(c, true)}</span></div>
          <div class="nm" onclick='showStat(${JSON.stringify(c).replace(/'/g, "&#39;")})'>${c.name}
            <em>${[roleLabel(c), c.status ? '' : [c.franchise, c.season_year].filter(Boolean).join(' ')].filter(Boolean).join(' · ')}</em></div>
          ${skillChips(c, true)}
          ${fills.length ? `<div class="fills">Fills: ${fills.join(' + ')}</div>` : ''}
          <button class="act minor" onclick="takeFill(${i}, this)">Take · ₹30L</button>
        </div>`; }).join('')}</div>
    </div>`).join('')
    : `<div class="auc-fill-empty">Nobody matches those filters.
         <button class="act minor" onclick="FILL_VIEW = {role:'all', band:'any', origin:'any', sort:FILL_VIEW.sort, need:false}; renderFill()">Show everyone</button></div>`;
  if (AUCTION_ROOM) startPhaseClock('#aucFillClock', 8, s => `${s}s to choose`);
}

// A room's fill choice and trade window run on the stage clock; this shows it ticking.
let PHASE_TICK = null;
function stopPhaseClock(){ if (PHASE_TICK){ clearInterval(PHASE_TICK); PHASE_TICK = null; } }
function startPhaseClock(sel, urgentAt, fmt){
  stopPhaseClock();
  if (A && A.pre_auction){                // [A363] no clock before the bidding
    const el = $(sel);
    if (el){ el.textContent = 'No clock.'; el.classList.remove('urgent'); }
    return;
  }
  const draw = () => {
    const el = $(sel);
    if (!el || !window.roomAuctionDeadline) return;
    const left = Math.max(0, Math.ceil(stageLeft()));
    el.textContent = fmt(left);
    el.classList.toggle('urgent', left <= urgentAt);
  };
  draw();
  PHASE_TICK = setInterval(draw, 500);
}

function takeFill(i, ctrl){
  busyClick(ctrl, null, async () => {
    try {
      const d = AUCTION_ROOM ? await window.roomAuctionPost('fill', {index: i})
        : await api(`/api/auction/${A.state}/fill`, {method: 'POST', retry: true,
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify({index: i})});
      if (d) await apply(d, false);
    } catch(e){ slip(e.message); }
  });
}

// --- the trade window [A174] -------------------------------------------------------------------
//
// Rooms only, between the people (never the computer franchises). Pick one of yours on the
// left and one of a partner's on the right; the table in the middle shows the swap, what it
// does to both best twelves (asked of the server, which owns the legality rules), and sends
// it. Offers made to you glow until answered. Completed trades are announced to everyone.

// [A350] `cash`: before a mini auction, ask the partner to pay your player's salary instead
let TRD = {give: null, get: null, cash: false, partner: null, fYou: 'all', fThem: 'all', check: null, checkKey: null};
const TRD_FILTERS = [['all', 'All'], ['batter', 'Bat'], ['keeper', 'WK'], ['allrounder', 'AR'], ['bowler', 'Bowl']];

function trdFilter(side, v){ TRD[side] = v; renderTrade(); }
function trdPick(side, pid){
  TRD[side] = TRD[side] === pid ? null : pid;
  TRD.check = null; TRD.checkKey = null;
  renderTrade();
  // On a phone the deal table sits above both squads: bring it back once the pair is set.
  if (TRD.give && TRD.get && STACKED_DRAFT.matches)
    $('.trd-table').scrollIntoView({block: 'start'});   // not smooth: the preview's redraw cuts it off
}
function trdPartner(pid){ if (TRD.partner !== pid){ TRD.partner = pid; TRD.get = null; TRD.check = null; renderTrade(); } }
function trdCash(on){ TRD.cash = on; TRD.get = null; TRD.check = null; TRD.checkKey = null; renderTrade(); }

function trdRows(side, team, filter, selected, sideKey){
  const sorted = team.squad.slice().sort((a, b) =>
    (BAND_ORDER[bandOf(a.card)] ?? 9) - (BAND_ORDER[bandOf(b.card)] ?? 9)
    || (b.card.rating || 0) - (a.card.rating || 0));
  return sorted.filter(s => roleMatch(s.card, filter)).map(s => {
    const c = s.card;
    const cls = (selected === s.person_id ? ' sel' : '') + (s.tradeable ? '' : ' locked');
    const click = s.tradeable ? `onclick="trdPick('${sideKey}', '${s.person_id}')"` : '';
    return `<div class="trd-row${cls}" ${click}>
      ${ICON[c.kind] || ''}${keeperBadge(c)}
      <span class="nm">${c.name}<em>${[c.franchise, c.season_year].filter(Boolean).join(' ')}${c.overseas ? ' · overseas' : ''}</em></span>
      ${bandTag(c)}${ratingBadge(c, true)}<span class="pr">${cr(s.price)}</span>
    </div>`;
  }).join('') || '<div class="trd-hint" style="padding:14px">Nobody here.</div>';
}

function trdFilterRow(key){
  return `<div class="trd-filter">${TRD_FILTERS.map(([v, t]) =>
    `<button class="fchip${TRD[key] === v ? ' sel' : ''}" onclick="trdFilter('${key}', '${v}')">${t}</button>`).join('')}</div>`;
}

function trdSlot(cap, s){
  if (!s) return `<div class="trd-slot"><span class="cap">${cap}</span><span class="trd-hint" style="margin:0">Tap a player</span></div>`;
  const c = s.card;
  return `<div class="trd-slot filled ${crestClass(c.crest)}"><span class="cap">${cap}</span>
    ${ICON[c.kind] || ''}<span class="who">${c.name}<em>${roleLabel(c)}</em></span>
    <span style="display:flex;gap:5px;align-items:center">${bandTag(c)}${ratingBadge(c, true)}</span></div>`;
}

function deltaHtml(label, v){
  if (v == null) return `<div class="trd-delta"><span>${label}</span><b class="flat">…</b></div>`;
  const cls = v > 0.004 ? 'up' : v < -0.004 ? 'down' : 'flat';
  return `<div class="trd-delta"><span>${label}</span><b class="${cls}">${v > 0 ? '+' : ''}${v.toFixed(2)}</b></div>`;
}

function offerHtml(o, t){
  const incoming = !o.yours, open = o.status === 'open';
  const giveLine = !o.get    // [A350] a cash offer: the other side pays his salary
    ? (incoming
      ? `<b>${o.from_short}</b> offers <b>${o.give.name}</b> <span class="arrow">⇄</span> for <b>${cr(o.cash)}</b> from your purse`
      : `You offer <b>${o.give.name}</b> <span class="arrow">⇄</span> <b>${o.to_short}</b> for <b>${cr(o.cash)}</b>`)
    : incoming
    ? `<b>${o.from_short}</b> offers <b>${o.give.name}</b> <span class="arrow">⇄</span> for your <b>${o.get.name}</b>`
    : `You offer <b>${o.give.name}</b> <span class="arrow">⇄</span> <b>${o.to_short}'s ${o.get.name}</b>`;
  const statusWord = {open: incoming ? 'for you' : 'waiting', accepted: 'done', declined: 'declined',
                      withdrawn: 'withdrawn', void: 'off the table'}[o.status];
  const deltas = open && o.delta_you != null ? `<div class="trd-verdict" style="margin:0">
      ${deltaHtml('Your twelve', o.delta_you)}${deltaHtml('Theirs', o.delta_them)}</div>` : '';
  const acts = !open ? '' : incoming
    ? `<div class="acts"><button class="act lead" onclick="trdAnswer(${o.n}, true, this)">Accept</button>
         <button class="act minor" onclick="trdAnswer(${o.n}, false, this)">Decline</button></div>`
    : `<div class="acts"><button class="act minor" onclick="trdWithdraw(${o.n}, this)">Withdraw</button>${
        window.chatPostOffer ? `<button class="act minor" onclick="window.chatPostOffer(${o.n})"
          title="Show this offer to everyone in the room chat">Post to chat</button>` : ''}</div>`;
  return `<div class="trd-offer${incoming ? ' incoming' : ''}${open ? ' open' : ' closed'}">
    <div class="line">${giveLine}<span class="st ${o.status}">${statusWord}</span></div>${deltas}${acts}</div>`;
}

function renderTrade(){
  const d = A, t = d.trade;
  if (!t) return;
  if (!TRD.partner || !t.partners.some(p => p.player_id === TRD.partner))
    TRD.partner = (t.partners[0] || {}).player_id || null;
  const partner = t.partners.find(p => p.player_id === TRD.partner);
  const mine = t.you.squad.find(s => s.person_id === TRD.give && s.tradeable);
  const theirs = partner && partner.squad.find(s => s.person_id === TRD.get && s.tradeable);
  if (!mine) TRD.give = null;
  if (!theirs) TRD.get = null;
  const before = !!t.before;              // [A350] the window before a mini auction
  if (!before) TRD.cash = false;
  const cash = before && TRD.cash;        // the partner pays his salary, nobody in return
  const other = cash ? (mine ? {cash: mine.price} : null) : theirs;

  const left = t.you.trades_left;
  const pips = Array.from({length: t.per_team}, (_, i) => `<i class="${i < t.per_team - left ? 'used' : ''}"></i>`).join('');
  const host = window.roomIsHost && window.roomIsHost();
  const openMine = t.offers.filter(o => o.yours && o.status === 'open').length;
  const incoming = t.offers.filter(o => !o.yours);
  const outgoing = t.offers.filter(o => o.yours);
  const ready = t.you.ready;

  let table;
  if (!left) {
    table = `<div class="trd-hint">You have used your ${t.per_team === 1 ? 'trade' : t.per_team + ' trades'}. Your squad is set.</div>`;
  } else if (!partner) {
    table = `<div class="trd-hint">Nobody left to trade with.</div>`;
  } else {
    const check = TRD.check;
    const errors = check && check.errors && check.errors.length ? check.errors : [];
    const canSend = !!(mine && other && check && !errors.length && openMine < t.max_open
                        && partner.trades_left > 0);
    const ready2 = !!(mine && other);
    const money = (label, before0, after) => `<div class="trd-delta"><span>${label}</span><b class="${
      after > before0 ? 'up' : after < before0 ? 'down' : 'flat'}">${cr(before0)} → ${cr(after)}</b></div>`;
    const verdict = !ready2 ? '' : before
      ? (check && !errors.length ? `<div class="trd-verdict">${money('Your purse', t.you.purse, check.purse_you)}
          ${money(`${partner.short}'s purse`, partner.purse, check.purse_them)}</div>` : '')
      : `<div class="trd-verdict">
          ${deltaHtml('Your twelve', check && !errors.length ? check.you : null)}
          ${deltaHtml(`${partner.short}'s twelve`, check && !errors.length ? check.them : null)}</div>`;
    const theirSlot = cash
      ? `<div class="trd-slot filled"><span class="cap">${partner.short} pay</span>
          <span class="who">${mine ? cr(mine.price) : '—'}<em>his salary, from their purse</em></span></div>`
      : trdSlot(`${partner.short} give`, theirs || null);
    table = `
      ${before ? `<div class="trd-filter" style="margin-bottom:10px">
          <button class="fchip${cash ? '' : ' sel'}" onclick="trdCash(false)">Swap players</button>
          <button class="fchip${cash ? ' sel' : ''}" onclick="trdCash(true)">Sell for his salary</button></div>` : ''}
      <div class="trd-faceoff">
        ${trdSlot('You give', mine || null)}
        <div class="trd-swap${ready2 ? ' live' : ''}">⇄</div>
        ${theirSlot}
      </div>
      ${verdict}
      ${errors.length ? `<div class="trd-errors">${errors.map(e => `<div>✕ ${esc(e)}</div>`).join('')}</div>` : ''}
      ${ready2 ? '' : `<div class="trd-hint">${cash
        ? `Pick one of yours. ${esc(partner.owner || partner.short)} pay his salary, and he keeps it.`
        : before
        ? `Pick one of yours and one of ${esc(partner.owner || partner.short)}'s. Each keeps his salary; the purses move by the difference.`
        : `Pick one of yours and one of ${esc(partner.owner || partner.short)}'s. Change in best twelve is shown per player.`}</div>`}
      ${partner.trades_left ? '' : `<div class="trd-errors"><div>✕ ${partner.short} has used its trades</div></div>`}
      ${openMine >= t.max_open ? `<div class="trd-errors"><div>✕ ${t.max_open} offers open already — withdraw one first</div></div>` : ''}
      <button class="act lead trd-send" ${canSend ? '' : 'disabled'} onclick="trdOffer(this)">Send offer to ${esc(partner.owner || partner.short)}</button>`;
  }

  $('#aucTrade').innerHTML = `
    <div class="trd-hero">
      <div>
        ${before ? `<div class="auc-kicker">Before the auction · swap or sell</div>
        <h2 class="auc-title">The trade <span>window</span></h2>
        <p class="auc-lede">Trade with the other people in the room — up to ${t.per_team} trade${t.per_team === 1 ? '' : 's'} each:
          a player for a player, or a player for his salary. A player who arrives in a trade stays.
          Every squad must keep enough to reach ${A.squad_min || 18} players. Your purse: <b>${cr(t.you.purse)}</b>.</p>`
        : `<div class="auc-kicker">Trade window · one for one · no money</div>
        <h2 class="auc-title">Make a <span>deal</span></h2>
        <p class="auc-lede">Swap players with the other people in the room — up to ${t.per_team} trades each.
          A player who arrives in a trade stays. Both squads must still be able to field a legal twelve.</p>`}
      </div>
      <div class="trd-status">
        <div class="trd-pips">${pips}<span>${left} trade${left === 1 ? '' : 's'} left</span></div>
        <div class="trd-clock" id="trdClock">—</div>
        <button class="act ${ready ? 'lead' : 'minor'}" onclick="trdReady(${!ready}, this)">${ready ? '✓ Done trading' : "I'm done trading"}</button>
        ${host ? '<button class="act minor" onclick="trdEnd(this)">Close the window</button>' : ''}
      </div>
    </div>
    <div class="trd-desk">
      <div class="trd-col ${crestClass(t.you.crest) || 'crest-' + t.you.short}">
        <div class="trd-col-head">${chip(t.you.short)}<b>Your squad</b><em>${t.you.overseas} OS</em></div>
        ${trdFilterRow('fYou')}
        <div class="trd-list">${trdRows('you', t.you, TRD.fYou, TRD.give, 'give')}</div>
      </div>
      <div class="trd-table">
        <h3>The deal</h3>
        ${table}
        <div class="trd-offers">
          ${incoming.length ? `<h4>Offers to you</h4>${incoming.slice().reverse().map(o => offerHtml(o, t)).join('')}` : ''}
          ${outgoing.length ? `<h4>Your offers</h4>${outgoing.slice().reverse().map(o => offerHtml(o, t)).join('')}` : ''}
        </div>
      </div>
      <div class="trd-col ${partner ? 'crest-' + partner.short : ''}">
        <div class="trd-partners">${t.partners.map(p => `
          <button class="trd-partner crest-${p.short}${p.player_id === TRD.partner ? ' sel' : ''}" onclick="trdPartner('${p.player_id}')">
            ${chip(p.short)}${esc(p.owner || p.short)}
            ${p.ready ? '<span class="rdy">DONE</span>' : ''}${p.trades_left ? '' : '<span class="out">NO TRADES</span>'}
          </button>`).join('')}</div>
        ${partner ? `${trdFilterRow('fThem')}
          <div class="trd-list">${trdRows('them', partner, TRD.fThem, TRD.get, 'get')}</div>` : ''}
      </div>
    </div>
    ${d.trades.length ? `<div class="trd-wire"><h4>Trade wire</h4>${d.trades.slice().reverse().map(x => `
      <div class="trd-wire-row">${chip(x.a_short)}<b>${x.a_gave.name}</b><span class="arrow">⇄</span>
        <b>${x.b_gave ? x.b_gave.name : cr(x.cash)}</b>${chip(x.b_short)}</div>`).join('')}</div>` : ''}`;

  startPhaseClock('#trdClock', 15, s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`);
  if (mine && partner && (theirs || cash)) trdCheck(partner, mine, cash ? null : theirs);
}

async function trdCheck(partner, mine, theirs){
  // [A350] `theirs` null: a cash offer, sent as an empty `get` (never the string "null")
  const key = [partner.player_id, mine.person_id, theirs ? theirs.person_id : 'cash'].join('|');
  if (TRD.checkKey === key) return;
  TRD.checkKey = key;
  try {
    const res = await api(window.roomTradeCheckUrl(partner.player_id, mine.person_id, theirs ? theirs.person_id : ''));
    if (TRD.checkKey !== key) return;
    TRD.check = res;
  } catch(e){
    if (TRD.checkKey !== key) return;
    TRD.check = {errors: [e.message]};
  }
  if (A && (A.phase === 'trade' || A.phase === 'pretrade')) renderTrade();
}

async function trdMove(path, body, ctrl){
  return busyClick(ctrl, null, async () => {
    try {
      const d = await window.roomAuctionPost(path, body);
      if (d) await apply(d, false);
    } catch(e){ slip(e.message); }
  });
}
function trdOffer(ctrl){
  const cash = TRD.cash && A.trade && A.trade.before;
  if (!TRD.give || (!TRD.get && !cash) || !TRD.partner) return;
  const body = {to: TRD.partner, give: TRD.give, get: cash ? null : TRD.get};
  TRD.give = TRD.get = null; TRD.check = null; TRD.checkKey = null;
  trdMove('offer', body, ctrl);
}
function trdAnswer(n, yes, ctrl){ trdMove('answer', {offer: n, yes}, ctrl); }
function trdWithdraw(n, ctrl){ trdMove('withdraw', {offer: n}, ctrl); }
function trdReady(on, ctrl){ trdMove('ready', {on}, ctrl); }
function trdEnd(ctrl){
  if (!confirm('Close the trade window for everyone? Nobody can trade after this.')) return;
  trdMove('trade-end', {}, ctrl);
}

// --- a completed trade, announced to the whole room ----------------------------------------
//
// Everyone sees every trade the moment it completes, wherever they are in the room: the
// two crests slide in, the players change hands, and the auctioneer says so. Trades already
// done when the page loads are not replayed (a reload is not news).

let TRADES_SEEN = null;
const TRADE_FLASHES = [];
let TRADE_FLASHING = false;

function announceTrades(d){
  const list = d.trades || [];
  if (TRADES_SEEN === null){ TRADES_SEEN = list.length; return; }
  for (const t of list.slice(TRADES_SEEN)) TRADE_FLASHES.push(t);
  TRADES_SEEN = Math.max(TRADES_SEEN, list.length);
  if (!TRADE_FLASHING) nextTradeFlash();
}

SOUNDS.trade = () => {
  // A rising sweep, then two bright notes: a deal struck.
  tone(240, 0.45, {type: 'sawtooth', gain: 0.05, slide: 960});
  tone(784, 0.25, {gain: 0.14, at: 0.42});
  tone(1175, 0.5, {gain: 0.12, at: 0.56});
};

function nextTradeFlash(){
  const t = TRADE_FLASHES.shift();
  if (!t){ TRADE_FLASHING = false; return; }
  TRADE_FLASHING = true;
  const side = (cls, short, fr, crest, owner, gets) => `
    <div class="trd-flash-side ${cls} crest-${short}">
      ${crestImg(crest, 'crest-img')}
      <div class="fr">${fr}</div>${owner ? `<div class="ow">${esc(owner)}</div>` : ''}
      <div class="gets">gets</div>
      <div class="pl">${gets.cash != null ? cr(gets.cash) + '<em>in cash, his salary</em>'
        : `${gets.name}<em>${roleLabel(gets)}${gets.rating != null ? ' · ' + gets.rating : ''}</em>`}</div>
    </div>`;
  const el = document.createElement('div');
  el.className = 'trd-flash';
  el.setAttribute('role', 'status');
  el.innerHTML = `<div class="trd-flash-inner">
      <div class="trd-flash-kicker">Breaking · trade completed</div>
      <div class="trd-flash-title">TRADE!</div>
      <div class="trd-flash-deal">
        ${side('left', t.a_short, t.a_franchise, t.a_crest, t.a_owner, t.b_gave || {cash: t.cash})}
        <div class="trd-flash-swap">⇄</div>
        ${side('right', t.b_short, t.b_franchise, t.b_crest, t.b_owner, t.a_gave)}
      </div>
      <div class="trd-flash-tap">Tap to continue</div>
    </div>`;
  let done = false;
  const close = () => {
    if (done) return;
    done = true;
    el.classList.add('out');
    setTimeout(() => { el.remove(); nextTradeFlash(); }, 350);
  };
  el.addEventListener('click', close);
  document.body.appendChild(el);
  play('trade');
  speak(t.b_gave
    ? `Trade! ${franchiseName(t.a_short)} send ${t.a_gave.name} to ${franchiseName(t.b_short)}, for ${t.b_gave.name}.`
    : `Trade! ${franchiseName(t.a_short)} sell ${t.a_gave.name} to ${franchiseName(t.b_short)}, for ${priceSpoken(t.cash)}.`);
  setTimeout(close, 5200);
}

// --- a room waiting on other people [A139] ---------------------------------------------------

function renderWait(){
  const d = A, el = $('#aucWaitText');
  if (!el) return;
  const who = d.waiting_on && d.waiting_on.length ? d.waiting_on.join(', ') : 'the room';
  el.textContent = d.phase === 'complete'
    ? 'The auction is over. The season is about to start.'
    : d.pre_auction && d.phase === 'gate'
    ? 'Everyone is in. The bidding starts when the host presses Start bidding.'
    : d.pre_auction ? `Your choices are in. Waiting on ${who}. Nothing is timed until the bidding starts.`
    : `Waiting on ${who}…`;
  // [A363] A retention already made can be reopened until the bidding starts.
  let change = document.getElementById('aucChangeRetain');
  const canChange = d.pre_auction && (d.your_retention != null || (d.pre_retain && d.pre_retain.submitted));
  if (!canChange && change) change.remove();
  if (canChange && !change){
    change = document.createElement('button');
    change.id = 'aucChangeRetain';
    change.className = 'act';
    change.textContent = 'Change my retentions';
    change.onclick = () => {
      EDITING_RETAIN = true;
      if (A.your_retention) RETAIN = [...A.your_retention];
      if (A.pre_retain){
        PRE.release = new Set(A.pre_retain.release || []);
        PRE.resign = new Set(A.pre_retain.resign || []);
      }
      apply(A, false);
    };
    el.after(change);
  }
  reportButton(el);
  ssRender('aucWait', d.squad_final);   // [A353] only once the squad is final
}

// --- the morning after [A232] ------------------------------------------------------------------

function squadsFull(d){
  return !!(d && d.teams && d.teams.length && d.teams.every(t => t.players >= d.squad_size));
}

function reportUrl(){
  return AUCTION_ROOM ? window.roomAuctionReportUrl() : `/api/auction/${A.state}/report`;
}

// The paper's button, beside whatever the screen's own actions are.
function reportButton(after){
  if (!after || document.getElementById('aucReportBtn') || !squadsFull(A)) return;
  const b = document.createElement('button');
  b.id = 'aucReportBtn';
  b.className = 'act';
  b.textContent = 'The morning after';
  b.onclick = () => openAuctionReport(reportUrl());
  after.after(b);
}

// --- pick your twelve ----------------------------------------------------------------------

function renderTwelve(){
  const d = A;
  reportButton($('#aucSeasonBtn'));
  // In a room the season waits for everybody's twelve, so the button only locks yours in.
  if (AUCTION_ROOM) $('#aucSeasonBtn').textContent = 'Lock in my twelve';
  const sim = $('#aucSimMode');
  if (sim) sim.classList.toggle('hide', AUCTION_ROOM);
  if (!TWELVE) TWELVE = (d.twelve || d.suggestion || []).slice();
  ssRender('aucTwelve');          // [A353] the squad sheet, above the batting order
  drawTwelve();
}

function slotName(i){ return i === 11 ? 'Impact' : `No. ${i + 1}`; }

function drawTwelve(){
  const d = A, squad = d.squad;
  const inTwelve = new Set(TWELVE);
  // [A158] With a place selected, everyone who could fill it is marked and everyone who
  // could not is dimmed -- in the twelve (a swap) and on the bench alike.
  const fits = (c, i) => i === 11 || c.positions.includes(i + 1);
  const hint = c => TWELVE_SEL == null ? '' : fits(c, TWELVE_SEL) ? ' fits' : ' nofit';
  $('#aucOrder').innerHTML = TWELVE.map((si, i) => {
    const s = squad[si], c = s.card;
    const ok = fits(c, i);
    const swap = TWELVE_SEL != null && TWELVE_SEL !== i
      ? (fits(c, TWELVE_SEL) && fits(squad[TWELVE[TWELVE_SEL]].card, i) ? ' fits' : ' nofit') : '';
    return `<div class="order-row auc-order-row${TWELVE_SEL === i ? ' sel' : ''}${ok ? '' : ' bad'}${swap}"
        onclick="twelveTap(${i})">
      <span class="auc-pos">${slotName(i)}</span>${ICON[c.kind] || ''}${keeperBadge(c)}
      <span class="auc-o-name">${c.name}${c.status ? miniLine(c) : ''}</span>${bandTag(c)}${ratingBadge(c, true)}<b>${cr(s.price)}</b>
    </div>`;
  }).join('');
  $('#aucBench').innerHTML = squad.map((s, si) => inTwelve.has(si) ? '' : `
    <div class="order-row auc-order-row bench${TWELVE_SEL != null ? ' target' : ''}${hint(s.card)}" onclick="benchTap(${si})">
      ${ICON[s.card.kind] || ''}${keeperBadge(s.card)}
      <span class="auc-o-name">${s.card.name}${s.card.status ? miniLine(s.card) : ''}</span>${bandTag(s.card)}${ratingBadge(s.card, true)}<b>${cr(s.price)}</b>
    </div>`).join('');

  const cards = TWELVE.map(i => squad[i].card);
  const problems = [];
  cards.forEach((c, i) => { if (i < 11 && !c.positions.includes(i + 1)) problems.push(`${c.name} cannot bat at ${i + 1}`); });
  if (!cards.some(c => c.keeper_eligible)) problems.push('no wicketkeeper');
  // The predicate order_errors itself uses (A155), so this cannot pass what the server refuses.
  const bowlers = cards.filter(c => c.has_bowl).length;
  if (bowlers < 5) problems.push(`only ${bowlers} of 5 bowling options`);
  const overseas = cards.filter(c => c.overseas === true).length;
  if (overseas > 4) problems.push(`${overseas} overseas players, more than four`);
  const ratings = cards.map(c => c.rating).filter(v => v != null);
  $('#aucTwelveRating').textContent = ratings.length
    ? 'avg ' + Math.round(ratings.reduce((a, b) => a + b, 0) / ratings.length) : '';
  $('#aucTwelveCheck').innerHTML = problems.length
    ? problems.map(p => `<div class="bad">${p}</div>`).join('')
    : `<div class="ok">✓ A legal twelve · ${overseas} overseas · ${bowlers} bowling options</div>`;
  $('#aucSeasonBtn').disabled = problems.length > 0;
}

function twelveTap(i){
  if (TWELVE_SEL === null){ TWELVE_SEL = i; drawTwelve(); return; }
  if (TWELVE_SEL !== i){ [TWELVE[TWELVE_SEL], TWELVE[i]] = [TWELVE[i], TWELVE[TWELVE_SEL]]; }
  TWELVE_SEL = null;
  drawTwelve();
}

function benchTap(si){
  if (TWELVE_SEL === null){ slip('Tap a place in the twelve first, then the player to bring in.'); return; }
  TWELVE[TWELVE_SEL] = si;
  TWELVE_SEL = null;
  drawTwelve();
}

// [A148] How the season plays once the twelve is in -- the draft's own three choices. This
// was hard-coded to 'whole' when the auction was built, so an auction season went straight
// to the final table and nobody ever saw a toss or a ball of it. A room plays its own match
// phase instead, so the choice is single-player only (renderTwelve hides it in a room).
let AUC_SIM_MODE = 'whole';

function setAucSimMode(mode){
  AUC_SIM_MODE = mode;
  document.querySelectorAll('#aucSimModeChoices .room-choice').forEach(b =>
    b.classList.toggle('sel', b.dataset.simmode === mode));
}

function playSeason(ctrl){
  if (AUCTION_ROOM){
    busyClick(ctrl, 'Sending your twelve…', async () => {
      try {
        const d = await window.roomAuctionPost('twelve',
          {order: TWELVE.slice(0, 11), impact: TWELVE[11]});
        if (d) await apply(d, false);
      } catch(e){ slip(e.message); }
    });
    return;
  }
  busyClick(ctrl, 'Playing the season…', async () => {
    try {
      const d = await api(`/api/auction/${A.state}/twelve`, {method: 'POST', retry: true,
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({order: TWELVE.slice(0, 11), impact: TWELVE[11]})});
      location.href = `/season?enter=${seasonEnterFor(AUC_SIM_MODE)}#${d.state}`;
    } catch(e){ slip(e.message); }
  });
}

// --- boot ----------------------------------------------------------------------------------

async function auctionBoot(){
  loadMe();
  // Awaited: the franchise buttons and every team chip draw their crest from META.
  try { renderDeckStats(await loadMeta()); } catch(e) { /* chips fall back to the code alone */ }
  const h = location.hash.slice(1);
  if (!h){ renderSetup(); return; }
  try { await apply(await api('/api/auction/' + h), false); }
  catch(e){ slip(e.message); history.replaceState(null, '', location.pathname); renderSetup(); }
}
if (!AUCTION_ROOM) auctionBoot();
