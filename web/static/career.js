// Build a Career [A199]: one player through real IPL seasons, debut to retirement.
//
// The server holds no state. Every response carries a signed token -- the career as it
// stands after its last completed season -- and the page sends it back with the next move,
// so a request plays at most one season (a season costs up to ~2 s on a cold server; a
// replay of nineteen would not be playable). The token is kept in this browser so a reload
// picks the career up where it was.

const CR_KEY = 'iplegends_career_v1';
const CR_JSON = {'Content-Type': 'application/json'};
let CR = {options: null, data: null, busy: false, seen: 0};

const crStore = () => { try { return JSON.parse(localStorage.getItem(CR_KEY)) || {}; } catch(e){ return {}; } };
const crSave = patch => { try { localStorage.setItem(CR_KEY, JSON.stringify(Object.assign(crStore(), patch))); } catch(e){} };
// [A243] A career exists only as its token, so the page never stores anything that is not
// one. A response that arrived cut off once replaced a live career with `{}`: the token was
// saved as nothing, every retry went out without one (refused, 422) and a reload found no
// career to load. Every response is checked before it is kept, and the token it replaces
// is kept beside it (`prev`), so a reload that cannot read one can still pick up the other.
const crTokenOk = t => typeof t === 'string' && t.indexOf('.') > 0;
function crKeepToken(t){
  if (!crTokenOk(t)) throw new Error('That did not come through whole. Try again.');
  const s = crStore();
  crSave({token: t, prev: crTokenOk(s.token) && s.token !== t ? s.token : (s.prev || null)});
}
// Every career request is a pure function of the token it sends (A199: nothing is stored),
// so sending one twice cannot play anything twice, and every one may be retried.
async function crPost(path, body){
  const d = await api(path, {method: 'POST', headers: CR_JSON, retry: true, body: JSON.stringify(body)});
  crKeepToken(d && d.token);
  return d;
}
const crNum = n => Number(n).toLocaleString('en-IN');
const crOrd = n => { const t = n % 100, u = n % 10;
  return n + (t >= 11 && t <= 13 ? 'th' : u === 1 ? 'st' : u === 2 ? 'nd' : u === 3 ? 'rd' : 'th'); };

// A bowler's wickets come before his runs, a batter's runs before his wickets [A217]. The
// role is the career's own (`d.role`): what the player was built as, not one season's form.
// [A238] ...or the role the coach has moved you into, and in a trial season the trial's.
const crBowls = d => d && ['pace', 'spin'].includes(d.season_role || d.role_now || d.role);

// "10 wkts · 89 runs" for a bowler, "156 runs" for a batter who took none. The role's own
// figure is always shown, even at nought; the other only when there is something in it.
function crFigs(d, runs, wkts){
  const r = `<b>${crNum(runs)}</b> run${runs === 1 ? '' : 's'}`, w = `<b>${wkts}</b> wkt${wkts === 1 ? '' : 's'}`;
  return crBowls(d) ? [w, runs ? r : null] : [r, wkts ? w : null];
}

function crPick(group, btn){
  document.querySelectorAll(`#${group} .room-choice`).forEach(b => b.classList.toggle('sel', b === btn));
  if (group === 'crRoles') crTechnique();
  // [A229] an overseas player picks a country to play for
  if (group === 'crPassport') $('#crCountryWrap').classList.toggle('hide', btn.dataset.v !== '1');
  crPreview();
}

const crChosen = group => (document.querySelector(`#${group} .room-choice.sel`) || {}).dataset;

// --- create --------------------------------------------------------------------------------

// Small line icons for the role cards [A219]: a bat, a ball, gloves. Drawn in currentColor
// so a chosen card's colour carries into its icon.
const CR_SVG = p => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"
  stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
const CR_BAT = '<path d="M15.5 3.5l5 5-10.5 10.5a2.5 2.5 0 0 1-3.5 0l-1.5-1.5a2.5 2.5 0 0 1 0-3.5z"/><path d="M6 18l-3 3"/>';
const CR_BALL = '<circle cx="12" cy="12" r="8"/><path d="M7 6.5c2.5 3 2.5 8 0 11M17 6.5c-2.5 3-2.5 8 0 11"/>';
const CR_ROLE_ICON = {
  opener: CR_SVG(CR_BAT), middle: CR_SVG(CR_BAT), finisher: CR_SVG(CR_BAT + '<path d="M18 2l1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/>'),
  keeper: CR_SVG('<path d="M6 21v-9a2 2 0 0 1 4 0V8a2 2 0 0 1 4 0v4a2 2 0 0 1 4 0v3a6 6 0 0 1-6 6z"/><path d="M6 14l-2-2"/>'),
  pace: CR_SVG(CR_BALL + '<path d="M2 9h3M1 13h4"/>'), spin: CR_SVG(CR_BALL + '<path d="M20 4a10 10 0 0 1 2 6"/>'),
  allrounder: CR_SVG('<g transform="translate(-2 2) scale(.8)">' + CR_BAT + '</g><circle cx="17.5" cy="7" r="4"/>'),
};

// [A287] Short tags for the role tiles: a game's labels, not rules. The server's own line
// for each role (its `blurb`, whose claims are tested) is the tile's tooltip.
const CR_ROLE_TAG = {opener: 'New ball, most balls', middle: 'Holds it together', finisher: 'Ends it',
  keeper: 'Gloves and bat', pace: 'Hits the deck', spin: 'Turns it', allrounder: 'Does both'};
// [A287] Cosmetic only: how your player looks at the crease. Pace or spin is the role's.
const CR_TYPES = {
  pace: [{v: 'fast', label: 'Fast', tag: '145+'}, {v: 'fastmedium', label: 'Fast-medium', tag: 'Hits the seam'},
         {v: 'medium', label: 'Medium', tag: 'Swing and cutters'}],
  spin: [{v: 'finger', label: 'Finger spin', tag: ''}, {v: 'wrist', label: 'Wrist spin', tag: ''}],
};
// A spinner's type reads by arm: off-spin and leg-spin, left-arm orthodox and wrist-spin.
const crSpinName = (arm, v) => arm === 'L' ? (v === 'wrist' ? 'Left-arm wrist-spin' : 'Left-arm orthodox')
                                           : (v === 'wrist' ? 'Leg-spin' : 'Off-spin');
// A country tints the shirt on the preview card: decoration only.
const CR_KIT = {India: '#1f5bd8', Australia: '#e8b800', England: '#203a8f', 'South Africa': '#0f7a45',
  'New Zealand': '#22252b', 'West Indies': '#7d1733', 'Sri Lanka': '#1d3c94', Afghanistan: '#1366c2',
  Bangladesh: '#0b6a3c'};
const CR_FLAG = {India: 'IND', Australia: 'AUS', England: 'ENG', 'South Africa': 'SA', 'New Zealand': 'NZ',
  'West Indies': 'WI', 'Sri Lanka': 'SL', Afghanistan: 'AFG', Bangladesh: 'BAN'};

function crShowCreate(){
  CR.data = null;
  $('#career').classList.remove('started');
  $('#crMain').classList.add('hide');
  $('#crCreate').classList.remove('hide');
  const o = CR.options;
  $('#crRoles').innerHTML = o.roles.map((r, i) =>
    `<button class="room-choice cb-role${i ? '' : ' sel'}" data-v="${r.key}" title="${esc(r.blurb || '')}"
       onclick="crPick('crRoles', this)">
      <span class="cb-role-icon">${CR_ROLE_ICON[r.key] || ''}</span>
      <b>${esc(r.label)}</b><span class="cb-role-tag">${esc(CR_ROLE_TAG[r.key] || '')}</span></button>`).join('');
  const years = [];
  for (let y = o.first_debut; y <= o.last_debut; y++) years.push(y);
  $('#crDebut').innerHTML = years.map(y =>
    `<button class="room-choice${y === 2012 ? ' sel' : ''}" data-v="${y}" onclick="crPick('crDebut', this)">${y}</button>`).join('');
  // [A228] Who you are, for the papers: a celebration and up to three ambitions.
  $('#crCel').innerHTML = [{key: '', label: 'None'}, ...(o.celebrations || [])].map((c, i) =>
    `<button class="room-choice${i ? '' : ' sel'}" data-v="${c.key}" onclick="crPick('crCel', this)">${esc(c.label)}</button>`).join('');
  $('#crCountry').innerHTML = (o.nations || []).map((n, i) =>
    `<button class="room-choice${i ? '' : ' sel'}" data-v="${esc(n)}" onclick="crPick('crCountry', this)">${esc(n)}</button>`).join('');
  $('#crAmb').innerHTML = (o.ambitions || []).map(a =>
    `<button class="room-choice" data-v="${a.key}" onclick="crAmbition(this)">${esc(a.label)}</button>`).join('');
  crTechnique();
  Promise.resolve(CR.me).then(crSeedRow, crSeedRow);
  Promise.resolve(CR.me).then(crBoostRow, crBoostRow);
  crSlotsDraw();
}

// The bowling half of Technique follows the role: a pace or spin role picks its kind, an
// all-rounder only his arm (his pace or spin comes with his first spin), a batter nothing.
function crTechnique(){
  const role = (crChosen('crRoles') || {}).v, kinds = CR_TYPES[role];
  const bowls = ['pace', 'spin', 'allrounder'].includes(role);
  $('#crArmRow').classList.toggle('hide', !bowls);
  const prev = (crChosen('crType') || {}).v;
  $('#crType').innerHTML = kinds ? kinds.map((k, i) =>
    `<button class="room-choice cb-type${(prev ? prev === k.v : !i) ? ' sel' : ''}" data-v="${k.v}"
      onclick="crPick('crType', this)"><b data-type="${k.v}">${esc(k.label)}</b>${k.tag ? `<span>${esc(k.tag)}</span>` : ''}</button>`).join('')
    : '';
  if (kinds && !document.querySelector('#crType .room-choice.sel'))
    document.querySelector('#crType .room-choice').classList.add('sel');
  crPreview();
}

// The words the card shows for the chosen technique, as the server will (technique_words).
function crTechWords(){
  const role = (crChosen('crRoles') || {}).v, arm = (crChosen('crArm') || {}).v || 'R';
  const type = (crChosen('crType') || {}).v, armWord = arm === 'L' ? 'Left-arm' : 'Right-arm';
  const out = [((crChosen('crBat') || {}).v === 'L' ? 'Left' : 'Right') + '-handed bat'];
  if (role === 'spin') out.push(crSpinName(arm, type));
  else if (role === 'pace') out.push(`${armWord} ${{fast: 'fast', fastmedium: 'fast-medium', medium: 'medium'}[type] || 'seam'}`);
  else if (role === 'allrounder') out.push(`${armWord} bowler`);
  return out;
}

// The preview card, redrawn on every choice.
function crPreview(){
  if (!CR.options || !document.getElementById('cbCard')) return;
  const name = $('#crName').value.trim(), num = $('#crNumber').value.trim();
  const roleBtn = document.querySelector('#crRoles .room-choice.sel');
  const overseas = (crChosen('crPassport') || {}).v === '1';
  const nation = overseas ? ((crChosen('crCountry') || {}).v || '') : 'India';
  const surname = name ? name.split(' ').slice(-1)[0] : 'YOUR NAME';
  $('#cbShirtName').textContent = surname.toUpperCase().slice(0, 14);
  $('#cbShirtNum').textContent = num === '' ? '?' : String(Math.max(0, Math.min(99, Number(num) || 0)));
  $('#cbName').textContent = name || 'Your name';
  $('#cbName').classList.toggle('empty', !name);
  $('#cbRole').textContent = roleBtn ? roleBtn.querySelector('b').textContent : '';
  $('#cbFlag').textContent = CR_FLAG[nation] || 'OVS';
  const kit = CR_KIT[nation] || '#4b5b7c';
  $('#cbCard').style.setProperty('--kit', kit);
  // white lettering on a dark shirt, dark on a light one (Australia's gold)
  const [r, g, b] = [1, 3, 5].map(i => parseInt(kit.slice(i, i + 2), 16));
  $('#cbCard').style.setProperty('--kit-ink', 0.299 * r + 0.587 * g + 0.114 * b > 150 ? '#13213f' : '#fff');
  $('#cbTags').innerHTML = crTechWords().map(t => `<span>${esc(t)}</span>`).join('');
  const home = $('#crHome').value.trim(), debut = (crChosen('crDebut') || {}).v;
  $('#cbMeta').textContent = [debut ? `Debut ${debut}` : '', home].filter(Boolean).join(' · ');
  // a spinner's type tiles say what the arm makes them
  document.querySelectorAll('#crType b[data-type="finger"], #crType b[data-type="wrist"]').forEach(b =>
    b.textContent = crSpinName((crChosen('crArm') || {}).v || 'R', b.dataset.type));
}

// [A235] The seed box is an admin's alone (the server refuses anybody else's seed), and it
// takes ?seed= from the address so a seed can be passed on as a link.
function crSeedRow(){
  const row = document.getElementById('crSeedRow');
  if (!row) return;
  const admin = typeof ME !== 'undefined' && ME && ME.is_admin;
  row.classList.toggle('hide', !admin);
  const linked = new URLSearchParams(location.search).get('seed');
  if (admin && linked && !$('#crSeed').value) $('#crSeed').value = linked;
}
document.addEventListener('signedin', crSeedRow);

// [A310] The boost switch works for a pass holder; anybody else sees what it would do and
// where to get it. The server checks the pass again on start.
function crBoostRow(){
  const box = document.getElementById('crBoost');
  if (!box) return;
  const pass = typeof ME !== 'undefined' && ME && ME.premium;
  box.disabled = !pass;
  if (!pass) box.checked = false;
  $('#crBoostLocked').classList.toggle('hide', !!pass);
  box.closest('.cr-boost').classList.toggle('locked', !pass);
}
document.addEventListener('signedin', crBoostRow);

function crAmbition(btn){
  const on = document.querySelectorAll('#crAmb .room-choice.sel').length;
  if (!btn.classList.contains('sel') && on >= (CR.options.ambitions_max || 3)){
    slip(`Up to ${CR.options.ambitions_max || 3} ambitions.`);
    return;
  }
  btn.classList.toggle('sel');
  $('#crAmbCount').textContent = `${document.querySelectorAll('#crAmb .room-choice.sel').length}/${CR.options.ambitions_max || 3}`;
}

async function crStart(btn){
  if (CR.busy) return;
  const name = $('#crName').value.trim();
  if (!name){ slip('Give your player a name.'); $('#crName').focus(); return; }
  CR.busy = true; btn.disabled = true;
  try {
    const num = $('#crNumber').value.trim();
    const seed = typeof ME !== 'undefined' && ME && ME.is_admin ? $('#crSeed').value.trim() : '';
    const d = await crPost('/api/career/start', {
      name, role: crChosen('crRoles').v, debut: Number(crChosen('crDebut').v),
      overseas: crChosen('crPassport').v === '1',
      number: num === '' ? null : Number(num), home: $('#crHome').value.trim(),
      celebration: (crChosen('crCel') || {}).v || '',
      ambitions: [...document.querySelectorAll('#crAmb .room-choice.sel')].map(b => b.dataset.v),
      country: crChosen('crPassport').v === '1' ? ((crChosen('crCountry') || {}).v || '') : '',
      bat_hand: (crChosen('crBat') || {}).v || 'R', bowl_arm: (crChosen('crArm') || {}).v || 'R',
      bowl_type: (crChosen('crType') || {}).v || '',
      ...($('#crBoost') && $('#crBoost').checked ? {boosted: true} : {}),
      ...(seed ? {seed: Number(seed)} : {})});
    CR.seen = 0;
    const into = CR.slots && CR.slots.premium ? Number(($('#crSlotInto') || {}).value || 0) : 0;
    crSave({slot: into || null});
    if (into) crCloudSave(d);
    crShow(d, 'spin');
  } catch(e){ slip(e.message || 'Could not start a career.'); }
  finally { CR.busy = false; btn.disabled = false; }
}

// [A227] An admin redraws both spins before the career begins: the same player on a new seed.
// The button shows only for an admin; the server answers 404 to anybody else regardless.
async function crReroll(btn){
  if (CR.busy) return;
  CR.busy = true; btn.disabled = true;
  try {
    const d = await crPost('/api/career/reroll', {token: CR.data.token});
    CR.seen = 0;
    crCloudSave(d);
    crShow(d, 'spin');
  } catch(e){ slip(e.message || 'Could not reroll.'); }
  finally { CR.busy = false; btn.disabled = false; }
}

// --- one move ------------------------------------------------------------------------------

async function crMove(move){
  if (CR.busy) return;
  CR.busy = true;
  const before = CR.data.seasons.length;
  const mega = move === 'k' || move[0] === 'b' || move[0] === 'v';
  if (move[0] === 'w') crLoading('The papers go to print…', 'Your career, as the papers tell it.');
  else if (move !== 'r') crLoading(mega ? 'The auctioneer opens the bidding…' : `Playing ${CR.data.pending.year}…`);
  try {
    const d = await crPost('/api/career/move', {token: CR.data.token, move});
    if (d.seasons.length > before || !d.pending) crCloudSave(d);   // [A313] once a season, never per click
    const next = () => crShow(d, d.seasons.length > before ? 'season' : null);
    if (mega && d.auction){ CR.data = d; crHead(d); crTimeline(d); return crAuctionPlay(d.auction, next); }
    next();
  } catch(e){
    slip(e.message || 'That did not go through. Try again.');
    crShow(CR.data, null);
  } finally { CR.busy = false; }
}

function crLoading(text, sub){
  $('#crStage').innerHTML = `<div class="cr-loading"><div class="cr-ball"></div><b>${esc(text)}</b>
    <span>${esc(sub || 'Every match of the season, ball by ball.')}</span></div>`;
}

// --- drawing -------------------------------------------------------------------------------

function crShow(d, moment){
  CR.data = d;
  crSlotsDraw();
  $('#career').classList.add('started');
  $('#crCreate').classList.add('hide');
  $('#crMain').classList.remove('hide');
  // While a season is being told, the header and the chart stay where it began [A214]: the
  // season's own grade and its effect on your Rating are the end of the story, not the start.
  const hold = (moment === 'season' && !!d.season_play) || (d.season_play && !d.season_play.complete);
  crHead(d, hold);
  // The chart opens by itself only where the career is the subject: the season card and
  // the career card. Everywhere else it folds away so the decision sits near the top.
  crTimeline(d, hold, (moment === 'season' && !d.season_play) || !d.pending);
  if (moment === 'spin'){
    // The player bar shows the Rating and potential the two spins decide [A219]; it waits
    // for the names to stop rolling rather than giving the answer away first.
    $('#crHead').classList.add('cr-held');
    return crSpin(d);
  }
  $('#crHead').classList.remove('cr-held');
  if (moment === 'season') return d.season_play ? crFeed(d) : crSeason(d, d.seasons[d.seasons.length - 1]);
  if (d.pending && (d.pending.kind === 'moment' || d.pending.kind === 'incident'))
    return d.season_play ? crFeed(d) : crEnd(d);
  if (!d.pending) return crEnd(d);
  if (d.pending.kind === 'epilogue') return crEpilogue(d);
  if (d.pending.kind === 'mega') return crMega(d);
  if (d.pending.kind === 'trials') return crTrials(d);
  if (d.pending.kind === 'window') return crWindow(d);
  if (d.pending.kind === 'plan') return crPlan(d);
  if (d.pending.kind === 'coach') return crCoach(d);
  if (d.pending.kind === 'focus') return crFocus(d);
  return d.pending.kind === 'offer' ? crOffers(d) : crEvent(d);
}

// [A214] The player card: your Rating (what the engine plays), how far it is from your
// potential, and where you are now. The Season grade is each season's own mark, on the chart.
// [A226] A match you sat out says WHY in the words a fan would use: left out is selection,
// out is illness, family or international duty. Injuries come only from the injury cards.
function crAbsenceLabel(a){
  if (a === 'rested') return 'Rested';
  if (a === 'not selected') return 'Not selected';
  if (a === 'rotation') return 'Rotated';
  if (a === 'team balance' || a === 'the overseas combination') return 'Left out · ' + esc(a);
  return 'Out · ' + esc(a);
}

function crTier(r){ return r >= 90 ? 'elite' : r >= 84 ? 'star' : r >= 77 ? 'good' : 'base'; }

function crHead(d, hold){
  if (hold && d.season_play && d.season_play.complete && d.seasons.length){
    const r = d.seasons[d.seasons.length - 1];
    d = {...d, seasons: d.seasons.slice(0, -1), rating: r.rating || d.rating, age: r.age || d.age,
         potential: r.potential || d.potential,
         pending: {kind: 'season', offers: [{franchise: r.franchise, crest: r.crest}]}};
  }
  const s = d.seasons, last = s[s.length - 1];
  const club = d.pending && d.pending.offers && d.pending.offers.length === 1 && d.pending.kind !== 'offer'
    ? d.pending.offers[0] : null;
  const crest = club ? club.crest : last ? last.crest : null;
  const clubName = club ? club.franchise : last ? last.franchise : 'Unsigned';
  const lo = d.start.card || 70, hi = d.potential || 99;
  const pct = Math.max(4, Math.min(100, Math.round(100 * (d.rating - lo) / Math.max(1, hi - lo))));
  // [A224] What the potential has grown by, shown apart from what the spin gave you.
  const was = Math.min(hi, d.potential_start || hi), earned = hi - was;
  const from = Math.round(100 * (was - lo) / Math.max(1, hi - lo));
  const runs = s.reduce((a, r) => a + r.runs, 0), wkts = s.reduce((a, r) => a + r.wickets, 0);
  const tot = s.length ? `<div class="cr-tot">
      <span><b>${s.length}</b> season${s.length === 1 ? '' : 's'}</span>
      <span><b>${crNum(s.reduce((a, r) => a + r.matches, 0))}</b> matches</span>
      ${crFigs(d, runs, wkts).filter(Boolean).map(t => `<span>${t}</span>`).join('')}
      <span><b>${s.filter(r => r.champion).length}</b> title${s.filter(r => r.champion).length === 1 ? '' : 's'}</span></div>` : '';
  $('#crHead').innerHTML = `
    <div class="cr-pc">
      <div class="cr-pc-rating ${crTier(d.rating)}"><b>${d.rating}</b><span>Rating</span></div>
      <div class="cr-pc-who">
        <b>${esc(d.name)}</b>${d.nickname ? `<em class="cr-nick">“${esc(d.nickname)}”</em>` : ''}
        <span>${d.number != null ? `No. ${d.number} · ` : ''}${esc(d.role_now_label || d.role_label)} · age ${d.age}${d.overseas ? ' · overseas' : ''}${d.home ? ` · ${esc(d.home)}` : ''} · debut ${d.debut}</span>
        ${(d.technique || []).length ? `<span class="cr-tech">${d.technique.map(esc).join(' · ')}</span>` : ''}
      </div>
      <div class="cr-pc-club">${crestImg(crest, 'cr-pc-crest')}<span>${esc(clubName)}</span></div>
      <div class="cr-pc-foot">
        <div class="cr-pot" title="From where you started (${lo}) to your potential (${hi})${earned ? `, ${earned} of it earned` : ''}">
          <div class="cr-pot-bar"><i style="width:${pct}%"></i>${earned ? `<u style="left:${from}%"></u>` : ''}</div>
          <span>Potential <b>${hi}</b>${earned ? ` <em>+${earned} earned</em>` : ''}</span></div>
        ${tot}
        ${d.dynasty ? `<div class="cr-standing cr-dyn-tag">${crestImg(crDynCrest(d.dynasty), 'cr-dyn-tag-crest')}${esc(d.dynasty)} dynasty career</div>` : ''}
        ${d.staff && d.staff.length ? `<div class="cr-standing cr-dyn-staff">${crStaffWords(d.staff)}</div>` : ''}
        ${d.standing ? `<div class="cr-standing">${esc(d.standing)}</div>` : ''}
        ${d.workload ? `<div class="cr-standing cr-workload">${esc(d.workload)}</div>` : ''}
        ${(d.traits || []).length ? `<div class="cr-traits" title="Who your choices have made you">${d.traits.map(t => `<span>${esc(t)}</span>`).join('')}</div>` : ''}
        ${crSlots(d)}
        ${crMastered(d.mastered, d.focus_now)}
        ${crNationalChip(d)}
        ${crAmbitionChips(d)}
      </div>
    </div>`;
}

// [A286] Honours: what the career did, never how it plays. The nickname, feat and captaincy
// titles, the best match, who taught you, the rivalries the papers built up, and the finish.
function crHonours(h){
  if (!h) return '';
  const titles = (h.titles || []).map(t => `<span class="cr-title ${t.kind}" title="${esc(t.text)}">${t.kind === 'captain' ? '(c)' : '★'} ${esc(t.label)}</span>`).join('');
  const rivals = (h.rivalries || []).slice().sort((a, b) => b.matches - a.matches).slice(0, 3)
    .map(r => `<li>v ${esc(r.name)} (${esc(r.club)}): won ${r.won} of ${r.matches}${r.runs ? ` · ${r.runs} run${r.runs === 1 ? '' : 's'}` : ''}${r.wickets ? ` · ${r.wickets} wkt${r.wickets === 1 ? '' : 's'}` : ''}</li>`).join('');
  const rows = [
    titles ? `<div class="cr-titles">${titles}</div>` : '',
    h.signature ? `<div class="cr-hon-row"><span class="cr-label">Best match</span>${esc(h.signature)}</div>` : '',
    (h.lineage || []).length ? `<div class="cr-hon-row"><span class="cr-label">Taught by</span>${h.lineage.map(esc).join(', ')}</div>` : '',
    rivals ? `<div class="cr-hon-row"><span class="cr-label">Rivalries</span><ul>${rivals}</ul></div>` : '',
  ].join('');
  if (!rows && !h.nickname) return '';
  return `<div class="cr-honours finish-${(h.finish || 'Standard').toLowerCase()}">
      <div class="cr-hon-head"><span class="cr-label">Honours</span><span class="cr-finish">${esc(h.finish || 'Standard')} finish</span></div>
      ${h.nickname ? `<div class="cr-hon-nick">“${esc(h.nickname)}”${h.nickname_year ? `<span>the papers' name for you since ${h.nickname_year}</span>` : ''}</div>` : ''}
      ${rows}</div>`;
}

// [A285] Skills mastered for good, and what you are working on now.
function crMastered(list, focus){
  const m = (list || []).map(k => `<span class="sk mastered t${k.tier}" title="Mastered${k.year ? ' in ' + k.year : ''}: shown in enough seasons to be part of the career for good">✦ ${esc(k.label)}</span>`).join('');
  const f = focus ? `<span class="cr-focus-now">Working on: ${esc(focus)}</span>` : '';
  return m || f ? `<div class="cr-mastered">${m}${f}</div>` : '';
}

// [A282] The three skill slots: each tier, locked until the Rating opens it, and the skill
// your last season showed in it. A slot that is open but empty says so: skills are earned
// season by season, so an open slot is one to fill next season.
function crSlots(d){
  const slots = d.skill_slots || [];
  if (!slots.length || !d.seasons.length) return '';
  return `<div class="cr-slots">${slots.map(x => {
    if (!x.open) return `<span class="cr-slot locked" title="${esc(x.name)} skills open at Rating ${x.opens_at}"><em>${esc(x.name)}</em>🔒 ${x.opens_at}</span>`;
    if (!x.skill) return `<span class="cr-slot empty" title="Open: earn a ${esc(x.name.toLowerCase())} skill next season"><em>${esc(x.name)}</em>open</span>`;
    return `<span class="cr-slot t${x.tier}" title="${esc(x.skill.blurb)}"><em>${esc(x.name)}</em>${esc(x.skill.label)}</span>`;
  }).join('')}${(d.combos_now || []).map(c => `<span class="cr-combo">★ ${esc(c)}</span>`).join('')}</div>${d.combo_hint ? `<div class="cr-combo-hint">${esc(d.combo_hint)}</div>` : ''}`;
}

// [A285] How the season's focus went: the challenge, the matches that met it, and the skill
// it works toward.
function crFocusResult(r){
  const f = r.focus;
  if (!f) return '';
  const dots = (f.hits || []).map(h => `<i class="${h ? 'hit' : ''}"></i>`).join('');
  return `<div class="cr-focus-result ${f.done ? 'done' : ''}">
      <span class="cr-label">Focus · ${esc(f.label)}</span>
      <b>${f.done ? 'Challenge met' : 'Challenge missed'} · ${f.met} of ${f.target}</b>
      <span>${esc(f.challenge)} · works toward ${esc(f.skill_label)}${f.switched ? ' · a new focus, bedding in' : ''}</span>
      ${dots ? `<span class="cr-focus-dots" title="Your matches this season: lit where the challenge was met">${dots}</span>` : ''}
    </div>`;
}

// [A282] A season's skills, the first-ever ones marked new, and the combinations they make.
function crSeasonSkills(r){
  const chips = (r.skills || []).map(k =>
    `<span class="sk t${k.tier}" title="${esc(SKILL_TIER[k.tier] + ' skill: ' + k.blurb)}">${esc(k.label)}${k.new ? ' <b class="sk-new">NEW</b>' : ''}</span>`).join('');
  const combos = (r.combos || []).map(c => `<span class="cr-combo">★ ${esc(c)}</span>`).join('');
  return `<span class="skills">${chips}</span>${combos}`;
}

// [A229] Your country and your international record so far.
function crNationalChip(d){
  if (!d.country) return '';
  const cls = d.in_side ? 'in' : d.caps ? 'out' : '';
  const what = d.in_side ? `in the side · ${d.caps} international${d.caps === 1 ? '' : 's'}`
    : d.caps ? `${d.caps} international${d.caps === 1 ? '' : 's'} · out of the side` : 'uncapped';
  return `<div class="cr-nt ${cls}"><b>${esc(d.country)}</b> ${what}</div>`;
}

// [A228] The ambitions set on the first day, and how each stands.
function crAmbitionChips(d){
  if (!d.ambitions || !d.ambitions.length) return '';
  return `<div class="cr-ambs">${d.ambitions.map(a =>
    `<span class="cr-amb ${a.state}" title="${a.state === 'done' ? 'Done in ' + a.year : a.state === 'broken' ? 'Out of reach since ' + a.year : 'Still to do'}">${a.state === 'done' ? '✓' : a.state === 'broken' ? '✕' : '○'} ${esc(a.label)}</span>`).join('')}</div>`;
}

// The path of a career [A214]: a bar per season for your Rating, a dot for that season's
// grade, and your potential as a line. Rating moves with age and what happens to you; the
// dots are the luck of each season around it.
function crTimeline(d, hold, open){
  const held = hold && d.season_play && d.season_play.complete;
  const s = held ? d.seasons.slice(0, -1) : d.seasons;
  if (!s.length){ $('#crTimeline').innerHTML = ''; return; }
  // [A224] the potential as it stood: each season's own line, and the key the latest
  const pot = held ? (d.seasons[d.seasons.length - 1].potential || d.potential) : d.potential;
  const y = v => Math.max(0, Math.min(100, (v - 55) / (99 - 55) * 100));
  const peak = Math.max(...s.map(r => r.rating || r.card));
  // Gridlines at 70, 80 and 90 across the whole plot, as a background that scrolls with it
  // (`local`), so they run on however many seasons there are. The bar area is 120px tall and
  // starts 20px down the plot; the numbers sit in a gutter on the left of the first column.
  const gy = g => (20 + 120 * (1 - y(g) / 100)).toFixed(1);
  const grid = [70, 80, 90].map(g => `linear-gradient(to bottom,transparent ${gy(g)}px,rgba(255,255,255,.09) ${gy(g)}px,`
    + `rgba(255,255,255,.09) calc(${gy(g)}px + 1px),transparent calc(${gy(g)}px + 1px))`).join(',');
  $('#crTimeline').innerHTML = `
    <details class="cr-path-wrap"${open ? ' open' : ''}>
    <summary>Career path <span>${s.length} season${s.length === 1 ? '' : 's'} · peak Rating ${peak}</span></summary>
    <div class="cr-path">
      <div class="cr-path-key">
        <span class="cr-path-tiers" title="Rating bars by level">Rating <i class="t base"></i>&lt;77 <i class="t good"></i>77+
          <i class="t star"></i>84+ <i class="t elite"></i>90+</span>
        <span><i class="dot hot"></i>Grade 3+ above <i class="dot cold"></i>3+ below <i class="dot"></i>close</span>
        <span><i class="pot"></i>Potential ${pot}</span>
        ${s.some(r => r.squad) ? '<span><i class="t good faded"></i>Squad season</span>' : ''}</div>
      <div class="cr-path-plot" style="background-image:${grid}">
        ${s.map((r, i) => { const rt = r.rating || r.card; return `
        <div class="cr-path-col${r.champion ? ' champ' : ''}${r.squad ? ' squad' : ''}" title="${r.year} · ${esc(r.franchise)} · Rating ${rt} · grade ${r.card}${r.champion ? ' · champions' : ''}">
          <div class="cr-path-area">
            ${i ? '' : [70, 80, 90].map(g => `<span class="cr-path-axis" style="bottom:${y(g)}%">${g}</span>`).join('')}
            <div class="cr-path-pot" style="bottom:${y(r.potential || d.potential)}%"></div>
            <div class="cr-path-bar ${crTier(rt)}" style="height:${y(rt)}%"><b>${rt}</b></div>
            ${r.champion ? `<div class="cr-path-cup" style="bottom:${y(rt)}%">🏆</div>` : ''}
            <div class="cr-path-dot${r.card >= rt + 3 ? ' hot' : r.card <= rt - 3 ? ' cold' : ''}" style="bottom:${y(r.card)}%"></div>
          </div>
          ${crestImg(r.crest, 'cr-path-crest')}<span>${String(r.year).slice(2)}</span>
        </div>`; }).join('')}
      </div>
    </div></details>`;
  // the latest season in view, also when the chart is opened later (closed, it has no width)
  const wrap = document.querySelector('.cr-path-wrap'), plot = document.querySelector('.cr-path-plot');
  const toEnd = () => { if (plot) plot.scrollLeft = plot.scrollWidth; };
  toEnd();
  if (wrap) wrap.addEventListener('toggle', toEnd);
}

function crTemplateCard(label, t, cls, what){
  return `<div class="cr-spin-card ${cls}">
    <div class="cr-spin-label">${label}</div>
    ${crestImg(t.crest, 'cr-spin-crest')}
    <b class="cr-roll" data-final="${esc(t.name)}">${esc(t.name)}</b>
    <span>${t.year} · ${esc(t.franchise)}</span>
    ${t.card ? `<div class="cr-spin-num cr-held"><b>${t.card}</b><i>${what}</i></div>` : ''}
  </div>`;
}

function crSpin(d){
  $('#crStage').innerHTML = `
    <div class="cr-spin">
      ${crTemplateCard('You start like', d.start, 'start', 'your Rating at 19')}
      ${crTemplateCard('Your ceiling', d.ceiling, 'ceiling', 'your potential')}
    </div>
    ${d.other_ceiling ? `<p class="room-note cr-boost-spin">★ Pass boost: a second ceiling spin drew
      <b>${esc(d.other_ceiling.name)} ${d.other_ceiling.year}</b> (${d.other_ceiling.card}). The better one is kept.</p>` : ''}
    <p class="room-note cr-spin-note">You rise from the first toward the second. How far past it, and for how long, is up to you.</p>
    <div class="foot-actions cr-held" id="crSpinGo" style="justify-content:center">
      <button class="act lead" onclick="crShow(CR.data, null)">See who wants you</button>
      ${typeof ME !== 'undefined' && ME && ME.is_admin
        ? '<button class="act" onclick="crReroll(this)" title="Admin only">Reroll spins</button>' : ''}
    </div>`;
  crRoll(() => {
    $('#crHead').classList.remove('cr-held');
    const go = document.getElementById('crSpinGo');
    if (go) go.classList.remove('cr-held');
  });
}

// A short decelerating flicker of real names before the spin settles, like the deal's
// (rollDeal): the result is already fixed by the server, this only reveals it.
function crRoll(done){
  const els = [...document.querySelectorAll('.cr-roll')];
  // Each card's number appears as its name settles, and `done` runs once both have.
  const settle = el => {
    el.textContent = el.dataset.final;
    el.classList.add('settled');
    const num = el.parentElement.querySelector('.cr-spin-num');
    if (num) num.classList.remove('cr-held');
    if (els.every(e => e.classList.contains('settled')) && done) done();
  };
  if (matchMedia('(prefers-reduced-motion: reduce)').matches || !els.length){
    els.forEach(settle);
    if (!els.length && done) done();
    return;
  }
  const pool = ['V Kohli', 'MS Dhoni', 'JJ Bumrah', 'SP Narine', 'AB de Villiers', 'R Ashwin',
                'CH Gayle', 'SL Malinga', 'RG Sharma', 'Rashid Khan', 'AD Russell', 'DA Warner'];
  els.forEach((el, n) => {
    let delay = 40, steps = 0;
    (function tick(){
      if (steps++ > 10 + 5 * n){ settle(el); return; }
      el.textContent = pool[Math.floor(Math.random() * pool.length)];
      delay *= 1.13;
      setTimeout(tick, delay);
    })();
  });
}

function crPlace(o){
  // [A295] The stacked club: its own selection would leave you out.
  if (o.starts === false)
    return `Would not start: ${o.rival}${o.rival_rating != null ? ` (${o.rival_rating})` : ''} has the spot`;
  // [A239] Past the five, the change bowler: an over or two when someone is being hit.
  if (o.attack_rank != null && o.attack_rank > 5)
    return (o.position != null ? `Bats at ${o.position} · ` : '') + 'first change with the ball';
  if (o.attack_rank != null)
    return o.attack_rank <= 2 ? 'Opens the bowling' : `Bowls ${crOrd(o.attack_rank)} in the attack`;
  return o.position != null ? `Bats at ${o.position}` : '';
}

function crOffers(d){
  const p = d.pending;
  // The squad's twelve's mean card rating, without you [A218]: a bar from a weak squad (74)
  // to a great one (90), so three offers compare at a glance rather than by reading numbers.
  // [A230] In words, not a number: the bar runs over the real squads' range (77 to 84).
  const strength = o => o.strength == null ? '' : `<div class="cr-strength" title="How strong the squad is, without you">
      <i><b style="width:${Math.max(6, Math.min(100, Math.round(100 * (o.strength - 76) / 8)))}%"></b></i><em>${esc(o.strength_words)}</em></div>`;
  const deal = (o, i) => o.contract_year
    ? `<div class="cr-deal"><button class="act lead" onclick="crMove('o${i}')">Play on</button>
         <span>Year ${o.contract_year} of ${o.contract_years} · ${esc(o.price)}</span></div>`
    : `<div class="cr-deal">
         <button class="act lead" onclick="crMove('o${i}')">1 year · ${esc(o.price)}</button>
         ${o.price3 ? `<button class="act" onclick="crMove('c${i}')">3 years · ${esc(o.price3)}/yr</button>` : ''}
       </div>`;
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · SEASON ${p.season_no}</div>
      <h2 class="cr-h">${p.offers.some(o => o.contract_year) ? 'Your contract goes on'
        : p.season_no === 1 ? 'Who signs you?' : 'Who wants you this season?'}</h2>
      ${p.club_gone ? `<p class="room-note" style="text-align:center">${esc(p.club_gone)} have no team in ${p.year}, so there is no staying put.</p>` : ''}
      ${p.cold ? `<p class="cr-warn">Your club has not asked you to stay. Things have not been good between you.</p>` : ''}
      ${p.squad ? `<p class="cr-warn">Last season was poor: you start this one as a squad player and
        will get only a few matches.${p.offers.some(o => o.contract_year) ? ' Your contract keeps you safe from release.'
        : ' Another poor season and nobody will sign you.'}</p>` : ''}
      <div class="cr-offers">${p.offers.map((o, i) => `
        <div class="cr-offer${o.stay ? ' stay' : ''} ${crestClass(o.crest)}">
          ${o.stay ? `<span class="cr-tag">${o.contract_year ? 'Contract' : 'Stay'}</span>` : ''}
          ${crestImg(o.crest, 'cr-offer-crest')}
          <b>${esc(o.franchise)}</b>
          <span class="cr-place">${esc(crPlace(o))}</span>
          ${strength(o)}
          ${deal(o, i)}
        </div>`).join('')}</div>
      <p class="room-note">A three-year deal fixes your price for three seasons and keeps you
        safe from release, but you cannot move or earn a raise. Stronger squads win more
        titles, but you may play a smaller part in them.</p>
      ${crRetireButton(p)}
    </div>`;
}

// --- trials and the debut auction [A288] ----------------------------------------------------
// Four clubs invite you to a trial; you go to two. How each goes is decided by the seed, and
// the clubs that saw you bid hardest at the uncapped auction that follows.

function crTrials(d){
  const p = d.pending;
  CR.trials = [];
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · TRIALS</div>
      <h2 class="cr-h">Four clubs want a look at you</h2>
      <p class="room-note cr-mega-note">Pick two trials. The clubs that see you bid hardest at the
        auction, and a club short in your role wants you most.</p>
      <div class="cr-offers cr-trials">${p.offers.map((o, i) => `
        <button class="cr-offer ${crestClass(o.crest)}" id="crTrial${i}" onclick="crPickTrial(${i})" aria-pressed="false">
          ${o.need ? `<span class="cr-tag">${esc(o.need)}</span>` : ''}
          ${crestImg(o.crest, 'cr-offer-crest')}
          <b>${esc(o.franchise)}</b>
          <span class="cr-place">${esc(crPlace(o))}</span>
          <span class="cr-place">${esc(o.strength_words || '')}</span>
        </button>`).join('')}</div>
      <div class="foot-actions" style="justify-content:center">
        <button class="act lead" id="crTrialGo" disabled onclick="crMove('v' + CR.trials.slice().sort().join(''))">Go to the trials</button></div>
    </div>`;
}

function crPickTrial(i){
  const at = CR.trials.indexOf(i);
  if (at >= 0) CR.trials.splice(at, 1);
  else { CR.trials.push(i); if (CR.trials.length > 2) CR.trials.shift(); }
  document.querySelectorAll('.cr-trials .cr-offer').forEach((el, j) => {
    const on = CR.trials.includes(j);
    el.classList.toggle('picked', on);
    el.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  $('#crTrialGo').disabled = CR.trials.length !== 2;
}

// --- the trade window [A289] -----------------------------------------------------------------
// Between the seasons of a deal: what another club, or your own, has put on the table, and
// a move you can ask for yourself.

const CR_WINDOW_TAG = {higher: 'Bat higher', captain: 'Captaincy', bowl: 'Bowl full time', shopped: 'Your club wants to trade you'};

function crWindow(d){
  const p = d.pending, w = p.window, here = p.offers[0];
  CR.ask = null;
  const card = (o, tag, body, button) => `
    <div class="cr-offer ${crestClass(o.crest)}">
      ${tag ? `<span class="cr-tag">${esc(tag)}</span>` : ''}
      ${crestImg(o.crest, 'cr-offer-crest')}
      <b>${esc(o.franchise)}</b>
      <span class="cr-place">${esc(crPlace(o))}</span>
      ${body ? `<p class="room-note">${esc(body)}</p>` : ''}
      <div class="cr-deal">${button}</div>
    </div>`;
  const stay = card(here, 'Your club', `Year ${here.contract_year} of ${here.contract_years} · ${here.price}`,
    `<button class="act lead" onclick="crMove('x0')">Stay</button>`);
  const events = w.events.map((e, i) => card(e.offer, CR_WINDOW_TAG[e.kind], e.text,
    `<button class="act" onclick="crMove('x${i + 1}')">Go to ${esc(e.offer.short)}</button>`)).join('');
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · TRADE WINDOW · SEASON ${p.season_no}</div>
      <h2 class="cr-h">${w.events.length ? 'Something is on the table' : 'The trade window is open'}</h2>
      ${w.events.length ? '' : `<p class="room-note cr-mega-note">Nobody has come for you. Stay put, or ask for a move yourself.</p>`}
      <div class="cr-offers">${stay}${events}</div>
      <details class="cr-ask">
        <summary>Ask for a trade</summary>
        <p class="room-note">Your fee and contract go with you. ${w.captain
          ? 'You hold the armband here: your club will not let you go.'
          : 'A club that trusts you will refuse, and the other club only says yes if it is short where you play, or you are a star. Asking costs you goodwill at your club either way.'}</p>
        <div class="cr-ask-clubs">${w.clubs.map((o, i) => `
          <button class="cr-ask-club ${crestClass(o.crest)}" onclick="crPickAsk(${i}, this)">
            ${crestImg(o.crest, 'cr-ask-crest')}<b>${esc(o.short)}</b>
            <span>${esc(o.need || o.strength_words || '')}</span></button>`).join('')}</div>
        <div class="foot-actions" style="justify-content:center">
          <button class="act" id="crAskGo" disabled onclick="crMove('a' + CR.ask)">Ask for the move</button></div>
      </details>
      ${crRetireButton(p)}
    </div>`;
}

function crPickAsk(i, btn){
  CR.ask = i;
  document.querySelectorAll('.cr-ask-club').forEach(b => b.classList.toggle('picked', b === btn));
  $('#crAskGo').disabled = false;
}

// --- a mega-auction year [A212] --------------------------------------------------------------
// Every contract ends. Your club may come to you with a retention offer at one of the real
// slabs; take it, or go into the auction at a base price you choose.

function crMega(d){
  const p = d.pending, m = p.mega, last = d.seasons[d.seasons.length - 1];
  CR.base = m.suggested;
  const retain = m.retain ? `
    <div class="cr-offer stay cr-retain ${crestClass(m.retain.crest)}">
      <span class="cr-tag">Retention</span>
      ${crestImg(m.retain.crest, 'cr-offer-crest')}
      <b>${esc(m.retain.franchise)}</b>
      <span class="cr-place">${esc(crPlace(m.retain))}</span>
      <div class="cr-deal"><button class="act lead" onclick="crMove('k')">Stay · ${esc(m.retain.price)}</button></div>
      <p class="room-note">Your club wants to keep you before the auction, at a retention slab.</p>
    </div>` : '';
  const noRetain = m.retain ? '' : `<p class="room-note cr-mega-note">${esc(last.franchise)} have not asked to retain you.
      Retention is offered from a season card of ${m.retain_card}.</p>`;
  const mini = m.kind === 'mini';
  const why = !mini ? '' : m.why === 'released'
    ? `<p class="cr-warn">${esc(last.franchise)} have released you. Set a base price: if nobody meets it, your IPL career is over.</p>`
    : `<p class="room-note cr-mega-note">${esc(last.franchise)} have no team in ${p.year}. You go into the mini auction.</p>`;
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · ${mini ? 'MINI' : 'MEGA'} AUCTION · SEASON ${p.season_no}</div>
      <h2 class="cr-h">${mini ? 'Back in the auction' : 'Every contract ends this year'}</h2>
      ${why}
      ${p.squad && !mini ? `<p class="cr-warn">Last season was poor: whoever buys you, you start as a squad player.</p>` : ''}
      ${mini ? '' : noRetain}
      <div class="cr-offers cr-mega${m.retain ? '' : ' solo'}">
        ${retain}
        <div class="cr-offer cr-auction">
          <span class="cr-tag">Auction</span>
          <b>Go into the auction</b>
          <span class="cr-place">Your base price</span>
          <div class="cr-bases">${m.bases.map((b, i) => `<button class="room-choice${i === m.suggested ? ' sel' : ''}"
            onclick="crPickBase(${i}, this)">${esc(b)}${i === m.suggested ? '<i>usual</i>' : ''}</button>`).join('')}</div>
          <div class="cr-deal"><button class="act${m.retain ? '' : ' lead'}" onclick="crMove('b' + CR.base)">Enter the auction</button></div>
          <p class="room-note">Every club bids what it thinks you are worth. Set your base too high
            and nobody may meet it${mini && m.why === 'released' ? '.' : ': then a club signs you late, at your base, as a squad player.'}</p>
        </div>
      </div>
      ${crRetireButton(p)}
    </div>`;
}

function crPickBase(i, btn){
  CR.base = i;
  document.querySelectorAll('.cr-bases .room-choice').forEach(b => b.classList.toggle('sel', b === btn));
}

// The bidding, played back: at most ~4 s whatever the number of bids (the auction floor's
// own budget, A146), then the hammer. With the floor's sound and auctioneer [A218]: a knock
// per bid (at most one every 90 ms, so a long war rattles rather than roars), the strip of
// the last six bids, the stage in the leading club's colours, and the sale announced.
const CR_KNOCK_GAP = 90;

function crAucSound(){
  const el = document.getElementById('crAucSound');
  if (!el) return;
  el.innerHTML = `
    <button class="auc-sound-btn${SOUND_ON ? ' on' : ''}" onclick="setSound(${!SOUND_ON}); crAucSound()"
      title="Gavel and bids">${SOUND_ON ? 'Sound on' : 'Sound off'}</button>
    <button class="auc-sound-btn${VOICE_ON ? ' on' : ''}" onclick="setVoice(${!VOICE_ON}); crAucSound()"
      title="The auctioneer announces the sale">${VOICE_ON ? 'Voice on' : 'Voice off'}</button>`;
}

function crAucTrail(bids){
  const el = document.getElementById('crAucTrail');
  if (!el) return;
  if (!bids.length){ el.innerHTML = '<span class="auc-trail-sum">No bids yet</span>'; return; }
  const teams = [];
  bids.forEach(b => { if (!teams.includes(b.short)) teams.push(b.short); });
  const who = teams.length === 2 ? `${teams[0]} v ${teams[1]}` : teams.length === 1 ? teams[0] : `${teams.length} teams`;
  const last = bids.slice(-6);
  el.innerHTML = `<span class="auc-trail-sum"><b>${bids.length}</b> bid${bids.length === 1 ? '' : 's'} · ${esc(who)}</span>
    <span class="auc-trail-bids">${last.map((b, i) => `<span class="auc-trail-bid ${crestClass(b.crest)}${i === last.length - 1 ? ' new' : ''}"
      title="${esc(b.short)} ${esc(b.price)}">${crestImg(b.crest, '', `<i>${esc(b.short)}</i>`)}${esc(b.price)}</span>`).join('')}</span>`;
}

function crAuctionPlay(a, done){
  const name = (CR.data && CR.data.name) || 'You';
  const british = VOICE_STYLE === 'british';
  const finish = `<div class="foot-actions" style="justify-content:center">
      <button class="act lead" id="crAucGo">Continue</button></div>`;
  if (a.retained){
    $('#crStage').innerHTML = `<div class="cr-step"><div class="cr-auc-stage sold ${crestClass(a.crest)}">
      <div class="cr-auc-sound" id="crAucSound"></div>
      <div class="over-line">RETAINED</div>${crestImg(a.crest, 'cr-auc-crest')}
      <b class="cr-auc-price">${esc(a.price)}</b><span>${esc(a.franchise)} keep you</span></div>${finish}</div>`;
    crAucSound();
    $('#crAucGo').onclick = done;
    play('sold', true);
    speak(british ? ['Retained.', `${name} stays with ${a.franchise},`, `at ${priceSpoken(a.price_lakh)}.`]
                  : `${name} retained by ${a.franchise} for ${priceWords(a.price_lakh)}.`);
    return;
  }
  $('#crStage').innerHTML = `<div class="cr-step"><div class="cr-auc-stage" id="crAuc">
      <div class="cr-auc-sound" id="crAucSound"></div>
      <div class="over-line">ON THE BLOCK · BASE ${esc(a.base)}</div>
      <div class="cr-auc-lead" id="crAucLead"><b class="cr-auc-price">${esc(a.base)}</b><span>Who will open?</span></div>
      <div class="auc-trail cr-auc-trail" id="crAucTrail"></div>
      <div class="cr-auc-stamp" id="crAucStamp"></div></div>
      <div id="crAucAfter"></div></div>`;
  crAucSound();
  crAucTrail([]);
  speak(british ? [`${name}.`, 'Who will open the bidding?'] : `${name}. Base price ${a.base.replace('₹', '')}.`);
  const bids = a.bids, reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const gap = reduce ? 0 : Math.max(40, Math.min(220, 4000 / Math.max(1, bids.length)));
  const stage = $('#crAuc');
  let i = 0, lastKnock = 0, tint = '';
  const retint = cls => { if (tint) stage.classList.remove(tint); tint = cls; if (cls) stage.classList.add(cls); };
  const hammer = () => {
    stage.classList.add(a.sold ? 'sold' : 'unsold');
    retint(crestClass(a.crest));
    $('#crAucStamp').innerHTML = a.sold ? `SOLD · ${esc(a.short)}` : 'UNSOLD';
    $('#crAucLead').innerHTML = `${crestImg(a.crest, 'cr-auc-crest')}<b class="cr-auc-price">${esc(a.price)}</b>
      <span>${a.sold ? esc(a.franchise) : a.ended ? 'Nobody bid. Your IPL career is over.'
        : `Nobody met your base. ${esc(a.franchise)} sign you late, as a squad player.`}</span>`;
    $('#crAucAfter').innerHTML = finish;
    $('#crAucGo').onclick = done;
    if (a.sold){
      play('sold', true);
      speak(british ? ['Sold!', `${name}.`, `To ${a.franchise},`, `at ${priceSpoken(a.price_lakh)}.`]
                    : `Sold! ${name}, to ${a.franchise}, for ${priceWords(a.price_lakh)}.`);
    } else {
      play('unsold');
      speak(british ? [`${name}.`, 'No bid. Passed.'] : `${name}. Unsold.`);
    }
  };
  (function step(){
    if (i >= bids.length) return setTimeout(hammer, reduce ? 0 : 500);
    const b = bids[i++];
    $('#crAucLead').innerHTML = `${crestImg(b.crest, 'cr-auc-crest')}<b class="cr-auc-price">${esc(b.price)}</b><span>${esc(b.short)}</span>`;
    retint(crestClass(b.crest));
    crAucTrail(bids.slice(0, i));
    const now = performance.now();
    if (now - lastKnock >= CR_KNOCK_GAP){ lastKnock = now; play('bid', false); }
    setTimeout(step, gap);
  })();
}

// --- the captain's bowling plan [A213] ------------------------------------------------------
// A phase for each of your side's bowlers. The order the server lists them in is the order
// the move's digits follow: 0 any, 1 powerplay, 2 middle, 3 death.

const CR_PHASES = [['Any', null], ['Powerplay', 'powerplay'], ['Middle', 'middle'], ['Death', 'death']];

function crPlanStart(plan){
  CR.plan = plan.map(b => Math.max(0, CR_PHASES.findIndex(([, p]) => p === b.phase)));
  CR.planDirty = false;
}

function crPlanRows(plan){
  return plan.map((b, i) => {
    const facts = b.you ? 'You' : [b.style ? b.style[0].toUpperCase() + b.style.slice(1) : null,
      b.wickets != null ? `${b.wickets} wkts` : null, b.economy != null ? `econ ${b.economy.toFixed(2)}` : null]
      .filter(Boolean).join(' · ');
    return `<div class="cr-plan-row"><span class="cr-plan-who"><b>${b.you ? 'You' : esc(b.name)}</b><i>${esc(b.you ? 'your own overs' : facts)}</i></span>
      <div class="cr-plan-ph">${CR_PHASES.map(([label], j) => `<button class="room-choice${CR.plan[i] === j ? ' sel' : ''}"
        onclick="crPlanPick(${i}, ${j}, this)">${label}</button>`).join('')}</div></div>`;
  }).join('');
}

function crPlanPick(i, j, btn){
  CR.plan[i] = j;
  CR.planDirty = true;
  btn.parentElement.querySelectorAll('.room-choice').forEach(b => b.classList.toggle('sel', b === btn));
}

function crPlan(d){
  const p = d.pending, o = p.offers[0];
  crPlanStart(p.plan);
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · ${esc(o.franchise).toUpperCase()} · CAPTAIN</div>
      <h2 class="cr-h">Your bowling plan</h2>
      <p class="room-note" style="text-align:center">Give each bowler a phase. Their overs go there first;
        a bowler kept for the death is held back until he is needed. Nobody bowls more than four
        overs or two running, and a plan never leaves an innings short of bowlers.</p>
      <div class="cr-plan">${crPlanRows(p.plan)}</div>
      <div class="foot-actions" style="justify-content:center">
        <button class="act lead" onclick="crMove('p' + CR.plan.join(''))">Start the season</button></div>
      ${crRetireButton(p)}
    </div>`;
}

function crRetireButton(p){
  return p.can_retire ? `<div class="foot-actions" style="justify-content:center">
        <button class="act" onclick="crRetire()">Retire instead</button></div>` : '';
}

function crRetire(){
  if (!confirm('Retire now? Your career ends here.')) return;
  crMove('r');
}

function crEvent(d){
  const p = d.pending, e = p.event, o = p.offers[0];
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · ${esc(o.franchise).toUpperCase()} · BEFORE THE SEASON</div>
      <div class="cr-event cr-event-${esc(e.key)}">
        <div class="cr-event-icon">${CR_EVENT_ICON[e.key] || '◆'}</div>
        <h2 class="cr-h">${esc(e.title)}</h2>
        <p>${esc(e.text)}</p>
        <div class="cr-event-opts">${e.options.map((o, i) =>
          `<button class="cr-opt${i ? '' : ' lead'}" onclick="crMove('e${i}')">
            <b>${esc(o.label)}</b><span>${esc(o.hint)}</span></button>`).join('')}</div>
      </div>
      ${crRetireButton(p)}
    </div>`;
}

// [A238] The coach's offer: a trial in a new job, the full-time role a good trial earned, or a
// full-time bowler's job. Worded as the coach would say it; turning it down is a real answer.
function crCoach(d){
  const p = d.pending, e = p.coach, o = p.offers[0];
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · ${esc(o.franchise).toUpperCase()} · FROM THE COACH</div>
      <div class="cr-event cr-event-coach cr-coach">
        <div class="cr-event-icon">📋</div>
        <h2 class="cr-h">${esc(e.title)}</h2>
        <p>${esc(e.text)}</p>
        <div class="cr-event-opts">${e.options.map((o, i) =>
          `<button class="cr-opt${i ? '' : ' lead'}" onclick="crMove('t${i}')">
            <b>${esc(o.label)}</b><span>${esc(o.hint)}</span></button>`).join('')}</div>
      </div>
      ${crRetireButton(p)}
    </div>`;
}

// [A285] What to work on this season: each focus names the skill it works toward and the
// coach's challenge for it. Meet the challenge and the season builds a full step of the work;
// miss it and it builds half. The skill itself is still earned by a season that shows it.
function crFocus(d){
  const p = d.pending, o = p.offers[0];
  const card = (f, i) => {
    if (!f.key) return `<button class="cr-focus none" onclick="crMove('f${i}')">
        <b>${esc(f.label)}</b><span>${esc(f.blurb)}</span></button>`;
    const pct = Math.round(100 * Math.min(1, f.built));
    return `<button class="cr-focus${f.current ? ' current' : ''}" onclick="crMove('f${i}')">
        ${f.current ? '<em class="cr-focus-tag">Keep at it</em>' : ''}
        <b>${esc(f.label)}</b>
        <span class="cr-focus-skill">Works toward <span class="sk t${f.tier}">${esc(f.skill_label)}</span></span>
        <span class="cr-focus-chal">Challenge: ${esc(f.challenge)}, in ${f.target} matches</span>
        <span>${esc(f.blurb)}</span>
        <span class="gauge" title="How far this work is built"><i style="width:${pct}%"></i></span>
      </button>`;
  };
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · ${esc(o.franchise).toUpperCase()} · PRE-SEASON</div>
      <h2 class="cr-h">What will you work on this season?</h2>
      <p class="cr-sub">Meet the coach's challenge and the work pays off in full next season; miss it and it still counts for half. A new focus takes a season to bed in. Show a skill in ${d.master_seasons || 4} seasons and it is mastered for good.</p>
      <div class="cr-focus-grid">${p.focus.map(card).join('')}</div>
      ${crRetireButton(p)}
    </div>`;
}

const CR_EVENT_ICON = {quiet: '☀', form: '🔥', niggle: '🩹', captain: '©', coach: '🎓', injury: '🩹',
  fracture: '🦴', mentor: '🤝', rivalry: '⚔', slump: '🌧', home_league: '✈', one_more: '⏳',
  endorsement: '📸', trade: '🔁', youngster: '🌱', workload: '🧭', fitness: '🏋',
  press_feud: '📰', lead: '©'};

// --- the season as it happens [A202] ---------------------------------------------------------
// Your matches arrive one at a time, the table and the cap race moving with them. Playoff
// matches stop the feed and can be watched ball by ball on the solo season's scoreboard.

const CR_FEED_MS = 420;

function crStageName(stage, n){
  return stage === 'league' ? `Match ${n}` : stage;
}

// How a game went, for its colour [A218]: declared marks, presentation only -- a fifty or
// three wickets is a big game, thirty runs or two wickets a good one; out cheaply, or two
// overs or more at eleven an over without a wicket, a poor one. A bowler out cheaply at
// number ten has not had a poor game, so a batting failure is marked only for a batter.
function crBatTone(l){
  if (l.runs >= 50) return 'great';
  if (l.runs >= 30) return 'good';
  return l.out && l.runs < 10 && !crBowls(CR.data) ? 'poor' : '';
}
function crBowlTone(l){
  if (l.wickets >= 3) return 'great';
  if (l.wickets >= 2) return 'good';
  return !l.wickets && l.bowl_balls >= 12 && 6 * l.bowl_runs / l.bowl_balls >= 11 ? 'poor' : '';
}

function crFigures(l){
  if (l.dropped) return '<span class="cr-dnp drop">Dropped</span>';
  if (!l.played) return l.absence
    ? `<span class="cr-dnp out">${crAbsenceLabel(l.absence)}</span>`
    : '<span class="cr-dnp">Did not play</span>';
  const bat = l.batted ? `<span class="cr-fig ${crBatTone(l)}"><b>${l.runs}${l.out ? '' : '*'}</b> <i>(${l.balls})</i></span>` : null;
  const bowl = l.bowl_balls ? `<span class="cr-fig ${crBowlTone(l)}"><b>${l.wickets}/${l.bowl_runs}</b> <i>(${crOvers(l.bowl_balls)})</i></span>` : null;
  const bits = crBowls(CR.data) ? [bowl, bat] : [bat, bowl];
  return bits.filter(Boolean).join(' · ') || '<span class="cr-dnp">Not needed</span>';
}

// Career milestones reached in this match [A209], under its row.
function crFeedMilestones(l){
  if (!l.milestones || !l.milestones.length) return '';
  return `<li class="cr-ms">${l.milestones.map(t => `<span>★ ${esc(t)}</span>`).join('')}</li>`;
}

const crOvers = balls => balls % 6 ? `${Math.floor(balls / 6)}.${balls % 6}` : String(balls / 6);

// [A313] A pass holder's season carries every match's over log (`cards_full`), so any match
// with a scorecard can be watched ball by ball, not only the playoffs and key moments.
function crHasPass(){ return typeof ME !== 'undefined' && !!(ME && ME.premium); }
// Shown only once it is known the player has no pass (ME loaded), never as a guess.
function crPassKnownMissing(){ return typeof ME !== 'undefined' && !!ME && !ME.premium; }

// [A354] A free player's career lives in this browser only; the season card says so once a
// season, with what a pass would do about it.
function crKeepTeaser(){
  if (!crPassKnownMissing()) return '';
  return `<div class="pass-teaser"><span><b>This career lives in this browser only.</b> A pass keeps
    five careers on your account and starts a club dynasty.</span>
    <button class="act minor" onclick="passPromo('career-keep')">★ What a pass adds</button></div>`;
}

function crCardsFull(){
  const sp = (CR.feed && CR.feed.sp) || (CR.data && CR.data.season_play);
  return !!(sp && sp.cards_full);
}

function crFeedRow(l, n){
  const open = l.card != null ? ` onclick="crScorecard(${l.card})" title="Open the scorecard"` : '';
  // [A354] Without a pass the ▶ is still there, locked: pressing it says what a pass adds.
  const watch = l.card == null || l.watch != null ? ''
    : crCardsFull()
      ? ` <button class="cr-fr-watch" title="Watch it ball by ball" onclick="event.stopPropagation();crWatchCard(${l.card})">▶</button>`
      : !crHasPass()
        ? ` <button class="cr-fr-watch locked" title="Watch any match with a pass" onclick="event.stopPropagation();passPromo('career-watch')">▶</button>` : '';
  return `<li class="cr-fr ${l.result === 'W' ? 'won' : l.result === 'L' ? 'lost' : ''}${l.stage !== 'league' ? ' po' : ''}${open ? ' open' : ''}"${open}>
    <span class="cr-fr-n">${esc(crStageName(l.stage, n))}</span>
    <span class="cr-fr-res">${l.result}</span>
    <span class="cr-fr-opp">${crestImg(l.opp_crest, 'cr-fr-crest')}${esc(l.opp_short)}</span>
    <span class="cr-fr-you">${l.approach ? `<em class="cr-call${l.stop === 'make_or_break' ? ' mob' : ''}">${esc(l.approach)}</em> ` : ''}${crFigures(l)}${crVerdict(l)}${l.pom ? ' <em class="cr-pom" title="Player of the Match">PoM</em>' : ''}${l.challenge ? ' <em class="cr-chal" title="This match met your focus\'s challenge">✓ Challenge</em>' : ''}</span>
    <span class="cr-fr-score">${esc(l.score_for)} <i>v</i> ${esc(l.score_against)}${watch}</span>
  </li>`;
}

// A make-or-break's outcome, on the match that decided it [A205].
function crVerdict(l){
  if (!l.verdict) return '';
  return l.verdict === 'kept' ? ' <em class="cr-verdict kept">Kept your place</em>'
                              : ' <em class="cr-verdict dropped">Dropped</em>';
}

// Your last five matches and where they leave you among your kind this season [A205]: the
// same reading that decides a make-or-break.
function crForm(l){
  if (!l.form || !l.form.length) return '';
  const cls = {'In form': 'hot', 'Out of form': 'cold'}[l.form_word] || '';
  return `<div class="cr-form ${cls}"><span>Form</span><b>${esc(l.form_word || 'Settling in')}</b>
    <i>${l.form.map(esc).join(' · ')}</i></div>`;
}

function crFeedPanel(l){
  const pos = l.position != null ? `${crOrd(l.position)}` : '—';
  const cap = (label, who, n, you, unit) =>
    `<div class="cr-cap${you ? ' you' : ''}"><span>${label}</span><b>${esc(who || '—')}</b><i>${n} ${unit}</i></div>`;
  $('#crFeedPanel').innerHTML = `
    <div><span>Record</span><b>W ${l.wins} · L ${l.losses}</b></div>
    <div><span>Table</span><b>${pos}</b></div>
    <div><span>You</span><b>${crFigs(CR.data, l.season_runs, l.season_wickets).filter(Boolean)
      .join(' · ').replace(/<\/?b>/g, '')}</b></div>
    ${cap('Orange Cap', l.orange, crNum(l.orange_n), l.orange_you, 'runs')}
    ${cap('Purple Cap', l.purple, l.purple_n, l.purple_you, 'wkts')}
    ${crForm(l)}`;
}

// The feed survives between requests [A204]: a season can pause at a key moment, and the
// response to your call carries the season so far again. Only rows not yet shown are added.
function crSeasonYear(d){
  return d.season_play.complete ? d.seasons[d.seasons.length - 1].year : d.pending.year;
}

function crFeed(d){
  const sp = d.season_play, year = crSeasonYear(d);
  crFeedStop();
  const same = CR.feed && CR.feed.year === year && document.getElementById('crFeedList');
  if (same){
    Object.assign(CR.feed, {d, sp});
  } else {
    const club = d.season_play.complete ? d.seasons[d.seasons.length - 1].franchise
                                        : d.pending.offers[0].franchise;
    CR.feed = {d, sp, year, i: 0, timer: null, n: 0, watched: new Set()};
    $('#crStage').innerHTML = `
      <div class="cr-step cr-feed">
        <div class="over-line">${year} · ${esc(club).toUpperCase()}${d.pending && d.pending.squad ? ' · SQUAD PLAYER' : ''}</div>
        <div class="cr-feed-panel" id="crFeedPanel"></div>
        <ol class="cr-feed-list" id="crFeedList"></ol>
        <div class="foot-actions" id="crFeedAction" style="justify-content:center"></div>
      </div>`;
  }
  crFeedResume();
}

function crFeedStop(){
  if (CR.feed && CR.feed.timer){ clearTimeout(CR.feed.timer); CR.feed.timer = null; }
}

function crFeedAppend(){
  const f = CR.feed, idx = f.i, l = f.sp.feed[f.i++];
  if (l.stage === 'league') f.n += 1;
  // [A228] A match that made the papers carries its clipping under it.
  const clips = (f.sp.press || []).filter(c => c.match === idx);
  l.clipped = clips.length > 0;
  // [A230] What happened before this match, and what you did about it.
  const told = l.incident ? `<li class="cr-inc-li">${esc(l.incident)}</li>` : '';
  // [A247] A teammate pulled up mid-spell and you bowled his overs.
  const cover = l.cover ? `<li class="cr-inc-li cr-cover-li">${esc(l.cover)}</li>` : '';
  $('#crFeedList').insertAdjacentHTML('beforeend', told + crFeedRow(l, f.n) + cover + crFeedMilestones(l)
    + clips.map(c => `<li class="cr-np-li">${crClip(c, 'mini')}</li>`).join(''));
  crFeedPanel(l);
  return l;
}

function crFeedStep(){
  const f = CR.feed;
  if (!f) return;
  if (f.i >= f.sp.feed.length) return f.sp.complete ? crFeedEnd() : crPauseCard();
  const l = crFeedAppend();
  $('#crFeedList').lastElementChild.scrollIntoView({block: 'nearest'});
  if (l.watch != null && !f.watched.has(l.watch)){
    f.watched.add(l.watch);
    // Your own call: play it straight away. A playoff you sat out: offer it.
    if (l.approach) return crWatch(l.watch);
    $('#crFeedAction').innerHTML = `
      <button class="act lead" onclick="crWatch(${l.watch})">Watch the ${esc(l.stage)} v ${esc(l.opp_short)}</button>
      <button class="act" onclick="crFeedResume()">Skip it</button>`;
    return;
  }
  f.timer = setTimeout(crFeedStep, l.clipped ? CR_FEED_MS * 7
    : l.milestones && l.milestones.length ? CR_FEED_MS * 4 : CR_FEED_MS);
}

function crFeedResume(){
  $('#crFeedAction').innerHTML = `<button class="act" onclick="crFeedSkip()">Skip to the next decision</button>`;
  crFeedStep();
}

function crFeedSkip(){
  const f = CR.feed;
  if (!f) return;
  crFeedStop();
  while (f.i < f.sp.feed.length){
    const l = crFeedAppend();
    if (l.watch != null) f.watched.add(l.watch);
  }
  return f.sp.complete ? crFeedEnd() : crPauseCard();
}

function crPauseCard(){
  return CR.feed.d.pending.kind === 'incident' ? crIncidentCard() : crMomentCard();
}

// [A230] Something happened during the season, set off by the match just played: what do
// you do about it? Told in words; what it does, the season shows.
function crIncidentCard(){
  const e = CR.feed.d.pending.incident;
  $('#crFeedAction').innerHTML = `
    <div class="cr-moment inc">
      <div class="cr-moment-top"><div class="cr-inc-icon">${CR_INCIDENT_ICON[e.key] || '◆'}</div>
        <div><div class="over-line">DURING THE SEASON</div><b>${esc(e.title)}</b></div></div>
      <p class="cr-moment-stakes">${esc(e.text)}</p>
      <div class="cr-moment-label">What do you do?</div>
      <div class="cr-moment-opts">${e.options.map((o, i) => `
        <button class="cr-moment-opt" onclick="crAnswer(${i})">
          <b>${esc(o.label)}</b><span>${esc(o.hint)}</span></button>`).join('')}</div>
    </div>`;
  $('#crFeedAction').scrollIntoView({block: 'nearest', behavior: 'smooth'});
}

const CR_INCIDENT_ICON = {hamstring: '🩹', side_strain: '🩹', back: '🦴', press: '📰', row: '💢',
  collapse: '📉', death: '🎯', wedding: '💍', slump: '🌧'};

async function crAnswer(i){
  if (CR.busy) return;
  CR.busy = true;
  $('#crFeedAction').innerHTML = `<div class="cr-loading small"><div class="cr-ball"></div><b>The season goes on…</b></div>`;
  try {
    const d = await crPost('/api/career/move', {token: CR.data.token, move: `i${i}`});
    CR.data = d;
    if (d.season_play && d.season_play.complete) crCloudSave(d);   // [A313] the season it finished
    crHead(d, true);
    crTimeline(d, true);
    crFeed(d);
  } catch(e){
    slip(e.message || 'That did not go through. Try again.');
    crIncidentCard();
  } finally { CR.busy = false; }
}

// A key moment [A204]: the season has stopped, and this match is yours to call.
function crMomentCard(){
  const m = CR.feed.d.pending.moment, mob = m.kind === 'make_or_break';
  const head = mob ? 'MAKE OR BREAK' : `KEY MOMENT · ${esc(m.stage === 'league' ? 'League' : m.stage).toUpperCase()}`;
  $('#crFeedAction').innerHTML = `
    <div class="cr-moment${mob ? ' mob' : ''}">
      <div class="cr-moment-top">${crestImg(m.opp_crest, 'cr-moment-crest')}
        <div><div class="over-line">${head}</div>
          <b>v ${esc(m.opponent)}</b></div></div>
      <p class="cr-moment-stakes">${esc(m.stakes)}</p>
      ${CR.feed.d.pending.plan ? `<details class="cr-plan-moment"><summary>Change the bowling plan</summary>
        <div class="cr-plan">${(crPlanStart(CR.feed.d.pending.plan), crPlanRows(CR.feed.d.pending.plan))}</div></details>` : ''}
      <div class="cr-moment-label">How do you play it?</div>
      <div class="cr-moment-opts">${m.options.map((o, i) => `
        <button class="cr-moment-opt${i === 1 ? ' mid' : ''}" onclick="crCall(${i})">
          <b>${esc(o.label)}</b><span>${esc(o.hint)}</span></button>`).join('')}</div>
    </div>`;
  $('#crFeedAction').scrollIntoView({block: 'nearest', behavior: 'smooth'});
}

async function crCall(i){
  if (CR.busy) return;
  CR.busy = true;
  $('#crFeedAction').innerHTML = `<div class="cr-loading small"><div class="cr-ball"></div><b>Playing it…</b></div>`;
  try {
    const move = `m${i}` + (CR.planDirty ? 'p' + CR.plan.join('') : '');
    const d = await crPost('/api/career/move', {token: CR.data.token, move});
    CR.data = d;
    if (d.season_play && d.season_play.complete) crCloudSave(d);   // [A313] the season it finished
    crHead(d, true);
    crTimeline(d, true);
    crFeed(d);
  } catch(e){
    slip(e.message || 'That did not go through. Try again.');
    crMomentCard();
  } finally { CR.busy = false; }
}

function crFeedEnd(){
  const f = CR.feed;
  crFeedStop();
  // The solo season's own points table [A153], so a career's league reads like every other.
  MY_SIDE = {short: f.sp.your_short, name: f.sp.your_name, crest: f.sp.your_crest, kit: null};
  $('#crFeedAction').outerHTML = `
    <div class="cr-table-wrap"><div class="cr-label">The league table</div>
      ${standingsHtml(f.sp.table, {complete: true})}</div>
    <div class="foot-actions" style="justify-content:center">
      <button class="act lead" onclick="crAfterFeed()">See your season card</button>
    </div>`;
  CR.feed = null;
  CR.after = f.d;
}

function crAfterFeed(){
  const d = CR.after || CR.data;
  CR.after = null;
  crHead(d);
  crTimeline(d, false, true);
  crSeason(d, d.seasons[d.seasons.length - 1]);
  window.scrollTo({top: $('#crMain').offsetTop - 70, behavior: 'smooth'});
}

// A playoff match ball by ball: the two innings in turn, as the daily plays its match.
function crWatch(idx){
  const sp = CR.feed.sp, line = sp.feed.find(l => l.watch === idx);
  crPlayMatch(sp, sp.watch[idx], line ? line.card : null);
}

// [A313] Any of a pass holder's matches, from its scorecard (which keeps its over log).
function crWatchCard(i){
  const sp = (CR.feed && CR.feed.sp) || (CR.data && CR.data.season_play);
  const m = sp && sp.cards && sp.cards[i];
  if (!m || !m.home_innings || !(m.home_innings.over_log || []).length) return crScorecard(i);
  if (CR.feed) crFeedStop();
  crPlayMatch(sp, m, i);
}

function crPlayMatch(sp, m, card){
  CR.watchCard = card;
  MY_SIDE = {short: sp.your_short, name: sp.your_name, crest: sp.your_crest, kit: null};
  const side = (short, name, crest) => short === MY_SIDE.short ? {...MY_SIDE}
    : {short, name: name || short, crest: crest || null, kit: null};
  const home = side(m.home, m.home_name, m.home_crest), away = side(m.away, m.away_name, m.away_crest);
  const steps = [];
  if (m.home_innings) steps.push([m.home_innings, `${m.stage} · ${home.name} batting`, null, {bat: home, bowl: away}]);
  if (m.away_innings) steps.push([m.away_innings, `${m.stage} · ${away.name} batting`,
    m.home_innings ? {innings: m.home_innings, battingLabel: home.name} : null, {bat: away, bowl: home}]);
  $('#career').classList.add('hide');
  $('#reveal').classList.remove('hide');
  window.scrollTo(0, 0);
  let i = 0;
  (function next(){
    if (i >= steps.length) return crWatchDone();
    const [innings, label, prior, matchup] = steps[i++];
    startOverStepper(innings, label, next, prior, matchup);
  })();
}

function crSkipMatch(){
  clearOverTimer();
  OVER_STEP = null;
  crWatchDone();
}

function crWatchDone(){
  hideAllRevealScreens();
  $('#reveal').classList.add('hide');
  $('#career').classList.remove('hide');
  const list = $('#crFeedList');
  if (list && list.lastElementChild) list.lastElementChild.scrollIntoView({block: 'center'});
  // A watched match ends on its scorecard [A214], as it would on a broadcast; the season
  // waits behind it until it is closed.
  const card = CR.watchCard;
  CR.watchCard = null;
  if (!CR.feed){ if (card != null) crScorecard(card); return; }   // from the season card
  if (card == null) return crFeedResume();
  if (CR.feed.i < CR.feed.sp.feed.length)              // mid-feed; a pause card keeps its own
    $('#crFeedAction').innerHTML = `<button class="act" onclick="crFeedSkip()">Skip to the next decision</button>`;
  CR.feed.paused = true;
  crScorecard(card);
}

// [A214] Any of your matches, as the solo season's scorecard. Paused while it is open, so
// the season does not run on behind it.
function crScorecard(i){
  const sp = (CR.feed && CR.feed.sp) || (CR.data && CR.data.season_play);
  const r = sp && sp.cards && sp.cards[i];
  if (!r) return;
  MY_SIDE = {short: sp.your_short, name: sp.your_name, crest: sp.your_crest, kit: null};
  renderScorecard(r);
  if (CR.feed && CR.feed.timer){ crFeedStop(); CR.feed.paused = true; }
}

function crCloseScorecard(e){
  if (e && e.target !== e.currentTarget) return;     // a click inside the card keeps it open
  hideScorecard();
  if (CR.feed && CR.feed.paused){ CR.feed.paused = false; crFeedStep(); }
}

function crBadge(on, cls, text){ return on ? `<span class="cr-badge ${cls}">${text}</span>` : ''; }

function crBat(r){
  if (!r.balls && !r.runs) return '';
  const sr = Math.round(100 * r.runs / r.balls), avg = r.outs ? (r.runs / r.outs).toFixed(1) : '—';
  return `<div><b>${crNum(r.runs)}</b> runs<span>SR ${sr} · avg ${avg} · HS ${r.highest}${r.hundreds ? ` · ${r.hundreds}×100` : ''}${r.fifties ? ` · ${r.fifties}×50` : ''}</span></div>`;
}

function crBowl(r){
  if (!r.bowl_balls) return '';
  return `<div><b>${r.wickets}</b> wickets<span>econ ${(6 * r.bowl_runs / r.bowl_balls).toFixed(2)} · best ${r.best}</span></div>`;
}

function crSeason(d, r){
  const finish = r.champion ? 'Champions' : r.finalist ? 'Runners-up'
    : `${crOrd(r.position)} of ${r.teams}${r.playoffs ? ' · playoffs' : ''}`;
  const next = d.pending ? `<button class="act lead" onclick="crShow(CR.data, null)">${d.pending.kind === 'epilogue' ? 'What next?' : 'Next season'}</button>`
                         : `<button class="act lead" onclick="crEnd(CR.data)">See your career</button>`;
  // The bar above already shows next season's Rating; say so here, beside this season's.
  const last = r === d.seasons[d.seasons.length - 1];
  const nextR = last && d.pending && r.rating && d.rating !== r.rating
    ? `<em class="${d.rating > r.rating ? 'up' : 'down'}">→ ${d.rating} next season</em>` : '';
  const lines = ['pace', 'spin'].includes(r.role || d.role) ? crBowl(r) + crBat(r) : crBat(r) + crBowl(r);
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="cr-season${r.champion ? ' champ' : ''} ${crestClass(r.crest)}">
        ${r.champion ? `<div class="cr-ribbon">🏆 IPL champions ${r.year}</div>` : ''}
        <div class="cr-season-top">
          ${crestImg(r.crest, 'cr-season-crest')}
          <div><div class="over-line">${r.year} · ${esc(r.franchise).toUpperCase()}</div>
            <div class="cr-finish">${finish}</div></div>
          <div class="cr-cards">
            ${r.rating ? `<div class="cr-card rating ${crTier(r.rating)}"><b>${r.rating}</b><span>Rating</span>${nextR}</div>` : ''}
            <div class="cr-card${r.card >= 90 ? ' elite' : ''}"><b>${r.card}</b><span>Season grade</span></div>
          </div>
        </div>
        <div class="cr-badges">
          ${crBadge(!!r.role, r.trial ? '' : 'gold', r.trial ? `Trial · ${esc(r.role_label)}` : esc(r.role_label))}
          ${crBadge(r.national === 'debut', 'gold', `${esc(CR.data.country)} debut`)}
          ${crBadge(r.national === 'recalled', 'gold', `Recalled by ${esc(CR.data.country)}`)}
          ${crBadge(r.national === 'kept', '', `${esc(CR.data.country)} · ${r.caps_total} internationals`)}
          ${crBadge(r.national === 'dropped', 'dim', `Dropped by ${esc(CR.data.country)}`)}
          ${crBadge(r.orange_cap, 'orange', 'Orange Cap')}
          ${crBadge(r.purple_cap, 'purple', 'Purple Cap')}
          ${crBadge(r.captain, '', 'Captain')}
          ${crBadge(r.contract_year > 0, '', `Contract year ${r.contract_year} of 3`)}
          ${crBadge(r.squad, 'dim', 'Squad player')}
          ${crBadge(r.missed - (r.dropped || 0) > 0, 'dim', `Missed ${r.missed - (r.dropped || 0)} match${r.missed - (r.dropped || 0) === 1 ? '' : 'es'}`)}
          ${crBadge(r.dropped > 0, 'dim', `Dropped for ${r.dropped} match${r.dropped === 1 ? '' : 'es'}`)}
          ${crBadge(r.card !== r.form, 'dim', `Played to ${r.form}; your career moved the grade to ${r.card}`)}
          ${crBadge(!!r.mega, 'gold', esc(r.mega || ''))}
          ${(r.skills || []).filter(k => k.new).map(k => crBadge(true, 'gold', `New skill · ${esc(k.label)}`)).join('')}
          ${(r.combos || []).map(c => crBadge(true, 'gold', `★ ${esc(c)}`)).join('')}
        </div>
        ${r.skills && r.skills.length ? `<div class="cr-skills"><span class="cr-label">Skills this season</span>${crSeasonSkills(r)}</div>` : ''}
        ${crFocusResult(r)}
        <div class="cr-lines">
          <div><b>${r.matches}</b> matches<span>${esc(r.price)}${r.stayed ? ' · stayed' : ''}</span></div>
          ${lines}
        </div>
        ${r.notes && r.notes.length ? `<div class="cr-notes"><div class="cr-label">What happened</div>
          <div class="cr-note-list">${r.notes.map((t, i) => { const tone = (r.note_tones || [])[i] || '';
            return `<p class="cr-note ${tone}"><i>${tone === 'up' ? '▲' : tone === 'down' ? '▼' : '•'}</i>${esc(t)}</p>`; }).join('')}</div></div>` : ''}
        ${crPapers(r)}
        ${r.plan && r.plan.length ? `<div class="cr-msl cr-plan-card"><div class="cr-label">Your bowling plan</div>
          <div>${r.plan.map(esc).join(' · ')}</div></div>` : ''}
        ${r.highlights.length ? `<div class="cr-hl"><div class="cr-label">Highlights</div>
          ${r.highlights.map(h => `<div><span>${esc(h.stage === 'league' ? 'League' : h.stage)} v ${esc(h.opponent)}</span><b>${esc(h.text)}</b></div>`).join('')}</div>` : ''}
      </div>
      ${d.summary ? '' : crKeepTeaser()}
      ${!d.pending && d.summary ? `<p class="cr-warn">${d.summary.ending === 'released'
        ? 'Two poor seasons running, and no franchise came for you.' : 'That was the last season.'}</p>` : ''}
      <div class="foot-actions" style="justify-content:center">${next}${d.season_play && d.season_play.complete
        && d.season_play.analysis ? '<button class="act" id="crAnBtn" onclick="crAnalysis()">Season analysis</button>' : ''}</div>
      ${crMatchList(d)}
      <div class="an-wrap hide" id="crAnHost"></div>
    </div>`;
}

// Your matches of the season just played, each opening its scorecard [A214]. Only in the
// response that played it, as the feed is.
function crMatchList(d){
  const sp = d.season_play;
  if (!sp || !sp.complete || !sp.cards || !sp.cards.length) return '';
  let n = 0;
  // Every fixture is listed, dropped and missed ones included, so say how many you played:
  // the card above counts only those.
  const played = sp.feed.filter(l => l.played).length;
  const count = played === sp.feed.length ? `Your ${played} matches`
    : `Your ${sp.feed.length} fixtures · ${played} played`;
  return `<details class="cr-matches"><summary>${count} · tap one for its scorecard</summary>
    <ol class="cr-feed-list">${sp.feed.map(l => crFeedRow(l, l.stage === 'league' ? ++n : n)).join('')}</ol></details>`;
}

// The season's charts [A211], the draft season's own (analysis.js), drawn under the card. Only
// in the response that played the season, as its feed is: a reload goes to the card alone.
function crAnalysis(){
  const sp = CR.data && CR.data.season_play, host = document.getElementById('crAnHost');
  if (!sp || !sp.analysis || !host) return;
  host.classList.remove('hide');
  renderAnalysis(sp.analysis, host);
  document.getElementById('crAnBtn').remove();
  host.scrollIntoView({block: 'start', behavior: 'smooth'});
}

function crRank(n, what){
  if (n == null) return '';
  return n <= 25 ? `<div class="cr-rank"><b>${crOrd(n)}</b> all-time for ${what}</div>` : '';
}

function crEnd(d){
  const s = d.summary;
  if (!s) return;
  const bat = s.runs ? `<div><b>${crNum(s.runs)}</b> runs<span>SR ${s.strike_rate ?? '—'} · avg ${s.average ?? '—'} · HS ${s.highest}${s.hundreds ? ` · ${s.hundreds}×100` : ''}${s.fifties ? ` · ${s.fifties}×50` : ''}</span></div>` : '';
  const bowl = s.wickets ? `<div><b>${s.wickets}</b> wickets<span>econ ${s.economy ?? '—'} · avg ${s.bowling_average ?? '—'} · SR ${s.bowling_strike_rate ?? '—'}${s.best_bowling ? ` · best ${s.best_bowling}` : ''}</span></div>` : '';
  const ending = s.ending === 'retired' ? 'Retired' : s.ending === 'released' ? 'Released' : 'Played to 2026';
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="cr-final">
        <div class="over-line">THE CAREER OF</div>
        <h2 class="cr-final-name">${esc(d.name)}</h2>
        <div class="cr-final-sub">${(d.role_path && d.role_path.length ? d.role_path : [d.role_label]).map(esc).join(' → ')} · ${d.debut}–${d.debut + s.seasons - 1} · ${ending}</div>
        <div class="cr-final-crests">${d.seasons.filter((r, i, a) => a.findIndex(x => x.franchise === r.franchise) === i)
          .map(r => crestImg(r.crest, 'cr-final-crest')).join('')}</div>
        ${crRank(s.runs_rank, 'runs')}${crRank(s.wickets_rank, 'wickets')}
        <div class="cr-lines">
          <div><b>${s.matches}</b> matches<span>${s.seasons} seasons, ${s.regular_seasons} as a regular</span></div>
          ${crBowls(d) ? bowl + bat : bat + bowl}
          <div><b>${s.titles}</b> title${s.titles === 1 ? '' : 's'}<span>${s.finals} final${s.finals === 1 ? '' : 's'} · ${s.orange_caps} Orange, ${s.purple_caps} Purple Cap${s.orange_caps + s.purple_caps === 1 ? '' : 's'}</span></div>
          <div><b>${s.peak_rating || s.peak_card}</b> peak Rating<span>${s.peak_rating_year || s.peak_year} · best season grade ${s.peak_card} (${s.peak_year})</span></div>
          <div><b>${esc(s.earnings)}</b> earned<span>${s.franchises.length} franchise${s.franchises.length === 1 ? '' : 's'}</span></div>
          ${s.poms ? `<div><b>${s.poms}</b> Player of the Match<span>award${s.poms === 1 ? '' : 's'}</span></div>` : ''}
        </div>
        ${crHonours(s.honours)}
        ${s.mastered && s.mastered.length ? `<div class="cr-skills"><span class="cr-label">Mastered</span>${crMastered(s.mastered, '')}</div>` : ''}
        ${s.skills && s.skills.length ? `<div class="cr-skills"><span class="cr-label">Career skills</span>${crSkillList(s.skills)}</div>` : ''}
        ${crAmbitionList(d)}
        ${crStory(d)}
      </div>
      ${crEndPapers(d)}
      <div class="cr-keep" id="crKeep"></div>
      <div class="foot-actions" style="justify-content:center">
        ${crReelItems(d).length > 2 ? '<button class="act lead" onclick="crReel()">Play the reel</button>' : ''}
        <button class="act${crReelItems(d).length > 2 ? '' : ' lead'}" onclick="crShowCard()">Your career card</button>
        <button class="act" onclick="pzShare(CR.data.share, 'Career copied. No names in it.')">Share as text</button>
        <button class="act" onclick="crNew()">Start a new career</button>
      </div>
      ${crPassKnownMissing() ? `<div class="pass-teaser"><span><b>Make the next one a dynasty.</b> With a
        pass your careers join one club's history, and five are kept on your account.</span>
        <button class="act minor" onclick="passPromo('career-end')">★ What a pass adds</button></div>` : ''}
    </div>`;
  crKeep(d);
  // [A354] Unprompted, under every nudge rule: a finished career is the moment to ask.
  if (!crHasPass()) passNudge('career-end');
}

// --- the papers [A228] ------------------------------------------------------------------------
// Every clipping is plain text from the server (game.press), escaped here. Three sizes: the
// lead story of a season, a smaller one beside it, and a mini under a match in the feed.

function crClip(c, size){
  const paper = (CR.options && CR.options.paper) || 'The Fine Leg Gazette';
  const full = size !== 'mini';
  return `<article class="np np-${size}${c.tone ? ' np-' + c.tone : ''}"${full ? '' : ' onclick="this.classList.toggle(\'open\')"'}>
    <header class="np-mast"><span>${esc(paper)}</span><span>IPL ${c.year} · ${esc(c.section)}</span></header>
    ${c.crest && size === 'lead' ? `<div class="np-photo">${crestImg(c.crest, 'np-crest')}</div>` : ''}
    <h3 class="np-head">${esc(c.headline)}</h3>
    ${c.dek ? `<p class="np-dek">${esc(c.dek)}</p>` : ''}
    <div class="np-body"><p>${c.dateline ? `<b>${esc(c.dateline)}:</b> ` : '<b>From our correspondent.</b> '}${c.body.map(esc).join(' ')}</p>
      ${c.quote ? `<p class="np-quote">${esc(c.quote)}</p>` : ''}</div>
  </article>`;
}

// A season in the papers: the biggest story, the rest beside it, the league's real news and
// the season's milestones in brief.
function crPapers(r){
  const clips = r.press || [], league = r.league || [], brief = r.milestones || [];
  if (!clips.length && !league.length && !brief.length) return '';
  return `<div class="cr-papers"><div class="cr-label">In the papers</div>
    ${clips.length ? crClip(clips[0], 'lead') : ''}
    ${clips.length > 1 ? `<div class="np-grid">${clips.slice(1).map(c => crClip(c, 'small')).join('')}</div>` : ''}
    <div class="np-cols">
      ${league.length ? `<aside class="np-side"><b>Around the league</b>${league.map(t => `<p>${esc(t)}</p>`).join('')}</aside>` : ''}
      ${brief.length ? `<aside class="np-side"><b>In brief</b>${brief.map(t => `<p>${esc(t)}</p>`).join('')}</aside>` : ''}
    </div></div>`;
}

// The career is over: where does the player go? [A228] One choice, for the last clipping.
function crEpilogue(d){
  const p = d.pending;
  $('#crStage').innerHTML = `
    <div class="cr-step">
      <div class="over-line">${p.year} · THE END OF THE ROAD</div>
      <div class="cr-event">
        <div class="cr-event-icon">📰</div>
        <h2 class="cr-h">Where are you now?</h2>
        <p>The last season is behind you. Years from now, the papers come looking. What do they find?</p>
        <div class="cr-event-opts">${p.epilogue.map((t, i) =>
          `<button class="cr-opt${i ? '' : ' lead'}" onclick="crMove('w${i}')"><b>${esc(t)}</b></button>`).join('')}</div>
      </div>
    </div>`;
}

function crAmbitionList(d){
  if (!d.ambitions || !d.ambitions.length) return '';
  const done = d.ambitions.filter(a => a.state === 'done').length;
  return `<div class="cr-msl cr-amb-list"><div class="cr-label">Ambitions · ${done} of ${d.ambitions.length}</div>
    ${d.ambitions.map(a => `<div class="cr-amb ${a.state}">${a.state === 'done' ? '✓' : a.state === 'broken' ? '✕' : '○'}
      ${esc(a.label)}${a.year ? `<span>${a.state === 'done' ? 'done' : 'gone'} ${a.year}</span>` : ''}</div>`).join('')}</div>`;
}

// The end of a career in the papers, and every clipping it ever made, folded away by year.
function crEndPapers(d){
  const s = d.summary, all = d.seasons.flatMap(r => r.press || []);
  return `<div class="cr-papers">
    ${s.farewell ? crClip(s.farewell, 'lead') : ''}
    ${s.epilogue ? crClip(s.epilogue, 'small') : ''}
    ${all.length ? `<details class="cr-cuttings"><summary>Press cuttings · ${all.length}</summary>
      <div class="np-grid">${all.map(c => crClip(c, 'small')).join('')}</div></details>` : ''}
  </div>`;
}

// --- the reel: a career in its headlines, one season at a time ------------------------------

function crReelItems(d){
  if (!d || !d.summary) return [];
  const items = d.seasons.filter(r => r.press && r.press.length).map(r => r.press[0]);
  if (d.summary.farewell) items.push(d.summary.farewell);
  if (d.summary.epilogue) items.push(d.summary.epilogue);
  return items;
}

const CR_REEL_MS = 4200;

function crReel(){
  const items = crReelItems(CR.data);
  if (!items.length) return;
  let box = document.getElementById('crReel');
  if (!box){
    box = document.createElement('div');
    box.id = 'crReel';
    box.className = 'cr-reel';
    document.body.appendChild(box);
  }
  CR.reel = {items, i: 0, timer: null};
  box.classList.remove('hide');
  crReelShow();
}

function crReelShow(){
  const r = CR.reel, box = document.getElementById('crReel');
  if (!r || !box) return;
  clearTimeout(r.timer);
  if (r.i >= r.items.length) return crReelClose();
  const c = r.items[r.i];
  box.innerHTML = `
    <div class="cr-reel-year">${c.year}</div>
    <div class="cr-reel-clip" onclick="crReelNext()">${crClip(c, 'lead')}</div>
    <div class="cr-reel-bar"><i style="animation-duration:${CR_REEL_MS}ms"></i></div>
    <div class="cr-reel-foot"><span>${r.i + 1} / ${r.items.length}</span>
      <button class="act" onclick="crReelNext()">Next</button>
      <button class="act" onclick="crReelClose()">Close</button></div>`;
  r.timer = setTimeout(crReelNext, CR_REEL_MS);
}

function crReelNext(){ if (CR.reel){ CR.reel.i += 1; crReelShow(); } }

function crReelClose(){
  if (CR.reel) clearTimeout(CR.reel.timer);
  CR.reel = null;
  const box = document.getElementById('crReel');
  if (box) box.classList.add('hide');
}
document.addEventListener('keydown', e => {
  if (!CR.reel) return;
  if (e.key === 'Escape') crReelClose();
  else if (e.key === 'ArrowRight' || e.key === ' ') { e.preventDefault(); crReelNext(); }
});

// [A278] The career's skills, each with the seasons it was shown.
function crSkillList(list){
  return `<span class="skills">${list.map(k => `<span class="sk t${k.tier}" title="${esc(SKILL_TIER[k.tier] + ' skill: ' + k.blurb)}">${esc(k.label)}${k.seasons > 1 ? ` <i>×${k.seasons}</i>` : ''}</span>`).join('')}</span>`;
}

// The career's milestones and injuries as one timeline, a row per year with that season's
// club [A219]. Coloured by the milestone's own kind, which the server sends (`key`), so a
// title, a cap or an injury is told apart without reading its words.
const CR_STORY_CLS = {title: 'gold', orange_cap: 'orange', purple_cap: 'purple', elite: 'elite',
                      captain: 'capt'};
function crStory(d){
  const s = d.summary, byYear = new Map();
  const add = (y, cls, text) => { if (!byYear.has(y)) byYear.set(y, []); byYear.get(y).push({cls, text}); };
  (s.milestones || []).forEach(m => add(m.year, CR_STORY_CLS[m.key] || '', m.text));
  (d.injuries || []).forEach(t => { const i = t.indexOf(' · '); add(Number(t.slice(0, i)), 'inj', t.slice(i + 3)); });
  if (!byYear.size) return '';
  const years = [...byYear.keys()].sort((a, b) => a - b);
  return `<div class="cr-story"><div class="cr-label">The story</div><ol>${years.map(y => {
    const season = d.seasons.find(r => r.year === y);
    return `<li class="${season && season.champion ? 'champ' : ''}">
      <div class="cr-story-when"><b>${y}</b>${season ? crestImg(season.crest, 'cr-story-crest') : ''}</div>
      <div class="cr-story-what">${byYear.get(y).map(e =>
        `<span class="cr-story-chip ${e.cls}">${e.cls === 'inj' ? '✚ ' : e.cls === 'gold' ? '🏆 ' : ''}${esc(e.text)}</span>`).join('')}</div>
    </li>`; }).join('')}</ol></div>`;
}

// --- the career card as an image [A219] ------------------------------------------------------
// Drawn on a canvas in the journey card's own language (reveal.js's helpers), 1080 x 1350 so
// it fits a phone screen and a chat preview. Your name, your clubs and your numbers; never
// the real players the two spins were drawn from (A199's share line keeps them back too).

// A career's rates [A220], as two short lines each: a batter's strike rate and average, then
// his best score and hundreds and fifties; a bowler's economy and average, then his strike
// rate and best figures. A discipline never practised says so rather than printing noughts.
function crBatRates(s){
  if (!s.runs && s.strike_rate == null) return ['DID NOT BAT', ''];
  const tons = [s.hundreds ? `${s.hundreds}×100` : null, s.fifties ? `${s.fifties}×50` : null].filter(Boolean);
  return [`SR ${s.strike_rate ?? '–'} · AVG ${s.average ?? '–'}`, [`HS ${s.highest}`, ...tons].join(' · ')];
}
function crBowlRates(s){
  if (s.economy == null) return ['DID NOT BOWL', ''];
  return [`ECON ${s.economy.toFixed(2)} · AVG ${s.bowling_average ?? '–'}`,
          [s.bowling_strike_rate != null ? `SR ${s.bowling_strike_rate}` : null,
           s.best_bowling ? `BB ${s.best_bowling}` : null].filter(Boolean).join(' · ')];
}

function crShowCard(){
  const d = CR.data;
  if (!d || !d.summary) return;
  $('#crCardOverlay').classList.remove('hide');
  crDrawCard(d).catch(() => slip('Could not draw the card.'));
}

function crHideCard(e){
  if (e && e.target !== e.currentTarget) return;
  $('#crCardOverlay').classList.add('hide');
}

async function crShareCard(){
  const canvas = $('#crCanvas');
  const blob = await new Promise(r => canvas.toBlob(r, 'image/png'));
  const file = blob && new File([blob], 'career-card.png', {type: 'image/png'});
  if (file && navigator.canShare && navigator.canShare({files: [file]})){
    try { await navigator.share({files: [file], text: CR.data.share}); return; }
    catch(e){ if (e && e.name === 'AbortError') return; }
  }
  $('#crCardDownload').click();
}

// The club a career is most remembered at: the crest it wore for the most seasons.
function crMainClub(seasons){
  const n = new Map();
  seasons.forEach(r => n.set(r.crest, (n.get(r.crest) || 0) + 1));
  let best = null, top = 0;
  for (const [crest, c] of n) if (c > top){ best = crest; top = c; }
  return seasons.find(r => r.crest === best) || seasons[0];
}

async function crDrawCard(d){
  if (document.fonts && document.fonts.load){
    await Promise.all([`400 80px ${CARD_DISPLAY}`, `700 30px ${CARD_BODY}`, `700 24px ${CARD_FIGS}`]
      .map(f => document.fonts.load(f).catch(() => null)));
  }
  const s = d.summary, seasons = d.seasons;
  const clubs = [];
  seasons.forEach(r => { const c = clubs.find(x => x.crest === r.crest && x.franchise === r.franchise);
    if (c) c.last = r.year; else clubs.push({crest: r.crest, franchise: r.franchise, first: r.year, last: r.year}); });
  const main = crMainClub(seasons);
  const [mainImg] = await loadImages([main && main.crest]);
  const clubImgs = await loadImages(clubs.map(c => c.crest));
  const yearImgs = await loadImages(seasons.map(r => r.crest));
  const canvas = $('#crCanvas'), ctx = canvas.getContext('2d');
  const gold = themeColor('gold'), gold2 = themeColor('gold-2'), ink = themeColor('ink'),
        ink2 = themeColor('ink-2'), ink3 = themeColor('ink-3'), mint = themeColor('mint'),
        line = themeColor('line'), lineStrong = themeColor('line-strong'), bg = themeColor('bg'),
        bg2 = themeColor('bg-2'), capOrange = themeColor('cap-orange'), capPurple = themeColor('cap-purple');
  const col = sideColours({crest: main && main.crest});
  const W = 1080, H = 1350, M = 60, inner = W - 2 * M, HEAD_H = 400;
  canvas.width = W; canvas.height = H;

  const bgGrad = ctx.createLinearGradient(0, 0, 0, H);
  bgGrad.addColorStop(0, bg2); bgGrad.addColorStop(1, bg);
  ctx.fillStyle = bgGrad; ctx.fillRect(0, 0, W, H);

  // --- the header, in the main club's colours ---------------------------------------------
  ctx.save();
  const hg = ctx.createLinearGradient(0, 0, W, HEAD_H);
  hg.addColorStop(0, col.deep); hg.addColorStop(1, bg2);
  ctx.fillStyle = hg; ctx.fillRect(0, 0, W, HEAD_H);
  ctx.globalAlpha = .14; ctx.fillStyle = col.team;
  for (let i = -2; i < 9; i++){
    ctx.beginPath();
    ctx.moveTo(560 + i * 90, 0); ctx.lineTo(620 + i * 90, 0);
    ctx.lineTo(500 + i * 90, HEAD_H); ctx.lineTo(440 + i * 90, HEAD_H); ctx.fill();
  }
  ctx.globalAlpha = 1;
  if (mainImg){ ctx.globalAlpha = .18; drawImageFit(ctx, mainImg, W - M - 300, 40, 300); ctx.globalAlpha = 1; }
  const fade = ctx.createLinearGradient(0, HEAD_H - 120, 0, HEAD_H);
  fade.addColorStop(0, 'rgba(0,0,0,0)'); fade.addColorStop(1, bg2);
  ctx.fillStyle = fade; ctx.fillRect(0, HEAD_H - 120, W, 120);
  ctx.restore();
  ctx.fillStyle = col.team; ctx.fillRect(0, 0, W, 10);

  // the peak Rating, as the player card's badge
  const peak = s.peak_rating || s.peak_card, bx = M, by = 92, bw = 190, bh = 210;
  const tier = crTier(peak);
  ctx.beginPath(); ctx.roundRect(bx, by, bw, bh, 26);
  if (tier === 'elite'){
    const eg = ctx.createLinearGradient(bx, by, bx + bw, by + bh);
    eg.addColorStop(0, '#ffd77a'); eg.addColorStop(1, gold);
    ctx.fillStyle = eg; ctx.fill();
  } else { ctx.fillStyle = 'rgba(255,255,255,.04)'; ctx.fill(); }
  ctx.lineWidth = 5; ctx.strokeStyle = tier === 'base' ? lineStrong : tier === 'good' ? mint : gold; ctx.stroke();
  ctx.textAlign = 'center';
  ctx.fillStyle = tier === 'elite' ? '#1a1204' : tier === 'star' ? gold2 : ink;
  ctx.font = `400 116px ${CARD_DISPLAY}`;
  ctx.fillText(String(peak), bx + bw / 2, by + 140);
  ctx.font = `700 18px ${CARD_FIGS}`;
  ctx.fillStyle = tier === 'elite' ? '#3a2a06' : ink3;
  ctx.fillText('PEAK RATING', bx + bw / 2, by + 182);

  const tx = bx + bw + 40, tw = W - M - tx;
  const ending = s.ending === 'retired' ? 'RETIRED' : s.ending === 'released' ? 'RELEASED' : 'PLAYED TO 2026';
  ctx.textAlign = 'left';
  ctx.fillStyle = col.ink; ctx.font = `700 22px ${CARD_FIGS}`;
  const path = (d.role_path && d.role_path.length ? d.role_path : [d.role_label]).map(x => x.split(' from ')[0]);
  const hon = s.honours || {};                 // [A286] the papers' name, above it all
  if (hon.nickname){
    ctx.fillStyle = gold2; ctx.font = `italic 400 30px ${CARD_DISPLAY}`;
    ctx.fillText(fitText(ctx, `“${hon.nickname}”`, tw, 400, 30, CARD_DISPLAY, 18), tx, 92);
    ctx.fillStyle = col.ink; ctx.font = `700 22px ${CARD_FIGS}`;
  }
  ctx.fillText(fitText(ctx, `BUILD A CAREER · ${path.join(' → ').toUpperCase()}`, tw, 700, 22, CARD_FIGS, 14), tx, 128);
  ctx.fillStyle = ink;
  ctx.fillText(fitText(ctx, d.name.toUpperCase(), tw, 400, 88, CARD_DISPLAY, 40), tx, 214);
  ctx.fillStyle = ink2; ctx.font = `600 24px ${CARD_FIGS}`;
  ctx.fillText(fitText(ctx, `${d.debut}–${d.debut + s.seasons - 1} · ${s.seasons} SEASONS · ${ending}`, tw, 600, 24, CARD_FIGS, 16), tx, 262);
  const ranks = [s.runs_rank && s.runs_rank <= 25 ? `${cardOrdinal(s.runs_rank)} ALL-TIME FOR RUNS` : null,
                 s.wickets_rank && s.wickets_rank <= 25 ? `${cardOrdinal(s.wickets_rank)} ALL-TIME FOR WICKETS` : null].filter(Boolean);
  if (ranks.length){
    ctx.fillStyle = gold2; ctx.font = `400 34px ${CARD_DISPLAY}`;
    ctx.fillText(fitText(ctx, ranks.join(' · '), tw, 400, 34, CARD_DISPLAY, 20), tx, 312);
  }
  // [A278] the career's signature skills, highest tier first
  const skills = (s.skills || []).slice(0, 3).map(k => k.label.toUpperCase());
  if (skills.length){
    ctx.fillStyle = mint; ctx.font = `700 22px ${CARD_FIGS}`;
    ctx.fillText(fitText(ctx, skills.join(' · '), tw, 700, 22, CARD_FIGS, 14), tx, ranks.length ? 352 : 312);
  }

  // --- four tiles, your own discipline first, each with its rates under it [A220] ----------
  let y = HEAD_H + 10;
  const bat = [crNum(s.runs), 'RUNS', ...crBatRates(s)], bowl = [String(s.wickets), 'WICKETS', ...crBowlRates(s)];
  const tiles = [...(crBowls(d) ? [bowl, bat] : [bat, bowl]),
    [String(s.matches), 'MATCHES', `${s.regular_seasons} OF ${s.seasons} SEASONS`, 'AS A REGULAR'],
    [String(s.titles), s.titles === 1 ? 'TITLE' : 'TITLES', s.finals ? `${s.finals} FINAL${s.finals === 1 ? '' : 'S'}` : 'NO FINALS', '']];
  const TILE_H = 214, tg = 18, tw4 = (inner - tg * 3) / 4;
  tiles.forEach(([val, label, rate1, rate2], i) => {
    const x = M + i * (tw4 + tg);
    ctx.fillStyle = 'rgba(255,255,255,.035)';
    ctx.beginPath(); ctx.roundRect(x, y, tw4, TILE_H, 14); ctx.fill();
    ctx.strokeStyle = line; ctx.lineWidth = 1; ctx.stroke();
    ctx.fillStyle = col.team; ctx.fillRect(x + 22, y + 22, 34, 4);
    ctx.fillStyle = label.startsWith('TITLE') && s.titles ? gold2 : ink;
    ctx.fillText(fitText(ctx, val, tw4 - 44, 400, 66, CARD_DISPLAY, 30), x + 22, y + 106);
    ctx.fillStyle = ink3; ctx.font = `700 17px ${CARD_FIGS}`;
    ctx.fillText(label, x + 22, y + 138);
    ctx.fillStyle = ink2;
    [rate1, rate2].forEach((t, k) => { if (t) ctx.fillText(fitText(ctx, t, tw4 - 44, 600, 17, CARD_FIGS, 11), x + 22, y + 170 + 24 * k); });
  });

  // --- honours, one line --------------------------------------------------------------------
  y += TILE_H + 56;
  const honours = [];
  if (s.orange_caps) honours.push([`ORANGE CAP ×${s.orange_caps}`, capOrange]);
  if (s.purple_caps) honours.push([`PURPLE CAP ×${s.purple_caps}`, capPurple]);
  honours.push([`${s.earnings.replace('₹', '₹ ')} EARNED`, mint]);
  ctx.font = `700 22px ${CARD_FIGS}`;
  let hx = M;
  honours.forEach(([text, c]) => {
    const w = ctx.measureText(text).width + 36;
    ctx.strokeStyle = c; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.roundRect(hx, y - 30, w, 44, 22); ctx.stroke();
    ctx.fillStyle = c; ctx.fillText(text, hx + 18, y);
    hx += w + 14;
  });

  // --- the career path: a bar per season, its crest and year under it ------------------------
  y += 70;
  ctx.fillStyle = ink; ctx.font = `400 36px ${CARD_DISPLAY}`;
  ctx.fillText('THE CAREER PATH', M, y);
  ctx.textAlign = 'right'; ctx.fillStyle = ink3; ctx.font = `700 16px ${CARD_FIGS}`;
  ctx.fillText('RATING EACH SEASON · 🏆 A TITLE', W - M, y);
  ctx.textAlign = 'left';
  const plotTop = y + 30, plotH = 196, n = seasons.length;
  const slot = inner / Math.max(n, 8), barW = Math.min(46, slot * .62);
  const yOf = v => plotTop + plotH - plotH * Math.max(0, Math.min(1, (v - 55) / (99 - 55)));
  [70, 80, 90].forEach(g => {
    ctx.strokeStyle = 'rgba(255,255,255,.08)'; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(M, yOf(g)); ctx.lineTo(W - M, yOf(g)); ctx.stroke();
  });
  seasons.forEach((r, i) => {
    const rt = r.rating || r.card, cx = M + slot * i + slot / 2, top = yOf(rt);
    const t = crTier(rt);
    ctx.fillStyle = t === 'elite' ? gold : t === 'star' ? 'rgba(245,184,61,.75)' : t === 'good' ? 'rgba(52,211,153,.6)' : 'rgba(52,211,153,.32)';
    ctx.globalAlpha = r.squad ? .45 : 1;
    ctx.beginPath(); ctx.roundRect(cx - barW / 2, top, barW, plotTop + plotH - top, [8, 8, 2, 2]); ctx.fill();
    ctx.globalAlpha = 1;
    ctx.textAlign = 'center';
    ctx.fillStyle = t === 'elite' || t === 'star' ? '#1a1204' : '#04150d';
    if (plotTop + plotH - top > 34){ ctx.font = `700 ${barW > 36 ? 18 : 14}px ${CARD_FIGS}`; ctx.fillText(String(rt), cx, top + 24); }
    if (r.champion){ ctx.font = `400 24px ${CARD_BODY}`; ctx.fillText('🏆', cx, top - 8); }
    if (yearImgs[i]) drawImageFit(ctx, yearImgs[i], cx - 16, plotTop + plotH + 10, 32);
    ctx.fillStyle = r.champion ? gold2 : ink3; ctx.font = `700 16px ${CARD_FIGS}`;
    ctx.fillText(String(r.year).slice(2), cx, plotTop + plotH + 66);
  });
  ctx.textAlign = 'left';

  // --- the clubs ------------------------------------------------------------------------------
  y = plotTop + plotH + 100;
  // Three to a row, two rows: up to six, and a longer list keeps five and says how many
  // more rather than dropping them.
  const shown = clubs.length > 6 ? clubs.slice(0, 5) : clubs;
  const cw = inner / 3, rowH = 74;
  if (clubs.length > 6){
    ctx.fillStyle = ink2; ctx.font = `400 30px ${CARD_DISPLAY}`;
    ctx.fillText(`+${clubs.length - 5} MORE`, M + 2 * cw, y + rowH + 38);
  }
  shown.forEach((c, i) => {
    const x = M + (i % 3) * cw, y0 = y + Math.floor(i / 3) * rowH;
    if (clubImgs[i]) drawImageFit(ctx, clubImgs[i], x, y0, 54);
    ctx.fillStyle = ink; ctx.font = `700 21px ${CARD_BODY}`;
    ctx.fillText(fitText(ctx, c.franchise, cw - 80, 700, 21, CARD_BODY, 14), x + 66, y0 + 24);
    ctx.fillStyle = ink3; ctx.font = `600 16px ${CARD_FIGS}`;
    ctx.fillText(c.first === c.last ? String(c.first) : `${c.first}–${String(c.last).slice(2)}`, x + 66, y0 + 48);
  });

  // --- footer and rim --------------------------------------------------------------------------
  const fy = H - 46;
  ctx.strokeStyle = lineStrong; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(M, fy - 40); ctx.lineTo(W - M, fy - 40); ctx.stroke();
  ctx.fillStyle = ink; ctx.font = `400 30px ${CARD_DISPLAY}`;
  ctx.fillText('FINE LEG', M, fy);
  const lw = ctx.measureText('FINE LEG ').width;
  ctx.fillStyle = gold; ctx.fillText('XI', M + lw, fy);
  ctx.textAlign = 'right'; ctx.fillStyle = ink3; ctx.font = `700 18px ${CARD_FIGS}`;
  ctx.fillText('BUILD A CAREER', W - M, fy - 4);
  ctx.textAlign = 'left';
  ctx.strokeStyle = col.team; ctx.lineWidth = 6; ctx.strokeRect(3, 3, W - 6, H - 6);

  // [A286] the card's finish, set by everything the career won: a frame round the whole card
  const FRAME = {bronze: '#b0763f', silver: '#c4ccd6', gold: '#d4a73a', platinum: '#bfe6ff'};
  const fin = (hon.finish || 'Standard').toLowerCase();
  if (FRAME[fin]){
    ctx.save(); ctx.lineWidth = 14; ctx.strokeStyle = FRAME[fin];
    ctx.strokeRect(7, 7, W - 14, H - 14);
    ctx.fillStyle = FRAME[fin]; ctx.font = `700 18px ${CARD_FIGS}`; ctx.textAlign = 'right';
    ctx.fillText(`${fin.toUpperCase()} FINISH`, W - M, 40);
    ctx.restore();
  }
  // [A314] A pass holder's card is the Pass edition: a foil sweep across the header and
  // gold corner brackets, inside the earned finish frame and never in place of it -- the
  // finish says what the career won, this only says who printed it.
  if (typeof ME !== 'undefined' && ME && ME.premium) crPassEdition(ctx, W, H, HEAD_H, M, gold, gold2);
  $('#crCardDownload').href = canvas.toDataURL('image/png');
}

function crPassEdition(ctx, W, H, HEAD_H, M, gold, gold2){
  ctx.save();
  const foil = ctx.createLinearGradient(0, 0, W, HEAD_H);
  foil.addColorStop(0, 'rgba(255,255,255,0)');
  foil.addColorStop(.42, 'rgba(255,240,200,0)');
  foil.addColorStop(.5, 'rgba(255,240,200,.16)');
  foil.addColorStop(.58, 'rgba(180,230,255,.10)');
  foil.addColorStop(.7, 'rgba(255,255,255,0)');
  ctx.fillStyle = foil; ctx.fillRect(0, 10, W, HEAD_H - 10);
  const inset = 30, len = 70;
  ctx.strokeStyle = gold; ctx.lineWidth = 4; ctx.lineCap = 'round';
  [[inset, inset, 1, 1], [W - inset, inset, -1, 1], [inset, H - inset, 1, -1],
   [W - inset, H - inset, -1, -1]].forEach(([x, y, dx, dy]) => {
    ctx.beginPath(); ctx.moveTo(x, y + dy * len); ctx.lineTo(x, y); ctx.lineTo(x + dx * len, y);
    ctx.stroke();
    ctx.beginPath(); ctx.arc(x + dx * 10, y + dy * 10, 3, 0, Math.PI * 2);
    ctx.fillStyle = gold2; ctx.fill();
  });
  ctx.fillStyle = gold; ctx.font = `700 16px ${CARD_FIGS}`; ctx.textAlign = 'center';
  ctx.fillText('★ PASS EDITION', W / 2, H - 50);
  ctx.restore();
}

// A finished career goes into the Hall of Fame on your profile [A210]: saved for a signed-in
// player as soon as it ends (saving one twice is a no-op), or offered to somebody signed out.
async function crKeep(d){
  const box = document.getElementById('crKeep');
  if (!box) return;
  try { await CR.me; } catch(e){}
  if (!ME || !ME.account_id){
    box.innerHTML = `<span>Sign in to keep this career in your Hall of Fame.</span>
      <button class="act" onclick="openAuthModal('login')">Sign in</button>`;
    return;
  }
  box.innerHTML = '<span>Saving to your Hall of Fame…</span>';
  try {
    const r = await api('/api/career/save', {method: 'POST', headers: CR_JSON, retry: true,
                                             body: JSON.stringify({token: d.token})});
    box.innerHTML = `<span>★ In your Hall of Fame · ${r.careers} career${r.careers === 1 ? '' : 's'}</span>
      <a class="act" href="/hall">See them</a>`;
  } catch(e){
    box.innerHTML = `<span>Could not save it just now.</span>
      <button class="act" onclick="crKeep(CR.data)">Try again</button>`;
  }
}
document.addEventListener('signedin', () => { if (CR.data && CR.data.summary) crKeep(CR.data); });

// --- careers kept on the account [A313] ---------------------------------------------------
// A pass holder may keep up to five careers on their account and open any of them on any
// device. The career this browser holds remembers which slot it lives in (`slot` in its
// store); the page saves it there once a season is played, never per click, because the
// database's monthly transfer is small (A173). The server checks the pass and the token's
// signature on every save; listing, opening and deleting need only the account, so a pass
// that has ended never locks anybody out of careers they kept.
async function crSlotsLoad(){
  try { await CR.me; } catch(e){}
  if (typeof ME === 'undefined' || !ME || !ME.account_id){ CR.slots = null; return crSlotsDraw(); }
  try { CR.slots = await api('/api/career/slots'); }
  catch(e){ CR.slots = null; }
  try { CR.dyn = await api('/api/career/dynasty'); }
  catch(e){ CR.dyn = null; }
  crSlotsDraw();
}

function crSlotsDraw(){
  const box = document.getElementById('crSlots');
  if (!box) return;
  const S = CR.slots;
  // Nobody without a pass and without kept careers sees the box at all.
  const D = CR.dyn;
  if (!S || (!S.premium && !S.slots.length && !(D && D.club))){ box.classList.add('hide'); return; }
  box.classList.remove('hide');
  const creating = !CR.data;
  const mine = crStore().slot || null;
  const filled = {};
  S.slots.forEach(r => { filled[r.slot] = r; });
  const rows = [];
  for (let n = 1; n <= S.max; n++){
    const r = filled[n];
    if (!r){ rows.push(`<li class="cr-saved-row empty"><b>${n}</b><span>Empty</span></li>`); continue; }
    const here = mine === n && CR.data;
    const meta = `${esc(r.role)} · ${r.finished ? 'Retired' : r.year} · ${r.seasons} season${r.seasons === 1 ? '' : 's'}`
      + (r.rating ? ` · peak Rating ${r.rating}` : '');
    rows.push(`<li class="cr-saved-row${here ? ' here' : ''}"><b>${n}</b>
      <span class="cr-saved-who"><strong>${esc(r.name)}</strong><em>${meta}</em></span>
      ${here ? '<span class="cr-saved-tag">Playing</span>'
             : `<button class="act minor" onclick="crSlotOpen(${n})">Open</button>`}
      <button class="act minor cr-saved-del" onclick="crSlotDelete(${n})" title="Delete this career">✕</button></li>`);
  }
  // Which slot a new career goes into, or keep the current one in a slot it is not in yet.
  const free = [];
  for (let n = 1; n <= S.max; n++) if (!filled[n]) free.push(n);
  const opts = [];
  if (S.premium){
    for (let n = 1; n <= S.max; n++)
      opts.push(`<option value="${n}">${filled[n] ? `Replace slot ${n} (${esc(filled[n].name)})` : `Slot ${n}`}</option>`);
  }
  const pick = sel => `<select id="crSlotInto">${sel}<option value="0">Don't keep it</option>${opts.join('')}</select>`;
  let action = '';
  if (S.premium && creating){
    const first = free.length ? free[0] : 0;
    action = `<div class="cr-saved-into">Keep the new career in
      ${pick('').replace(`value="${first}">`, `value="${first}" selected>`)}</div>`;
  } else if (S.premium && !mine && CR.data){
    action = `<div class="cr-saved-into">This career is only in this browser.
      ${pick('')} <button class="act minor lead" onclick="crSlotKeep()">Keep it</button></div>`;
  } else if (!S.premium){
    action = `<div class="cr-saved-into">Your pass has ended: you can still open or delete these.</div>`;
  }
  box.open = creating;
  const dynNote = D && D.club ? ` · ${esc(D.club)} dynasty` : '';
  box.innerHTML = `<summary>Your careers · ${S.slots.length} of ${S.max} kept${
      mine && CR.data ? ` · this one is in slot ${mine}` : ''}${dynNote}</summary>
    <ol class="cr-saved-list">${rows.join('')}</ol>${action}${crDynHtml(creating)}`;
}

async function crCloudSave(d){
  const slot = crStore().slot;
  if (!slot || !d || !crTokenOk(d.token) || !CR.slots || !CR.slots.premium) return;
  try {
    const r = await api(`/api/career/slots/${slot}`, {method: 'POST', headers: CR_JSON, retry: true,
                                                      body: JSON.stringify({token: d.token})});
    if (r.joined_dynasty){
      // [A307] finished, so it joined the dynasty and left its slot
      crSave({slot: null});
      slip(`${d.name} joins your ${CR.dyn && CR.dyn.club ? CR.dyn.club : ''} dynasty. Slot ${slot} is free again.`);
      return crSlotsLoad();
    }
    CR.slots.slots = CR.slots.slots.filter(x => x.slot !== slot).concat([r]).sort((a, b) => a.slot - b.slot);
    crSlotsDraw();
  } catch(e){ slip('Could not keep this career on your account just now. It is still in this browser.'); }
}

async function crSlotKeep(){
  const n = Number(($('#crSlotInto') || {}).value || 0);
  if (!n || !CR.data) return;
  const taken = CR.slots.slots.find(x => x.slot === n);
  if (taken && !confirm(`Replace ${taken.name} in slot ${n}? That career will be gone.`)) return;
  crSave({slot: n});
  await crCloudSave(CR.data);
}

async function crSlotOpen(n){
  if (CR.busy) return;
  const s = crStore();
  const loose = CR.data && !s.slot && CR.data.pending && CR.data.seasons.length;
  if (loose && !confirm('The career in this browser is not kept on your account, and opening '
                        + 'another will replace it. Open anyway?')) return;
  CR.busy = true;
  try {
    const d = await crPost(`/api/career/slots/${n}/open`, {});
    crSave({slot: n});
    CR.seen = 0;
    crShow(d, null);
    window.scrollTo({top: 0, behavior: 'smooth'});
  } catch(e){ slip(e.message || 'Could not open that career.'); }
  finally { CR.busy = false; }
}

async function crSlotDelete(n){
  const r = CR.slots && CR.slots.slots.find(x => x.slot === n);
  if (!r || !confirm(`Delete ${r.name} from slot ${n}? This cannot be undone.`)) return;
  try {
    await api(`/api/career/slots/${n}`, {method: 'DELETE'});
    CR.slots.slots = CR.slots.slots.filter(x => x.slot !== n);
    if (crStore().slot === n) crSave({slot: null});
    crSlotsDraw();
  } catch(e){ slip(e.message || 'Could not delete that career.'); }
}
document.addEventListener('signedin', crSlotsLoad);

// --- club dynasty [A307] ------------------------------------------------------------------
// One club per account. A career started while it is set is a dynasty career and starts a
// step warmer there; a finished one joins the dynasty's history and frees its slot. The card
// is worked out on the server from those careers each time (game/dynasty.py).
const crDynCrest = club => {
  const c = CR.dyn && (CR.dyn.clubs || []).find(x => x.name === club);
  return c ? c.crest : null;
};

// [A308] the retired dynasty players' jobs, in words
const CR_JOB = {coach: 'Coach', academy: 'Academy', commentary: 'On commentary'};
const crStaffWords = staff => staff.map(s => `${CR_JOB[s.job] || esc(s.job)}: ${esc(s.name)}`).join(' · ');

function crDynHtml(creating){
  const D = CR.dyn;
  if (!D || (!D.premium && !D.club)) return '';
  if (!D.club || CR.dynPicking){
    return `<div class="cr-dyn">
      <div class="cr-label">${D.club ? 'Change your dynasty club' : 'Start a dynasty'}</div>
      <p class="cr-dyn-dim">Pick one club. Careers you start from now on are its dynasty careers:
        they begin a step warmer there, and when one finishes it joins the club's history.
        ${D.club ? 'Changing club starts a new dynasty; the old one is kept if you come back.' : ''}</p>
      <div class="cr-dyn-clubs">${D.clubs.map(c => `
        <button class="cr-dyn-club${c.name === D.club ? ' sel' : ''}" onclick="crDynSet(this.dataset.c)" data-c="${esc(c.name)}">
          ${crestImg(c.crest, 'cr-dyn-crest')}<span>${esc(c.name)}</span></button>`).join('')}</div>
      ${D.club ? '<button class="act minor" onclick="CR.dynPicking=false;crSlotsDraw()">Keep ' + esc(D.club) + '</button>' : ''}
    </div>`;
  }
  const c = D.card;
  const line = [];
  for (let y = c.first_year; y <= c.last_year; y++){
    const on = c.covered.includes(y), won = c.titles.includes(y);
    line.push(`<i class="${won ? 'won' : on ? 'on' : ''}" title="${y}${won ? ' · title' : on ? '' : ' · none of yours'}"></i>`);
  }
  const list = (rows, f) => rows.length ? `<ol>${rows.map(f).join('')}</ol>` : '<p class="cr-dyn-dim">None yet.</p>';
  const warm = !D.premium ? '' : c.next_bonus
    ? `Your next career starts a step warmer at ${esc(c.club)}.`
    : `Your last dynasty career was released by ${esc(c.club)}, so the next one starts with no head start there.`;
  if (!c.careers){
    return `<div class="cr-dyn">
      <div class="cr-dyn-head">${crestImg(c.crest, 'cr-dyn-crest big')}<div><b>${esc(c.club)} dynasty</b>
        <span>No careers finished yet</span></div></div>
      <p class="cr-dyn-dim">${creating ? 'The career you start now will be a ' + esc(c.club) + ' dynasty career. ' : ''}${warm}
        When a dynasty career that played for ${esc(c.club)} finishes in a slot, it joins this history.</p>
      ${D.premium ? '<button class="act minor" onclick="CR.dynPicking=true;crSlotsDraw()">Change club</button>' : ''}
    </div>`;
  }
  return `<div class="cr-dyn">
    <div class="cr-dyn-head">${crestImg(c.crest, 'cr-dyn-crest big')}<div><b>${esc(c.club)} dynasty</b>
      <span>${c.careers} career${c.careers === 1 ? '' : 's'} · ${c.covered.length} of ${c.last_year - c.first_year + 1} seasons · score ${c.score}</span></div></div>
    <div class="cr-dyn-stats">
      <div><b>${c.titles.length}</b><span>titles</span></div>
      <div><b>${c.finals_lost.length}</b><span>finals lost</span></div>
      <div><b>${c.caps.length}</b><span>caps</span></div>
      <div><b>${c.eras.length}</b><span>eras</span></div>
    </div>
    <div class="cr-label">The unbroken line · ${c.covered.length} of ${c.last_year - c.first_year + 1}</div>
    <div class="cr-dyn-line">${line.join('')}</div>
    <div class="cr-dyn-line-years"><span>${c.first_year}</span><span>${c.last_year}</span></div>
    ${c.eras.length ? `<div class="cr-label">Eras</div>${list(c.eras, e => `<li><b>${esc(e.label)}</b> · ${e.titles} titles</li>`)}` : ''}
    ${c.titles.length ? `<div class="cr-label">Titles</div><p>${c.titles.join(' · ')}</p>` : ''}
    <div class="cr-dyn-cols">
      <div><div class="cr-label">Most runs</div>${list(c.runs, r => `<li>${esc(r.name)} <b>${crNum(r.value)}</b></li>`)}</div>
      <div><div class="cr-label">Most wickets</div>${list(c.wickets, r => `<li>${esc(r.name)} <b>${r.value}</b></li>`)}</div>
    </div>
    ${c.caps.length ? `<div class="cr-label">Caps</div>${list(c.caps, k => `<li>${k[0]} · ${k[1] === 'orange' ? 'Orange' : 'Purple'} Cap · ${esc(k[2])}</li>`)}` : ''}
    ${c.captains.length ? `<div class="cr-label">Captains</div>${list(c.captains, k => `<li>${esc(k[0])} · ${k[1]} season${k[1] === 1 ? '' : 's'}</li>`)}` : ''}
    <div class="cr-label">Best seasons</div>${list(c.best, b => `<li>${esc(b.name)} ${b.year} · grade <b>${b.grade}</b></li>`)}
    ${c.rival ? `<div class="cr-label">Rival</div><p>${crestImg(c.rival.crest, 'cr-dyn-tag-crest')}${esc(c.rival.club)} · ${c.rival.won}–${c.rival.lost} in knockouts</p>` : ''}
    ${c.staff && c.staff.length ? `<div class="cr-label">The club's staff</div><p>${crStaffWords(c.staff)}</p>
      <p class="cr-dyn-dim">Retired players of yours with a job here. Your next dynasty career meets them.</p>` : ''}
    <div class="cr-label">The players</div>${list(c.timeline, t => `<li>${esc(t.name)} · ${t.years[0]}${t.years.length > 1 ? '–' + t.years[t.years.length - 1] : ''} · ${t.years.length} season${t.years.length === 1 ? '' : 's'}</li>`)}
    <p class="cr-dyn-dim">${warm}</p>
    <div class="cr-dyn-actions">
      <button class="act minor lead" onclick="crDynShare()">Share</button>
      ${D.premium ? '<button class="act minor" onclick="CR.dynPicking=true;crSlotsDraw()">Change club</button>' : ''}
    </div>
  </div>`;
}

async function crDynSet(club){
  if (CR.dyn && CR.dyn.club && club !== CR.dyn.club
      && !confirm(`Make ${club} your dynasty club? Careers you start from now on will be ${club} dynasty careers. The ${CR.dyn.club} dynasty is kept if you come back to it.`)) return;
  try {
    CR.dyn = await api('/api/career/dynasty', {method: 'POST', headers: CR_JSON,
                                               body: JSON.stringify({franchise: club})});
    CR.dynPicking = false;
    crSlotsDraw();
  } catch(e){ slip(e.message || 'Could not set the dynasty club.'); }
}

function crDynShare(){
  const text = CR.dyn && CR.dyn.card && CR.dyn.card.share;
  if (!text) return;
  if (navigator.share) return navigator.share({text}).catch(() => {});
  navigator.clipboard.writeText(text).then(() => slip('Copied.'), () => slip(text));
}

function crNew(){
  crSave({token: null, prev: null, slot: null});   // a new career on purpose: nothing to fall back to
  crShowCreate();
  window.scrollTo({top: 0, behavior: 'smooth'});
}

// The career this browser holds: the current token first, then the one it replaced [A243].
// A token is dropped only when the server says it cannot be read (a 4xx); a failed
// connection throws and keeps both for the next reload. Null when there is none to load.
async function crResume(){
  const store = crStore();
  for (const key of ['token', 'prev']){
    const token = store[key];
    if (!crTokenOk(token)) continue;
    try { return await crPost('/api/career/view', {token}); }
    catch(e){
      if (!(e.status && e.status < 500)) throw e;
      crSave({[key]: null});                                   // a token that no longer reads
    }
  }
  return null;
}

// --- boot ----------------------------------------------------------------------------------

(async function crBoot(){
  if (typeof restoreOverSpeed === 'function') restoreOverSpeed();
  CR.me = loadMe();                    // who you are decides whether a finished career is saved
  crSlotsLoad();
  loadMeta().then(renderDeckStats).catch(() => {});
  try { CR.options = await api('/api/career/options'); }
  catch(e){ slip('Could not load the career page. Try again.'); return; }
  let d = null;
  try { d = await crResume(); }
  catch(e){ slip(e.message || 'Could not load your career. Reload to try again.'); }
  if (d) return crShow(d, null);
  crShowCreate();
})();
