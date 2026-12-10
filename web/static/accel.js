// [A370] The 2027 mini auction's accelerated auction by nomination, in a room.
//
// After the set the host chose, no set is called in turn. The host opens a window of
// names with a time limit; each person names up to fifteen players, sealed, saved as they
// go; the names (and the computer franchises' own) are auctioned in the official set
// order; then the host asks for more names or finishes the auction.
//
// Loaded after auction.js and room.js, and uses their globals: A, cr, esc, bandTag, bandOf,
// startPhaseClock, slip, busyClick, roomAuctionPost, roomNomineesUrl, roomAccelInfo.

let NOM = null;          // this window's page: {w, players, picks, done, ...}
let NOM_SAVE = null;     // the save in flight, so saves go one at a time, newest last

const NOM_TYPES = [
  ['', 'Every type'], ['batter', 'Batters'], ['keeper', 'Wicketkeepers'],
  ['allrounder', 'All-rounders'], ['pace', 'Pace bowlers'], ['spin', 'Spinners'],
];
const NOM_SORTS = [['set', 'Set order'], ['base', 'Base price'], ['name', 'Name'], ['age', 'Youngest']];

function nomTypeOf(p){
  if (p.kind === 'bowler') return p.bowling === 'spin' ? 'spin' : 'pace';
  return p.kind;
}

// --- the host's bar during the main round -------------------------------------------------
// Where the accelerated auction starts, for everyone, and the host's way to move it while
// the auction is still short of that set.
function renderAccelBar(d){
  let bar = document.getElementById('aucAccelBar');
  const info = (window.roomAccelInfo && window.roomAccelInfo()) || {};
  const sets = info.sets || [];
  const main = d.phase === 'bid' && d.lot && !isAccel(d.lot) && !d.pre_auction;
  if (!sets.length || !main || (!d.accel && !window.roomIsHost())){
    if (bar) bar.classList.add('hide');
    return;
  }
  if (!bar){
    bar = document.createElement('div');
    bar.id = 'aucAccelBar';
    bar.className = 'auc-accelbar';
    $('#aucPauseBar').insertAdjacentElement('afterend', bar);
  }
  bar.classList.remove('hide');
  if (bar.contains(document.activeElement)) return;      // never redraw a select under the cursor
  const here = sets.findIndex(x => x.code === d.lot.set_code);
  const label = d.accel ? d.accel.after_label : null;
  const text = label ? `Accelerated auction by nomination after <b>${esc(label)}</b>`
    : 'After the last set, every unsold player comes up again';
  bar.innerHTML = `<span>${text}</span>` + (window.roomIsHost()
    ? `<select aria-label="Start the accelerated auction after" onchange="moveAccel(this.value || null, this)">
         <option value="">Off · the unsold again</option>
         ${sets.map((x, i) => i < here ? '' : `<option value="${esc(x.code)}"${d.accel && d.accel.after === x.code ? ' selected' : ''}>After set ${i + 1} · ${esc(x.label)}</option>`).join('')}
       </select>` : '');
  if (!d.accel) bar.querySelector('select').value = '';
}

async function moveAccel(set, ctrl){
  if (ctrl) ctrl.blur();          // so the bar redraws with what the server now holds
  try { await roomAuctionPost('accel', {set}); }
  catch(e){ slip(e.message); }
}

// --- the screens --------------------------------------------------------------------------

function renderAccel(d, prev){
  const el = $('#aucAccel');
  if (!el || !d.accel) return;
  if (d.phase === 'accel_gate'){ NOM = null; renderGate(el, d); return; }
  if (!d.accel.you_name){ NOM = null; renderNomWatch(el, d); return; }
  if (!NOM || NOM.w !== d.accel.window) startWindow(el, d);
  else nomRefresh(d);
}

function roundsLine(a){
  if (!a.rounds.length) return '';
  return `<div class="nm-rounds">${a.rounds.map((n, i) =>
    `<span>Round ${i + 1}: <b>${n}</b> named</span>`).join('')}</div>`;
}

function renderGate(el, d){
  const a = d.accel, host = window.roomIsHost();
  const first = a.window === 0;
  const title = first ? `The sets are done` : `Accelerated round ${a.window} is done`;
  const lede = first
    ? `Every set up to ${esc(a.after_label)} has been called. From here only players someone names are auctioned.`
    : 'Anyone still unsold can be named again in another round.';
  const fallback = first ? 'names open by themselves with a 3-minute limit'
    : 'the auction finishes by itself';
  const keep = el.querySelector('.nm-secs .sel');
  const chosen = keep ? +keep.dataset.s : a.default_seconds;
  el.innerHTML = `
    <div class="auc-hero">
      <div class="auc-kicker">Accelerated auction</div>
      <h2 class="auc-title">${title}</h2>
      <p class="auc-lede">${lede} <b>${a.nominable}</b> player${a.nominable === 1 ? '' : 's'} can still be named.</p>
      ${roundsLine(a)}
    </div>
    <div class="nm-gate">
      ${host ? `
        <div class="pf-head">Time to name players</div>
        <div class="room-choices nm-secs">${a.seconds.map(s =>
          `<button class="room-choice${s === chosen ? ' sel' : ''}" data-s="${s}" onclick="pickSecs(this)">${s / 60} min</button>`).join('')}</div>
        <div class="actions nm-gate-acts">
          <button class="act lead" onclick="openNames(this)">${first ? 'Open names' : 'Ask for more names'}</button>
          <button class="act" onclick="finishAccel(this)">Finish the auction</button>
        </div>
        <p class="note">Finishing sends everyone to the fill round. If you choose nothing,
          ${fallback} in <span id="accelClock" class="nm-clock"></span>.</p>`
      : `<p class="auc-lede">Waiting for the host: ${first ? 'open the names, or finish the auction' : 'ask for more names, or finish the auction'}.
           If the host chooses nothing, ${fallback} in <span id="accelClock" class="nm-clock"></span>.</p>`}
    </div>`;
  startPhaseClock('#accelClock', 30, s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`);
}

function pickSecs(btn){
  btn.parentElement.querySelectorAll('.room-choice').forEach(b => b.classList.toggle('sel', b === btn));
}

function openNames(ctrl){
  const sel = document.querySelector('#aucAccel .nm-secs .sel');
  const secs = sel ? +sel.dataset.s : A.accel.default_seconds;
  busyClick(ctrl, null, async () => {
    try { await roomAuctionPost('accel-open', {w: A.accel.window + 1, secs}); }
    catch(e){ slip(e.message); }
  });
}

function finishAccel(ctrl){
  if (!confirm('Finish the auction for everyone? Nobody else is auctioned; squads short of 18 go to the fill round.')) return;
  busyClick(ctrl, null, async () => {
    try { await roomAuctionPost('accel-finish', {}); }
    catch(e){ slip(e.message); }
  });
}

function renderNomWatch(el, d){
  const a = d.accel;
  el.innerHTML = `
    <div class="auc-hero">
      <div class="auc-kicker">Accelerated auction · round ${a.window}</div>
      <h2 class="auc-title">Names are being <span>chosen</span></h2>
      <p class="auc-lede"><b>${a.done}</b> of ${a.people} done. Nobody sees anyone's names until
        the window closes: <span id="accelClock" class="nm-clock"></span> left.</p>
      ${roundsLine(a)}
    </div>`;
  startPhaseClock('#accelClock', 20, s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`);
}

// --- naming players -----------------------------------------------------------------------

async function startWindow(el, d){
  const a = d.accel;
  NOM = {w: a.window, players: null, picks: new Set(a.your_names), order: [...a.your_names],
         done: a.you_done, dirty: false,
         f: {q: '', set: '', type: '', band: '', origin: '', capped: '', status: '', sort: 'set',
             mine: false}};
  const wide = !window.matchMedia('(max-width:760px)').matches;
  el.innerHTML = `
    <div class="nm-head">
      <div>
        <div class="auc-kicker">Accelerated auction · round ${a.window}</div>
        <h2 class="auc-title">Name up to <span>${a.max_names}</span> players</h2>
        <p class="auc-lede">Only players someone names are auctioned, in set order. Nobody sees
          your names. Saved as you go: what is here when time runs out counts.</p>
      </div>
      <div class="nm-timer"><span id="accelClock" class="nm-clock"></span><em id="nmDoneCount"></em></div>
    </div>
    <div id="nmNeeds" class="nm-needs"></div>
    <div class="nm-wrap">
      <div class="nm-listcol">
        <div class="nm-search">
          <input id="nmQ" type="search" placeholder="Search a name, country or 2026 team" autocomplete="off"
                 oninput="NOM.f.q = this.value; nmDraw()">
        </div>
        <details class="nm-filters"${wide ? ' open' : ''}>
          <summary>Filters</summary>
          <div class="nm-fgrid">
            <select id="nmSet" onchange="NOM.f.set = this.value; nmDraw()"></select>
            <select onchange="NOM.f.type = this.value; nmDraw()">${NOM_TYPES.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select>
            <select onchange="NOM.f.band = this.value; nmDraw()">
              <option value="">Any batting band</option><option value="top">Top 1–3</option>
              <option value="middle">Middle 3–5</option><option value="finisher">Finisher 5–8</option>
              <option value="tail">Lower 8–11</option></select>
            <select onchange="NOM.f.origin = this.value; nmDraw()">
              <option value="">Indian and overseas</option><option value="in">Indian</option><option value="os">Overseas</option></select>
            <select onchange="NOM.f.capped = this.value; nmDraw()">
              <option value="">Capped and uncapped</option><option value="Capped">Capped</option><option value="Uncapped">Uncapped</option></select>
            <select onchange="NOM.f.status = this.value; nmDraw()">
              <option value="">Called or not</option><option value="new">Not called yet</option><option value="unsold">Went unsold</option></select>
            <select onchange="NOM.f.sort = this.value; nmDraw()">${NOM_SORTS.map(([v, l]) => `<option value="${v}">Sort: ${l}</option>`).join('')}</select>
            <label class="nm-mine"><input type="checkbox" onchange="NOM.f.mine = this.checked; nmDraw()"> Only my names</label>
          </div>
        </details>
        <div id="nmCount" class="nm-count"></div>
        <div id="nmList" class="nm-list"><p class="note">Loading the players…</p></div>
      </div>
      <aside class="nm-tray" id="nmTray"></aside>
    </div>`;
  nomRefresh(d);
  try {
    const r = await api(window.roomNomineesUrl(), {retry: true});
    if (!NOM || NOM.w !== r.window) return;
    NOM.players = r.players;
    const sets = [];
    r.players.forEach(p => { if (!sets.some(s => s[0] === p.set_code)) sets.push([p.set_code, p.set_label]); });
    $('#nmSet').innerHTML = `<option value="">Every set</option>` +
      sets.map(([c, l]) => `<option value="${esc(c)}">${esc(l)}</option>`).join('');
    nmDraw();
    nmTray();
  } catch(e){
    $('#nmList').innerHTML = `<p class="note">Could not load the players: ${esc(e.message)}. They load again on the next update.</p>`;
    NOM.w = -1;            // try again on the next poll
  }
}

// A poll: the clock, who is done, and your list as the server has it -- unless you have
// changes still on their way, which are newer than anything a poll can carry.
function nomRefresh(d){
  const a = d.accel;
  const done = $('#nmDoneCount');
  if (done) done.textContent = `${a.done} of ${a.people} done`;
  if (!NOM.dirty && !NOM_SAVE){
    const server = a.your_names.join('|');
    if (server !== NOM.order.join('|') || a.you_done !== NOM.done){
      NOM.order = [...a.your_names];
      NOM.picks = new Set(a.your_names);
      NOM.done = a.you_done;
      if (NOM.players) nmDraw();
    }
  }
  nmNeeds(d);
  if (NOM.players) nmTray();
  startPhaseClock('#accelClock', 20, s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} left`);
}

// What your squad can still take: shown beside the list so a name is a player you can buy.
function nmRoom(d){
  const t = d.teams.find(x => x.short === d.you);
  if (!t) return null;
  const size = t.size || d.squad_size;
  return {purse: d.max_bid, places: size - t.players, osLeft: d.squad_overseas_cap - t.overseas,
          need: Math.max(0, (d.squad_min || size) - t.players)};
}
function nmNeeds(d){
  const el = $('#nmNeeds'), room = nmRoom(d);
  if (!el || !room) return;
  el.innerHTML = `<span><b>${cr(room.purse)}</b> to spend</span><span><b>${room.places}</b> places</span>
    <span><b>${room.osLeft}</b> overseas place${room.osLeft === 1 ? '' : 's'}</span>
    ${room.need ? `<span><b>${room.need}</b> more to reach ${d.squad_min}</span>` : ''}`;
}
function nmWarn(p){
  const room = A && nmRoom(A);
  if (!room) return '';
  if (p.overseas && room.osLeft <= 0) return 'No overseas place left';
  if (p.base > room.purse) return 'Over your purse';
  if (room.places <= 0) return 'Your squad is full';
  return '';
}

function nmMatches(p){
  const f = NOM.f;
  if (f.mine && !NOM.picks.has(p.person_id)) return false;
  if (f.set && p.set_code !== f.set) return false;
  if (f.type && nomTypeOf(p) !== f.type) return false;
  if (f.band && bandOf(p) !== f.band) return false;
  if (f.origin === 'in' && p.overseas) return false;
  if (f.origin === 'os' && !p.overseas) return false;
  if (f.capped && p.capped !== f.capped) return false;
  if (f.status === 'new' && p.called) return false;
  if (f.status === 'unsold' && !p.called) return false;
  const q = f.q.trim().toLowerCase();
  if (q && ![p.name, p.country, p.team_2026, p.code].some(x => (x || '').toLowerCase().includes(q)))
    return false;
  return true;
}

function nmSorted(list){
  const by = NOM.f.sort;
  const out = [...list];
  if (by === 'base') out.sort((a, b) => b.base - a.base || a.lot - b.lot);
  else if (by === 'name') out.sort((a, b) => a.name.localeCompare(b.name));
  else if (by === 'age') out.sort((a, b) => (a.age ?? 99) - (b.age ?? 99) || a.lot - b.lot);
  else out.sort((a, b) => a.lot - b.lot);
  return out;
}

function nmRow(p){
  const on = NOM.picks.has(p.person_id);
  const full = !on && NOM.picks.size >= A.accel.max_names;
  const warn = nmWarn(p);
  const sub = [p.specialism, p.bowling_style, p.age != null ? `age ${Math.floor(p.age)}` : '',
               p.team_2026 ? `2026: ${p.team_2026}` : '', p.ipl ? `${p.ipl} IPL` : '',
               p.t20i ? `${p.t20i} T20I` : ''].filter(Boolean).map(esc).join(' · ');
  return `<div class="nm-row${on ? ' on' : ''}${warn ? ' warn' : ''}" data-pid="${esc(p.person_id)}">
    <button class="nm-add" ${full || NOM.done ? 'disabled' : ''} onclick="nmToggle('${esc(p.person_id)}')"
            aria-label="${on ? 'Remove' : 'Name'} ${esc(p.name)}">${on ? '✓' : '+'}</button>
    <div class="nm-main">
      <div class="nm-name"><b>${esc(p.name)}</b> <span class="nm-cc">${esc(p.code || (p.overseas ? 'OS' : 'IND'))}</span>
        ${bandTag(p)} ${p.capped ? `<span class="nm-cap">${esc(p.capped)}</span>` : ''}</div>
      <div class="nm-sub">${sub}</div>
      ${p.note ? `<div class="nm-note">${esc(p.note)}</div>` : ''}
      ${warn ? `<div class="nm-warnline">${warn}</div>` : ''}
    </div>
    <div class="nm-right"><b>${cr(p.base)}</b>
      <span class="nm-st ${p.called ? 'unsold' : ''}">${p.called ? 'Went unsold' : 'Not called'}</span></div>
  </div>`;
}

function nmDraw(){
  if (!NOM || !NOM.players) return;
  const shown = nmSorted(NOM.players.filter(nmMatches));
  $('#nmCount').textContent = `${shown.length} of ${NOM.players.length} players`;
  let html;
  if (!shown.length) html = '<p class="note">Nobody matches those filters.</p>';
  else if (NOM.f.sort === 'set'){
    const groups = [];
    shown.forEach(p => {
      const g = groups[groups.length - 1];
      if (g && g.code === p.set_code) g.players.push(p);
      else groups.push({code: p.set_code, label: p.set_label, players: [p]});
    });
    html = groups.map(g => {
      const picked = g.players.filter(p => NOM.picks.has(p.person_id)).length;
      return `<details class="nm-set" open><summary>${esc(g.label)}
        <em>${g.players.length} player${g.players.length === 1 ? '' : 's'}${picked ? ` · ${picked} named` : ''}</em></summary>
        ${g.players.map(nmRow).join('')}</details>`;
    }).join('');
  } else html = shown.map(nmRow).join('');
  $('#nmList').innerHTML = html;
}

function nmTray(){
  const el = $('#nmTray');
  if (!el || !NOM.players) return;
  const byId = Object.fromEntries(NOM.players.map(p => [p.person_id, p]));
  const max = A.accel.max_names;
  el.innerHTML = `
    <div class="nm-tray-head"><b>Your names</b> <span class="nm-tally">${NOM.order.length} / ${max}</span></div>
    <div class="nm-chips">${NOM.order.length ? NOM.order.map(id => {
      const p = byId[id];
      return `<span class="nm-chip">${esc(p ? p.name : id)}${NOM.done ? ''
        : `<button onclick="nmToggle('${esc(id)}')" aria-label="Remove">×</button>`}</span>`;
    }).join('') : '<span class="note">Nobody yet. Tap + beside a player.</span>'}</div>
    <div class="nm-tray-acts">
      ${NOM.done
        ? `<span class="nm-done">✓ Done. Waiting for the others.</span>
           <button class="act" onclick="nmDone(false, this)">Change my names</button>`
        : `<button class="act lead" onclick="nmDone(true, this)">Done${NOM.order.length ? '' : ' · name nobody'}</button>
           ${NOM.order.length ? `<button class="act minor" onclick="nmClear()">Clear</button>` : ''}`}
    </div>`;
}

function nmToggle(id){
  if (!NOM || NOM.done) return;
  if (NOM.picks.has(id)){ NOM.picks.delete(id); NOM.order = NOM.order.filter(x => x !== id); }
  else {
    if (NOM.picks.size >= A.accel.max_names){ slip(`You can name ${A.accel.max_names} at most.`); return; }
    NOM.picks.add(id); NOM.order.push(id);
  }
  nmSave(false);
  nmDraw(); nmTray();
}
function nmClear(){
  if (!NOM || NOM.done) return;
  NOM.picks = new Set(); NOM.order = [];
  nmSave(false); nmDraw(); nmTray();
}
function nmDone(done, ctrl){
  NOM.done = done;
  nmSave(true);
  nmDraw(); nmTray();
}

// One save at a time, always the newest list: two in flight could arrive the wrong way
// round, and the server keeps whichever list came last.
let NOM_TIMER = null;
function nmSave(now){
  NOM.dirty = true;
  clearTimeout(NOM_TIMER);
  NOM_TIMER = setTimeout(nmFlush, now ? 0 : 500);
}
async function nmFlush(){
  if (!NOM || NOM_SAVE) return;
  const w = NOM.w, names = [...NOM.order], done = NOM.done;
  NOM.dirty = false;
  NOM_SAVE = roomAuctionPost('nominate', {w, names, done})
    .catch(e => {
      slip(e.message);
      if (NOM && NOM.w === w) NOM.dirty = false;     // the server's list stands
    })
    .finally(() => {
      NOM_SAVE = null;
      if (NOM && NOM.dirty) nmFlush();
    });
}

window.renderAccel = renderAccel;
window.renderAccelBar = renderAccelBar;
