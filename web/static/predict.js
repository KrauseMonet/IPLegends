// Predict the Auction [A379]. Rules, scoring and the board are the server's
// (game/predict.py); this page only collects a card and draws what the server says.
// A card being filled in is kept in this browser, so a visitor can fill it in first and
// sign in to enter it.

const PR_DRAFT_KEY = 'iplegends_predict_2027';
const PR_TEAMS = ['CSK', 'DC', 'GT', 'KKR', 'LSG', 'MI', 'PBKS', 'RCB', 'RR', 'SRH'];
const PR_QUESTIONS = PR_TEAMS.length + 4;     // ten teams, record, band, sold, unsold
let PR = null;                                // the server's /api/predict
let PR_DRAFT = {biggest: {}, record: null, band: null, sold: null, unsold: null};

function prCrore(lakh){
  if (lakh == null) return '';
  if (lakh < 100) return `₹${lakh}L`;
  return `₹${lakh % 100 ? (lakh / 100).toFixed(2).replace(/0$/, '') : lakh / 100} cr`;
}

// The text a player picks from: unique, since names on the list are.
function prLabel(p){ return p.name; }

function prAnswered(d){
  let n = PR_TEAMS.filter(t => d.biggest && d.biggest[t]).length;
  for (const k of ['record', 'unsold']) if (d[k]) n++;
  if (Number.isInteger(d.band)) n++;
  if (Number.isInteger(d.sold)) n++;
  return n;
}

// The answers the server takes, or null while anything is missing.
function prBuild(d){
  if (prAnswered(d) < PR_QUESTIONS) return null;
  const biggest = {};
  for (const t of PR_TEAMS) biggest[t] = d.biggest[t];
  return {biggest, record: d.record, band: d.band, sold: d.sold, unsold: d.unsold};
}

// Two players picked for different teams: the second team's pick is the one to fix.
function prDuplicates(d){
  const seen = {}, dup = new Set();
  for (const t of PR_TEAMS){
    const p = d.biggest && d.biggest[t];
    if (!p) continue;
    if (seen[p]) dup.add(t); else seen[p] = t;
  }
  return dup;
}

function prCloseText(lockIso, nowMs){
  const left = new Date(lockIso).getTime() - nowMs;
  if (left <= 0) return 'Closed';
  const h = Math.floor(left / 3600000), m = Math.floor((left % 3600000) / 60000);
  if (h >= 48) return `${Math.floor(h / 24)} days`;
  if (h >= 1) return `${h}h ${m}m`;
  return `${Math.max(1, m)}m`;
}

function prLockWords(lockIso){
  return new Date(lockIso).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata', day: 'numeric',
    month: 'short', hour: 'numeric', minute: '2-digit'}) + ' IST';
}

// --- drawing --------------------------------------------------------------------------

function prPlayer(id){ return PR && PR.players.find(p => p.id === id); }

function prPicker(key, list, value, disabled){
  const p = value ? prPlayer(value) : null;
  return `<input class="room-input pr-pick" data-key="${key}" list="${list}" autocomplete="off"
    placeholder="Type a name" value="${p ? esc(prLabel(p)) : ''}" ${disabled ? 'disabled' : ''}
    onchange="prPicked(this)" oninput="prPicked(this, true)">`;
}

function prPickedWords(id){
  const p = id && prPlayer(id);
  if (!p) return '';
  const bits = [p.role, p.country, `reserve ${prCrore(p.reserve)}`];
  if (p.team_2026) bits.push(`${p.team_2026} in 2026`);
  return bits.filter(Boolean).map(esc).join(' · ');
}

function prRender(){
  const locked = PR.locked, d = PR_DRAFT, res = PR.results, sc = PR.score;
  const dup = prDuplicates(d);
  const mark = ok => res && sc ? (ok ? ' pr-right' : ' pr-wrong') : '';
  $('#prTeams').innerHTML = PR.teams.map(t => {
    const pick = d.biggest[t.short];
    const actual = res ? res.biggest[t.short].map(id => prPlayer(id)).filter(Boolean)
      .map(p => esc(p.name)).join(', ') || 'Bought nobody' : '';
    return `<div class="pr-team crest-${t.short}${mark(sc && sc.biggest[t.short])}">
      <div class="pr-team-top">${t.crest ? `<img src="${t.crest}" alt="" width="34" height="34">` : ''}
        <div><b>${esc(t.name)}</b><span>${prCrore(t.purse)} · ${t.places} places · ${t.overseas_places} overseas</span></div></div>
      ${prPicker('t:' + t.short, 'prAll', pick, locked)}
      <div class="pr-picked">${dup.has(t.short) ? '<em>Already picked for another team</em>' : prPickedWords(pick)}</div>
      ${res ? `<div class="pr-actual">Actual: ${actual}</div>` : ''}
    </div>`;
  }).join('');
  $('#prRecord').innerHTML = prPicker('record', 'prAll', d.record, locked)
    + `<div class="pr-picked">${prPickedWords(d.record)}</div>`
    + (res && res.record.length ? `<div class="pr-actual${mark(sc && sc.record)}">Actual: ${res.record.map(id => esc((prPlayer(id) || {}).name || '')).join(', ')} at ${prCrore(res.top_price)}</div>` : '');
  $('#prBands').innerHTML = PR.bands.map((b, i) =>
    `<button type="button" class="room-choice${d.band === i ? ' sel' : ''}${res && res.band === i ? ' pr-band-hit' : ''}" ${locked ? 'disabled' : ''} onclick="prBand(${i})">${esc(b)}</button>`).join('');
  const sold = $('#prSold');
  sold.max = PR.places; sold.disabled = locked;
  if (document.activeElement !== sold) sold.value = Number.isInteger(d.sold) ? d.sold : '';
  $('#prPlaces').textContent = res ? `Actual: ${res.sold}.` : `There are ${PR.places} places open.`;
  $('#prUnsold').innerHTML = prPicker('unsold', 'prStars', d.unsold, locked)
    + `<div class="pr-picked">${prPickedWords(d.unsold)}</div>`
    + (res && sc ? `<div class="pr-actual${mark(sc.unsold)}">${sc.unsold ? 'Went unsold' : 'Was bought'}</div>` : '');
  prRenderSave();
}

function prRenderSave(){
  const n = prAnswered(PR_DRAFT), btn = $('#prSaveBtn'), bar = $('#prSaveBar');
  if (PR.locked){ bar.classList.add('hide'); return; }
  bar.classList.remove('hide');
  const saved = PR.card && JSON.stringify(prBuild(PR_DRAFT)) === JSON.stringify(PR.card);
  $('#prProgress').textContent = saved ? 'Entered. You can change it until entries close.'
    : `${n} of ${PR_QUESTIONS} answered`;
  btn.textContent = !PR.signed_in ? 'Sign in to enter' : PR.card ? 'Save changes' : 'Enter my predictions';
  btn.disabled = saved || (PR.signed_in && n < PR_QUESTIONS);
}

function prRenderHead(){
  $('#prEntries').textContent = PR.entries;
  $('#prClose').textContent = PR.locked ? 'Closed' : prCloseText(PR.lock_at, Date.now());
  $('#prCloseLabel').textContent = PR.locked ? prLockWords(PR.lock_at) : 'until entries close';
  const need = PR.min_entries + 1, have = Math.min(PR.entries, need);
  $('#prMeter i').style.width = `${Math.round(100 * have / need)}%`;
  $('#prMeter').classList.toggle('on', PR.prize_on);
  $('#prMeterNote').textContent = PR.prize_on
    ? (PR.locked ? 'Prizes are on: more than 20 entered.' : 'Prizes are on: more than 20 have entered.')
    : PR.locked ? `Entries closed with ${PR.entries}: the prizes needed more than ${PR.min_entries}.`
    : `${need - PR.entries} more ${need - PR.entries === 1 ? 'entry' : 'entries'} to switch the prizes on. Share it with friends.`;
  let status = '';
  if (PR.results) status = '';
  else if (PR.locked) status = 'Entries have closed. Scores appear once the auction is over.';
  else if (!PR.signed_in) status = 'You can fill this in now; sign in (it is free) to enter it.';
  $('#prStatus').textContent = status;
  $('#prStatus').classList.toggle('hide', !status);
}

function prRenderScore(){
  const el = $('#prScore');
  if (!PR.score){ el.innerHTML = ''; el.classList.add('hide'); return; }
  el.classList.remove('hide');
  const s = PR.score, right = Object.values(s.biggest).filter(Boolean).length;
  el.innerHTML = `<h2>Your score</h2><div class="pr-total"><b>${s.points}</b><span>of ${PR.points.max}</span></div>
    <ul class="pr-break">
      <li>Biggest buys: ${right} of 10 · ${right * PR.points.biggest}</li>
      <li>Record buy: ${s.record ? PR.points.record : 0}</li>
      <li>Price band: ${s.band ? PR.points.band : 0}</li>
      <li>Players sold: ${s.sold} (${s.sold_off} out)</li>
      <li>Unsold star: ${s.unsold ? PR.points.unsold : 0}</li></ul>`;
}

async function prLoadBoard(){
  const el = $('#prBoard');
  if (!PR.results){ el.classList.add('hide'); return; }
  let b;
  try { b = await api('/api/predict/board'); } catch(e){ return; }
  el.classList.remove('hide');
  const row = r => `<tr class="${r.you ? 'you' : ''}"><td>${r.rank}</td><td>${esc(r.name)}${r.prize ? ' <span class="pr-win">Founder Pass</span>' : ''}</td><td>${r.points}</td><td>${r.sold_off}</td></tr>`;
  const mine = b.me && !b.rows.some(r => r.you) ? row(b.me) : '';
  el.innerHTML = `<h2>Leaderboard</h2>
    <p class="pr-hint">${b.total} entered. ${b.prize_on ? 'The top three eligible win a Founder Pass.' : 'Fewer than 21 entered, so no prizes this time.'}</p>
    <table class="pr-table"><thead><tr><th>#</th><th>Player</th><th>Points</th><th>Sold, out by</th></tr></thead>
    <tbody>${b.rows.map(row).join('')}${mine}</tbody></table>`;
}

function prRenderCrowd(){
  const el = $('#prCrowd'), c = PR.crowd;
  if (!c || !c.cards){ el.classList.add('hide'); return; }
  el.classList.remove('hide');
  const who = x => x ? `${esc((prPlayer(x.pick) || {}).name || '')} (${x.share}%)` : '–';
  el.innerHTML = `<h2>What everyone predicted</h2><p class="pr-hint">The most popular pick on ${c.cards} cards.</p>
    <ul class="pr-break">${PR_TEAMS.map(t => `<li><b>${t}</b>: ${who(c.biggest[t])}</li>`).join('')}
    <li><b>Record</b>: ${who(c.record)} · ${c.band ? esc(PR.bands[c.band.pick]) + ` (${c.band.share}%)` : ''}</li>
    <li><b>Players sold</b>: ${c.sold} on average</li><li><b>Unsold star</b>: ${who(c.unsold)}</li></ul>`;
}

function prLists(){
  const opt = p => `<option value="${esc(prLabel(p))}">${esc(p.role)} · ${esc(p.country)}</option>`;
  let html = `<datalist id="prAll">${PR.players.map(opt).join('')}</datalist>`;
  html += `<datalist id="prStars">${PR.players.filter(p => p.reserve >= PR.star_reserve).map(opt).join('')}</datalist>`;
  let holder = $('#prLists');
  if (!holder){ holder = document.createElement('div'); holder.id = 'prLists'; document.body.appendChild(holder); }
  holder.innerHTML = html;
}

// --- input ----------------------------------------------------------------------------

function prKeep(){ try { localStorage.setItem(PR_DRAFT_KEY, JSON.stringify(PR_DRAFT)); } catch(e){} }

function prPicked(input, typing){
  const p = PR.players.find(x => prLabel(x) === input.value.trim());
  const key = input.dataset.key;
  if (!p && typing) return;                    // still typing: wait for a whole name
  const id = p ? p.id : null;
  if (key.startsWith('t:')) PR_DRAFT.biggest[key.slice(2)] = id;
  else if (key === 'unsold') PR_DRAFT.unsold = p && p.reserve >= PR.star_reserve ? id : null;
  else PR_DRAFT[key] = id;
  prKeep();
  const at = document.activeElement === input;
  prRender();
  if (at){ const again = document.querySelector(`.pr-pick[data-key="${key}"]`); if (again && !typing) again.blur(); }
}

function prBand(i){ PR_DRAFT.band = i; prKeep(); prRender(); }

function prStep(by){
  const v = Number.isInteger(PR_DRAFT.sold) ? PR_DRAFT.sold : Math.round(PR.places * 0.9);
  PR_DRAFT.sold = Math.max(0, Math.min(PR.places, v + (Number.isInteger(PR_DRAFT.sold) ? by : 0)));
  prKeep(); prRender();
}

function prSoldTyped(){
  const v = parseInt($('#prSold').value, 10);
  PR_DRAFT.sold = Number.isInteger(v) ? Math.max(0, Math.min(PR.places, v)) : null;
  prKeep(); prRenderSave();
}

async function prSave(btn){
  if (!PR.signed_in){ openAuthModal('register'); return; }
  const answers = prBuild(PR_DRAFT);
  if (!answers){ slip('Answer every question first.'); return; }
  await busyClick(btn, 'Saving…', async () => {
    try {
      const r = await api('/api/predict', {method: 'POST', retry: true,
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({answers})});
      PR.card = r.card; PR.entries = r.entries; PR.prize_on = r.entries > PR.min_entries;
      slip('Entered. Good luck on the 16th.');
      prRenderHead(); prRender();
    } catch(e){ slip(e.message || 'Could not save. Try again.'); }
  });
  prRenderSave();        // busyClick puts the old label back; draw the right one after it
}

async function prLoad(){
  try { PR = await api('/api/predict'); }
  catch(e){ $('#prTeams').innerHTML = `<p class="adm-empty">${esc(e.message || 'Could not load.')}</p>`; return; }
  let kept = null;
  try { kept = JSON.parse(localStorage.getItem(PR_DRAFT_KEY) || 'null'); } catch(e){}
  if (PR.card && (PR.locked || !kept)) PR_DRAFT = JSON.parse(JSON.stringify(PR.card));
  else if (kept && kept.biggest) PR_DRAFT = kept;
  prLists(); prRenderHead(); prRender(); prRenderScore(); prRenderCrowd(); prLoadBoard();
}

if (typeof document !== 'undefined' && document.querySelector && document.getElementById('prTeams')){
  loadMe();
  prLoad();
  document.addEventListener('signedin', prLoad);
  $('#prSold').addEventListener('input', prSoldTyped);
  setInterval(() => { if (PR && !PR.locked) prRenderHead(); }, 30000);
}
if (typeof module !== 'undefined') module.exports = {prAnswered, prBuild, prDuplicates, prCloseText, prCrore};
