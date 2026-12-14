// The admin console [A154]. Everything here is read from /api/admin/*, which answers 404
// to anyone who is not an admin -- so this file holds no secret and no permission check
// of its own worth trusting. The page simply shows "not for you" when the overview 404s.
//
// Every string that came from a user (username, email, kit name, room seat name) is drawn
// through esc(): room names in particular are typed by strangers [A152].

const ADM = {accounts: {q: '', offset: 0}, loaded: {}};
const JSON_HEADERS = {'Content-Type': 'application/json'};

function fmtNum(n){ return (n == null ? '–' : Number(n).toLocaleString()); }

function ago(iso){
  if (!iso) return '–';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return Math.floor(s / 60) + 'm ago';
  if (s < 86400) return Math.floor(s / 3600) + 'h ago';
  if (s < 86400 * 30) return Math.floor(s / 86400) + 'd ago';
  return new Date(iso).toLocaleDateString();
}

function when(iso){
  return iso ? `<span title="${esc(new Date(iso).toLocaleString())}">${ago(iso)}</span>` : '–';
}

function adminTab(tab){
  document.querySelectorAll('#adminTabs .room-choice')
    .forEach(b => b.classList.toggle('sel', b.dataset.tab === tab));
  document.querySelectorAll('.adm-panel')
    .forEach(p => p.classList.toggle('hide', p.id !== 'tab-' + tab));
  try { history.replaceState(null, '', '#' + tab); } catch(e){}
  if (ADM.loaded[tab]) return;
  ADM.loaded[tab] = true;
  if (tab === 'accounts') loadAccounts();
  if (tab === 'daily') loadDaily();
  if (tab === 'puzzles') loadPuzzles();
  if (tab === 'rooms') loadRooms();
  if (tab === 'payments') loadPayments();
  if (tab === 'sponsors') loadSponsors();
  if (tab === 'reports') loadReports();
  if (tab === 'predict') loadPredict();
}

// --- overview ------------------------------------------------------------------------

function bars(series, label){
  const max = Math.max(1, ...series.map(d => d.count));
  const total = series.reduce((a, d) => a + d.count, 0);
  return `<div class="adm-card">
    <div class="adm-card-head">${label}<em>${total} in ${series.length} days</em></div>
    <div class="adm-bars">${series.map(d => `
      <div class="adm-bar" title="${esc(d.date)}: ${d.count}">
        <span style="height:${Math.round(100 * d.count / max)}%"></span>
        <em>${d.count || ''}</em>
      </div>`).join('')}
    </div>
    <div class="adm-bars-axis"><span>${esc(series[0].date.slice(5))}</span>
      <span>${esc(series[series.length - 1].date.slice(5))}</span></div>
  </div>`;
}

function statTile(value, label){
  return `<div><b>${fmtNum(value)}</b><span>${label}</span></div>`;
}

async function loadOverview(){
  const o = await api('/api/admin/overview');
  const rs = o.rooms_by_status || {};
  const liveRooms = (rs.lobby || 0) + (rs.drafting || 0) + (rs.auctioning || 0);
  const h = o.health || {}, db = h.db || {};
  $('#tab-overview').innerHTML = `
    <div class="career-grid adm-stats">
      ${statTile(o.accounts, 'Accounts')}
      ${statTile(o.accounts_1d, 'New today (24h)')}
      ${statTile(o.accounts_7d, 'New this week')}
      ${statTile(o.active_accounts_7d, 'Active this week')}
      ${statTile(o.games_saved, 'Games saved')}
      ${statTile(o.games_7d, 'Games this week')}
      ${statTile(o.daily_today, "Today's daily")}
      ${statTile(o.puzzles_today, 'Puzzles finished today')}
      ${statTile(o.puzzle_players_today, 'Puzzle players today')}
      ${statTile(liveRooms, 'Live rooms')}
      ${statTile(o.payments_waiting, 'Payments to check')}${statTile(o.reports_open, 'Reports to read')}
    </div>
    <div class="adm-two">
      ${bars(o.signups_by_day, 'New accounts')}
      ${bars(o.games_by_day, 'Games saved')}
    </div>
    <div class="adm-card">
      <div class="adm-card-head">Newest accounts<em><a href="#accounts" onclick="adminTab('accounts');return false">All accounts →</a></em></div>
      <div id="adminNewest">Loading…</div>
    </div>
    <div class="adm-two">
      <div class="adm-card">
        <div class="adm-card-head">Rooms</div>
        <dl class="adm-dl">
          ${['lobby', 'drafting', 'auctioning', 'complete', 'failed']
            .map(s => `<dt>${s}</dt><dd>${fmtNum(rs[s] || 0)}</dd>`).join('')}
          <dt>open lobbies</dt><dd>${fmtNum(o.open_lobbies)}</dd>
        </dl>
      </div>
      <div class="adm-card">
        <div class="adm-card-head">System</div>
        <dl class="adm-dl">
          <dt>deck</dt><dd>${fmtNum(h.cards)} cards · ${fmtNum(h.franchise_seasons)} squads</dd>
          <dt>deck source</dt><dd>${esc(h.source || '–')}</dd>
          <dt>db connections</dt><dd>${fmtNum(db.opened)} opened · ${fmtNum(db.reused)} reused</dd>
          <dt>daily attempts</dt><dd>${fmtNum(o.daily_all_time)} all time</dd>
          <dt>UTC day</dt><dd>${esc(o.today)}</dd>
        </dl>
      </div>
    </div>`;
  const page = await api('/api/admin/accounts?offset=0');
  $('#adminNewest').innerHTML = accountsTable(page.accounts.slice(0, 8));
}

// --- accounts ------------------------------------------------------------------------

function accountsTable(rows){
  if (!rows.length) return '<p class="adm-empty">No accounts match.</p>';
  return `<div class="adm-scroll"><table class="adm-table">
    <thead><tr><th>#</th><th>User</th><th>Email</th><th>Joined</th><th>Games</th>
      <th>Titles</th><th>Dailies</th><th>Last active</th></tr></thead>
    <tbody>${rows.map(a => `
      <tr class="adm-click" onclick="openAccount(${a.account_id})">
        <td class="adm-dim">${a.account_id}</td>
        <td><b>${esc(a.username)}</b>${a.is_admin ? ' <span class="adm-tag">admin</span>' : ''}</td>
        <td class="adm-dim">${esc(a.email)}</td>
        <td>${when(a.created_at)}</td>
        <td>${fmtNum(a.games_saved)}</td>
        <td>${fmtNum(a.titles)}</td>
        <td>${fmtNum(a.daily_played)}</td>
        <td>${when(a.last_active)}</td>
      </tr>`).join('')}</tbody></table></div>`;
}

function adminSearch(){
  ADM.accounts = {q: $('#adminQuery').value.trim(), offset: 0};
  loadAccounts();
}

function accountsPage(delta){
  ADM.accounts.offset = Math.max(0, ADM.accounts.offset + delta);
  loadAccounts();
}

async function loadAccounts(){
  const {q, offset} = ADM.accounts;
  const el = $('#adminAccounts');
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const p = await api(`/api/admin/accounts?q=${encodeURIComponent(q)}&offset=${offset}`);
    const last = Math.min(p.total, offset + p.accounts.length);
    el.innerHTML = `
      <p class="adm-count">${p.total ? `${offset + 1}–${last} of ${fmtNum(p.total)}` : '0'}
        account${p.total === 1 ? '' : 's'}${q ? ` matching “${esc(q)}”` : ''}</p>
      ${accountsTable(p.accounts)}
      <div class="adm-toolbar">
        <button class="act minor" ${offset ? '' : 'disabled'} onclick="accountsPage(-${p.page})">← Newer</button>
        <button class="act minor" ${last < p.total ? '' : 'disabled'} onclick="accountsPage(${p.page})">Older →</button>
      </div>`;
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

async function openAccount(id){
  $('#adminAccountBody').innerHTML = '<p class="adm-empty">Loading…</p>';
  $('#adminAccountOverlay').classList.remove('hide');
  try { renderAccount(await api('/api/admin/accounts/' + id)); }
  catch(e){ $('#adminAccountBody').innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

function closeAccount(e){
  if (e && e.target !== e.currentTarget) return;
  $('#adminAccountOverlay').classList.add('hide');
}

function renderAccount(a){
  const self = ME && ME.account_id === a.account_id;
  const locked = a.is_admin && !self;   // another admin: view only, as the server enforces
  const games = a.recent_games.map(g => `<tr><td>${esc(g.source)}</td>
      <td>${g.champion ? '🏆 champion' : '–'}</td>
      <td>${g.matches_won == null ? '–' : `${g.matches_won}/${g.matches_played}`}</td>
      <td>${when(g.completed_at)}</td></tr>`).join('');
  const dailies = a.recent_dailies.map(d => `<tr><td>${esc(d.challenge_date)}</td>
      <td>${d.objective_met ? 'met' : 'missed'}</td><td>${d.margin}</td>
      <td>+${d.bonus_points}</td></tr>`).join('');
  const puzzles = (a.recent_puzzles || []).map(p => `<tr><td>${esc(p.day)}</td>
      <td>${esc(PZ_LABELS[p.game] || p.game)}</td>
      <td>${p.finished_at ? fmtNum(p.score) : '<span class="adm-dim">running</span>'}</td>
      <td>${p.solved ? 'solved' : '–'}</td></tr>`).join('');
  // [A338] the account's passes, and a way to turn one on without a payment
  const passRows = (a.passes || []).map(p => `<tr>
      <td>${esc(p.name)}${p.active ? ' <span class="adm-tag">active</span>' : ''}</td>
      <td>${p.granted ? 'granted' : 'paid'} · ${esc(p.status)}</td>
      <td>${p.starts_on ? esc(p.starts_on) : '–'} → ${p.ends_on ? esc(p.ends_on) : 'never ends'}${p.note ? `<div class="adm-dim">${esc(p.note)}</div>` : ''}</td>
      <td>${p.status === 'approved' && !locked ? `<button class="act minor" onclick="adminRevokePass(this, ${a.account_id}, ${p.pass_id}, '${esc(a.username)}')">Revoke</button>` : ''}</td></tr>`).join('');
  const passKinds = (a.pass_kinds || []).map(k =>
      `<option value="${esc(k.kind)}">${esc(k.name)}${k.ends_on ? ` (to ${esc(k.ends_on)})` : ' (never ends)'}</option>`).join('');
  const leaders = (rows, unit) => rows.length
    ? rows.map(r => `${esc(r.name)} <span class="adm-dim">${r.total} ${unit}</span>`).join('<br>')
    : '<span class="adm-dim">–</span>';
  $('#adminAccountBody').innerHTML = `
    <div class="adm-acct-head">
      <div class="adm-dim">Account #${a.account_id}${a.is_admin ? ' · <span class="adm-tag">admin</span>' : ''}</div>
      <div class="adm-acct-name">@${esc(a.username)}</div>
      <div class="adm-dim">${esc(a.email)} · ${a.email_verified_at ? '<span class="adm-tag">verified</span>' : '<span class="adm-tag adm-warn">not verified</span>'} · joined ${esc(new Date(a.created_at).toLocaleString())}</div>
      ${a.kit ? `<div class="adm-dim">Kit: ${esc(a.kit.name)} (${esc(a.kit.monogram)}, ${esc(a.kit.colour)})</div>` : ''}
    </div>
    <div class="career-grid adm-stats">
      ${statTile(a.games_played, 'Games saved')}${statTile(a.titles_won, 'Titles')}
      ${statTile(a.total_runs, 'Runs')}${statTile(a.total_wickets, 'Wickets')}
    </div>
    <div class="adm-two">
      <div class="adm-card"><div class="adm-card-head">Top batters</div>${leaders(a.top_batters, 'runs')}</div>
      <div class="adm-card"><div class="adm-card-head">Top bowlers</div>${leaders(a.top_bowlers, 'wkts')}</div>
    </div>
    <div class="adm-card"><div class="adm-card-head">Recent games</div>
      ${games ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>Mode</th><th>Result</th><th>Won</th><th>When</th></tr></thead><tbody>${games}</tbody></table></div>` : '<p class="adm-empty">None saved.</p>'}</div>
    <div class="adm-card"><div class="adm-card-head">Recent dailies</div>
      ${dailies ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>Day</th><th>Objective</th><th>Margin</th><th>Bonus</th></tr></thead><tbody>${dailies}</tbody></table></div>` : '<p class="adm-empty">None played.</p>'}</div>
    <div class="adm-card"><div class="adm-card-head">Recent puzzles</div>
      ${puzzles ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>Day</th><th>Puzzle</th><th>Score</th><th>Solved</th></tr></thead><tbody>${puzzles}</tbody></table></div>` : '<p class="adm-empty">None played signed in.</p>'}</div>
    <div class="adm-card"><div class="adm-card-head">Passes</div>
      ${passRows ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>Pass</th><th>How</th><th>Dates</th><th></th></tr></thead><tbody>${passRows}</tbody></table></div>` : '<p class="adm-empty">No pass.</p>'}
      ${locked ? '' : `<label class="room-label">Turn on a pass</label>
      <div class="adm-row"><select id="admGrantKind" class="room-input">${passKinds}</select>
        <input id="admGrantNote" class="room-input" maxlength="180" placeholder="Note (optional)" autocomplete="off">
        <button class="act lead" onclick="adminGrantPass(this, ${a.account_id}, '${esc(a.username)}')">Grant</button></div>
      <p class="room-note">Starts today with no payment behind it, and shows as granted. Revoke ends it.</p>`}
    </div>
    ${locked ? '<p class="room-note">This is another admin\'s account, so it can only be viewed here.</p>' : `
    <div class="adm-card adm-actions">
      <div class="adm-card-head">Manage</div>
      <label class="room-label">Username</label>
      <div class="adm-row"><input id="admRename" class="room-input" value="${esc(a.username)}" maxlength="24">
        <button class="act" onclick="adminRename(this, ${a.account_id})">Rename</button></div>
      <label class="room-label">Set a new password</label>
      <div class="adm-row"><input id="admPassword" class="room-input" type="text" placeholder="At least 8 characters" autocomplete="off">
        <button class="act" onclick="adminPassword(this, ${a.account_id})">Set password</button></div>
      <p class="room-note">Players can reset by email; this is for one who can't reach their inbox. Other devices are signed out on their next page load.</p>
      <label class="room-label">Email</label>
      <div class="adm-row"><input id="admEmail" class="room-input" value="${esc(a.email)}" maxlength="254" autocomplete="off">
        <button class="act" onclick="adminEmail(this, ${a.account_id}, false)">Change</button>
        <button class="act" onclick="adminEmail(this, ${a.account_id}, true)">Change and verify</button></div>
      ${a.email_verified_at ? '' : `<div class="adm-row"><button class="act" onclick="adminVerify(this, ${a.account_id})">Mark email verified</button></div>`}
      <p class="room-note">Signing in needs a confirmed email. Verify by hand only when you're sure the address is theirs.</p>
      <div class="adm-row adm-danger">
        ${a.kit ? `<button class="act minor" onclick="adminClearKit(this, ${a.account_id})">Remove team kit</button>` : ''}
        ${self ? '' : `<button class="act minor adm-del" onclick="adminDelete(this, ${a.account_id}, '${esc(a.username)}')">Delete account</button>`}
      </div>
    </div>`}`;
}

async function adminPost(ctrl, path, body, method){
  let ok = false;
  await busyClick(ctrl, null, async () => {
    try {
      await api(path, {method: method || 'POST', headers: JSON_HEADERS,
                       body: body ? JSON.stringify(body) : undefined});
      ok = true;
    } catch(e){ slip(e.message); }
  });
  return ok;
}

async function refreshAfterChange(id){
  ADM.loaded = {overview: true};
  loadAccounts();
  if (id != null) openAccount(id);
}

async function adminRename(ctrl, id){
  const username = $('#admRename').value.trim();
  if (await adminPost(ctrl, `/api/admin/accounts/${id}/username`, {username})){
    slip('Renamed to @' + username);
    if (ME && ME.account_id === id){ loadMe(); }
    refreshAfterChange(id);
  }
}

async function adminPassword(ctrl, id){
  const password = $('#admPassword').value;
  if (password.length < 8){ slip('A password needs at least 8 characters.'); return; }
  if (await adminPost(ctrl, `/api/admin/accounts/${id}/password`, {password})){
    $('#admPassword').value = '';
    slip('Password set.');
  }
}

async function adminVerify(ctrl, id){
  if (!confirm('Mark this email as verified? Only if you are sure it belongs to this player.')) return;
  if (await adminPost(ctrl, `/api/admin/accounts/${id}/verify`)){
    slip('Email marked verified.');
    refreshAfterChange(id);
  }
}

async function adminEmail(ctrl, id, verified){
  const email = $('#admEmail').value.trim();
  if (await adminPost(ctrl, `/api/admin/accounts/${id}/email`, {email, verified})){
    slip(verified ? 'Email changed and verified.' : 'Email changed; the player must confirm it.');
    refreshAfterChange(id);
  }
}

async function adminClearKit(ctrl, id){
  if (!confirm('Remove this account\'s team kit (name, monogram and colour)?')) return;
  if (await adminPost(ctrl, `/api/admin/accounts/${id}/clear-kit`)){
    slip('Kit removed.');
    refreshAfterChange(id);
  }
}

async function adminGrantPass(ctrl, id, username){
  const sel = $('#admGrantKind');
  const kind = sel.value, name = sel.options[sel.selectedIndex].text;
  if (!confirm(`Turn on ${name} for @${username}, starting today, with no payment?`)) return;
  if (await adminPost(ctrl, `/api/admin/accounts/${id}/pass`, {kind, note: $('#admGrantNote').value})){
    slip('Pass granted to @' + username);
    refreshAfterChange(id);
  }
}

async function adminRevokePass(ctrl, id, passId, username){
  const note = prompt(`Revoke this pass for @${username}? It ends today. A short note they will see:`, '');
  if (note === null) return;
  if (await adminPost(ctrl, `/api/admin/payments/${passId}/revoke`, {note})){
    slip('Pass revoked.');
    refreshAfterChange(id);
  }
}

async function adminDelete(ctrl, id, username){
  const typed = prompt(`This permanently deletes @${username}, every game they saved and every daily they played. It cannot be undone.\n\nType the username to confirm:`);
  if (typed == null) return;
  if (typed.trim() !== username){ slip('The username did not match, so nothing was deleted.'); return; }
  if (await adminPost(ctrl, `/api/admin/accounts/${id}`, null, 'DELETE')){
    slip('Deleted @' + username);
    closeAccount();
    refreshAfterChange(null);
  }
}

// --- the daily ---------------------------------------------------------------------------

async function loadDaily(){
  const input = $('#adminDailyDate');
  const el = $('#adminDaily');
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const d = await api('/api/admin/daily' + (input.value ? '?date=' + input.value : ''));
    if (!input.value) input.value = d.challenge_date;
    const rows = d.board.map((r, i) => `<tr>
      <td class="adm-dim">${i + 1}</td>
      <td><a href="#" onclick="openAccount(${r.account_id});return false"><b>${esc(r.username)}</b></a></td>
      <td>${r.objective_met ? '<span class="adm-ok">met</span>' : '<span class="adm-dim">missed</span>'}</td>
      <td>${r.margin}</td><td>+${r.bonus_points}</td><td>${when(r.completed_at)}</td>
      <td><button class="act minor" onclick="adminRemoveDaily(this, '${esc(d.challenge_date)}', ${r.account_id}, '${esc(r.username)}')">Remove</button></td>
    </tr>`).join('');
    el.innerHTML = `
      <div class="adm-card">
        <div class="adm-card-head">${esc(d.challenge_date)}<em>${d.board.length} played</em></div>
        <p>${d.scenario ? esc(d.scenario) : '<span class="adm-dim">Nobody opened the daily on this day, so no challenge was generated.</span>'}</p>
      </div>
      ${rows ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>#</th><th>Player</th><th>Objective</th><th>Margin</th><th>Bonus</th><th>Finished</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
             : '<p class="adm-empty">No results for this day.</p>'}
      <p class="room-note">Removing a result takes it off the board and lets that player play the day again.</p>`;
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

async function adminRemoveDaily(ctrl, date, id, username){
  if (!confirm(`Remove @${username}'s result for ${date}? They will be able to play that day again.`)) return;
  if (await adminPost(ctrl, `/api/admin/daily/${date}/${id}`, null, 'DELETE')){
    slip('Result removed.');
    loadDaily();
  }
}

// --- the puzzles [A195] -------------------------------------------------------------------

const PZ_LABELS = {bingo: 'Bingo', guess: 'Guess the Player', xi: 'Name the XI', common: 'Common Ground', trio: 'Three to Make'};

function puzzleResult(game, r){
  if (game === 'guess') return r.solved ? `solved in ${r.guesses ?? '?'}` : 'missed';
  if (game === 'trio') return r.distance == null ? 'no trio' : r.distance === 0 ? 'exact' : `${r.distance} off`;
  if (game === 'common') {
    const t = r.elapsed_ms == null ? '' : ` · ${Math.floor(r.elapsed_ms / 60000)}:${String(Math.floor(r.elapsed_ms / 1000) % 60).padStart(2, '0')}`;
    return `${r.found ?? 0}/${r.total ?? '?'} found${r.wrong ? `, ${r.wrong} wrong` : ''}${t}`;
  }
  return `${r.found ?? 0}/${r.total ?? '?'}${r.wrong ? `, ${r.wrong} wrong` : ''}${r.solved ? ' · solved' : ''}`;
}

async function loadPuzzles(){
  const game = $('#adminPuzzleGame').value, input = $('#adminPuzzleDate');
  const el = $('#adminPuzzles');
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const d = await api(`/api/admin/puzzles?game=${game}` + (input.value ? '&date=' + input.value : ''));
    if (!input.value) input.value = d.day;
    const rows = d.board.map(r => `<tr>
      <td class="adm-dim">${r.rank}</td>
      <td><a href="#" onclick="openAccount(${r.account_id});return false"><b>${esc(r.username)}</b></a></td>
      <td>${esc(puzzleResult(game, r))}</td>
      <td>${fmtNum(r.score)}</td><td>${r.bonus ? '+' + r.bonus : '–'}</td><td><b>${fmtNum(r.points)}</b></td>
      <td>${when(r.finished_at)}</td>
      <td><button class="act minor" onclick="adminRemovePuzzle(this, '${game}', '${esc(d.day)}', ${r.account_id}, '${esc(r.username)}')">Remove</button></td>
    </tr>`).join('');
    el.innerHTML = `
      <div class="adm-card">
        <div class="adm-card-head">${esc(PZ_LABELS[game])} · ${esc(d.day)}<em>${d.board.length} finished${d.running ? ` · ${d.running} still on the clock` : ''}</em></div>
        ${game === 'guess' ? '' : `<p class="adm-dim">${fmtNum(d.voters)} voter${d.voters === 1 ? '' : 's'} counted toward rarity, signed in or not.</p>`}
      </div>
      ${rows ? `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>#</th><th>Player</th><th>Result</th><th>Score</th><th>Rarity</th><th>Points</th><th>Finished</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
             : '<p class="adm-empty">Nobody signed in has finished this puzzle on this day.</p>'}
      <p class="room-note">Removing a result takes it off the board with its rarity picks, and lets that player play the puzzle again while it is still open (today, or yesterday's).</p>`;
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

async function adminRemovePuzzle(ctrl, game, date, id, username){
  if (!confirm(`Remove @${username}'s ${PZ_LABELS[game]} result for ${date}?`)) return;
  if (await adminPost(ctrl, `/api/admin/puzzles/${game}/${date}/${id}`, null, 'DELETE')){
    slip('Result removed.');
    loadPuzzles();
  }
}

// --- rooms ---------------------------------------------------------------------------

async function loadRooms(){
  const el = $('#adminRooms');
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const {rooms} = await api('/api/admin/rooms');
    if (!rooms.length){ el.innerHTML = '<p class="adm-empty">No rooms right now.</p>'; return; }
    el.innerHTML = `<div class="adm-scroll"><table class="adm-table">
      <thead><tr><th>Code</th><th>Game</th><th>Status</th><th>Players</th><th>Active</th><th></th></tr></thead>
      <tbody>${rooms.map(r => `<tr>
        <td><b class="adm-mono">${esc(r.code)}</b>${r.is_open ? ' <span class="adm-tag">open</span>' : ''}</td>
        <td>${esc(r.game)} · ${esc(r.format)}</td>
        <td>${esc(r.status)}</td>
        <td>${r.players.map(esc).join(', ') || '–'}${r.cpu_seats ? ` <span class="adm-dim">+${r.cpu_seats} CPU</span>` : ''}</td>
        <td>${when(r.updated_at)}</td>
        <td><button class="act minor" onclick="adminDeleteRoom(this, '${esc(r.code)}')">Close</button></td>
      </tr>`).join('')}</tbody></table></div>
      <p class="room-note">Closing a room deletes it for everybody in it; their pages return home.</p>`;
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

async function adminDeleteRoom(ctrl, code){
  if (!confirm(`Close room ${code} for everybody in it?`)) return;
  if (await adminPost(ctrl, `/api/admin/rooms/${code}`, null, 'DELETE')){
    slip('Room ' + code + ' closed.');
    loadRooms();
  }
}

// --- payments [A305] ---------------------------------------------------------------------
// A claim is a UTR a player says they paid with. Match it, and the reference in the UPI
// note, against your own UPI app's payments before approving: approving is what starts the
// pass, and nothing else checks that the money arrived.

async function loadPayments(){
  const el = $('#adminPayments');
  const status = $('#adminPayStatus').value;
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const d = await api('/api/admin/payments?status=' + encodeURIComponent(status));
    const sold = Object.entries(d.sold).map(([k, n]) => `${esc(k)} ${n}`).join(' · ');
    if (!d.claims.length){
      el.innerHTML = `<p class="adm-empty">Nothing here. Sold or waiting: ${sold}.</p>`;
      return;
    }
    el.innerHTML = `<div class="adm-scroll"><table class="adm-table">
      <thead><tr><th>Player</th><th>Pass</th><th>Amount</th><th>Reference</th><th>UTR</th><th>Paid</th><th></th></tr></thead>
      <tbody>${d.claims.map(c => {
        const o = c.order;
        const acts = status === 'pending'
          ? `<button class="act lead minor" onclick="payDecide(this, ${o.pass_id}, 'approve', '${esc(c.username)}', ${o.rupees}, '${esc(o.utr)}')">Approve</button>
             <button class="act minor" onclick="payDecide(this, ${o.pass_id}, 'reject', '${esc(c.username)}', ${o.rupees}, '${esc(o.utr)}')">Reject</button>`
          : status === 'approved'
          ? `<button class="act minor" onclick="payDecide(this, ${o.pass_id}, 'revoke', '${esc(c.username)}', ${o.rupees}, '${esc(o.utr)}')">Revoke</button>`
          : '';
        return `<tr>
          <td><b>@${esc(c.username)}</b><div class="adm-dim">${esc(c.email)} · #${c.account_id}</div></td>
          <td>${esc(o.name)}${o.ends_on ? `<div class="adm-dim">to ${esc(o.ends_on)}</div>` : ''}</td>
          <td>₹${o.rupees}</td>
          <td><b class="adm-mono">${esc(o.reference)}</b></td>
          <td><span class="adm-mono">${esc(o.utr)}</span></td>
          <td>${when(c.claimed_at)}${o.note_from_admin ? `<div class="adm-dim">${esc(o.note_from_admin)}</div>` : ''}</td>
          <td>${acts}</td></tr>`;
      }).join('')}</tbody></table></div>
      <p class="room-note">Approve only after you have found the payment in your UPI app: the
        amount, the UTR, and the reference in its note. Sold or waiting: ${sold}.</p>`;
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

async function payDecide(ctrl, passId, action, username, amount, utr){
  let body = null;
  if (action === 'approve'){
    if (!confirm(`Start @${username}'s pass?\n\nOnly if you have received ₹${amount} with UTR ${utr}.`)) return;
  } else {
    const what = action === 'reject' ? 'Reject this claim' : 'Revoke this pass (for a refund)';
    const note = prompt(`${what} for @${username}. A short note they will see:`, '');
    if (note === null) return;
    body = {note};
  }
  if (await adminPost(ctrl, `/api/admin/payments/${passId}/${action}`, body)){
    slip({approve: 'Pass started.', reject: 'Claim rejected.', revoke: 'Pass revoked.'}[action]);
    loadPayments();
  }
}

// --- boot ------------------------------------------------------------------------------

async function boot(){
  loadMeta().then(renderDeckStats).catch(() => {});
  const me = loadMe().catch(() => null);
  try {
    await loadOverview();
  } catch(e){
    await me;
    $('#adminDenied').classList.remove('hide');
    if (e.status !== 404) slip(e.message);
    return;
  }
  await me;
  ADM.loaded.overview = true;
  $('#adminBody').classList.remove('hide');
  const tab = location.hash.slice(1);
  if (['accounts', 'daily', 'puzzles', 'rooms', 'payments', 'reports'].includes(tab)) adminTab(tab);
}

boot();

// --- sponsors [A337] ---------------------------------------------------------------------
//
// Bookings, their numbers and the enquiries from /sponsor. Times are entered in this
// browser's own time and sent as UTC; the server decides what is running.

const SP_ADM = {bookings: []};

function spLocal(iso){            // an ISO time as a datetime-local value in this browser's zone
  const d = new Date(iso), pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function spWhen(iso){ return esc(new Date(iso).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'})); }

async function loadSponsors(){
  const el = $('#adminSponsors'), enq = $('#adminEnquiries');
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const d = await api('/api/admin/sponsors');
    SP_ADM.bookings = d.bookings;
    el.innerHTML = !d.bookings.length ? '<p class="adm-empty">No bookings yet.</p>' :
      `<div class="adm-scroll"><table class="adm-table">
      <thead><tr><th>Sponsor</th><th>Runs</th><th>Views</th><th>Clicks</th><th></th></tr></thead>
      <tbody>${d.bookings.map(b => {
        const state = b.cancelled ? 'cancelled' : b.booking_id === d.running ? 'running now'
          : new Date(b.ends_at) < new Date() ? 'ended' : 'booked';
        return `<tr>
          <td><b>${esc(b.name)}</b><div class="adm-dim">${esc(state)} · #${b.booking_id}</div></td>
          <td>${spWhen(b.starts_at)}<div class="adm-dim">to ${spWhen(b.ends_at)}</div></td>
          <td>${b.views}</td><td>${b.clicks}</td>
          <td><button class="act minor" onclick="spReport(this, ${b.booking_id})">Report</button>
            ${b.cancelled ? '' : `<button class="act minor" onclick="spEdit(${b.booking_id})">Edit</button>
            <button class="act minor" onclick="spCancel(this, ${b.booking_id}, '${esc(b.name)}')">Cancel</button>`}</td></tr>`;
      }).join('')}</tbody></table></div>`;
    enq.innerHTML = !d.enquiries.length ? '<p class="adm-empty">None yet.</p>' :
      `<div class="adm-scroll"><table class="adm-table">
      <thead><tr><th>From</th><th>Message</th><th>When</th><th></th></tr></thead>
      <tbody>${d.enquiries.map(q => `<tr${q.handled ? ' class="adm-dim"' : ''}>
        <td><b>${esc(q.brand)}</b><div class="adm-dim">${esc(q.name)} · <a href="mailto:${esc(q.email)}">${esc(q.email)}</a></div>
          ${q.website ? `<div class="adm-dim">${esc(q.website)}</div>` : ''}</td>
        <td class="sp-admin-msg">${esc(q.message) || '–'}</td>
        <td>${when(q.created_at)}</td>
        <td><button class="act minor" onclick="spHandled(this, ${q.enquiry_id}, ${!q.handled})">${q.handled ? 'Reopen' : 'Done'}</button></td></tr>`).join('')}
      </tbody></table></div>`;
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

function spResetForm(){
  $('#spAdminForm').reset();
  $('#spEditId').value = '';
  $('#spADropRow').classList.add('hide');
  $('#spFormTitle').textContent = 'New booking';
}

function spEdit(id){
  const b = SP_ADM.bookings.find(x => x.booking_id === id);
  if (!b) return;
  $('#spEditId').value = id;
  $('#spAName').value = b.name; $('#spAUrl').value = b.url;
  $('#spATagline').value = b.tagline; $('#spACta').value = b.cta;
  $('#spAColour').value = b.colour;
  $('#spAStart').value = spLocal(b.starts_at); $('#spAEnd').value = spLocal(b.ends_at);
  $('#spALogo').value = ''; $('#spADrop').checked = false;
  $('#spADropRow').classList.toggle('hide', !b.logo_version);
  $('#spFormTitle').textContent = `Edit booking #${id}`;
  $('#spAdminForm').scrollIntoView({behavior: 'smooth', block: 'start'});
}

function spFileB64(file){
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result).split(',')[1] || '');
    r.onerror = () => rej(new Error('That logo could not be read'));
    r.readAsDataURL(file);
  });
}

async function spSave(ev){
  ev.preventDefault();
  const id = $('#spEditId').value, file = $('#spALogo').files[0];
  let logo = null;
  try { if (file) logo = await spFileB64(file); } catch(e){ slip(e.message); return; }
  const body = {
    name: $('#spAName').value, url: $('#spAUrl').value.trim(),
    tagline: $('#spATagline').value, cta: $('#spACta').value, colour: $('#spAColour').value,
    starts_at: new Date($('#spAStart').value).toISOString(),
    ends_at: new Date($('#spAEnd').value).toISOString(),
    logo, drop_logo: $('#spADrop').checked,
  };
  if (await adminPost($('#spASave'), id ? `/api/admin/sponsors/${id}` : '/api/admin/sponsors', body)){
    slip(id ? 'Booking changed' : 'Booking saved');
    spResetForm();
    loadSponsors();
  }
}

async function spCancel(ctrl, id, name){
  if (!confirm(`Cancel the booking for ${name}? It stops showing within a minute.`)) return;
  if (await adminPost(ctrl, `/api/admin/sponsors/${id}/cancel`)) loadSponsors();
}

async function spHandled(ctrl, id, handled){
  if (await adminPost(ctrl, `/api/admin/sponsor-enquiries/${id}`, {handled})) loadSponsors();
}

async function spReport(ctrl, id){
  const el = $('#adminSponsorReport');
  el.innerHTML = '<p class="adm-empty">Loading…</p>';
  try {
    const r = await api(`/api/admin/sponsors/${id}/report`);
    const pages = ['puzzles', 'bingo', 'guess', 'common', 'xi', 'trio'];
    el.innerHTML = `<h3 class="adm-h">${esc(r.booking.name)}: ${r.views} views, ${r.clicks} clicks</h3>
      ${!r.days.length ? '<p class="adm-empty">Nothing counted yet.</p>' : `<div class="adm-scroll"><table class="adm-table">
      <thead><tr><th>Day (UTC)</th><th>Views</th><th>Clicks</th>${pages.map(p => `<th>${p}</th>`).join('')}<th>Finished a puzzle</th></tr></thead>
      <tbody>${r.days.map(d => `<tr><td>${esc(d.day)}</td><td>${d.views}</td><td>${d.clicks}</td>
        ${pages.map(p => { const x = d.pages[p]; return `<td>${x ? `${x.views} / ${x.clicks}` : '–'}</td>`; }).join('')}
        <td>${d.finishers}</td></tr>`).join('')}</tbody></table></div>`}
      <p class="room-note">A view is a browser that saw the slot that day on that page, reported by
        the browser itself, so a script could inflate it. "Finished a puzzle" counts signed-in
        results and signed-out rarity picks; a signed-out Guess the Player finish is recorded
        nowhere, so it is a floor.</p>`;
    el.scrollIntoView({behavior: 'smooth', block: 'start'});
  } catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; }
}

// --- player reports [A344] -----------------------------------------------------------

const REPORT_LABELS = {name: 'Offensive username', kit: 'Offensive team kit', cheating: 'Cheating', other: 'Something else'};

async function loadReports(){
  const el = $('#adminReports');
  const handled = $('#admReportsHandled').checked;
  let rows;
  try { rows = await api('/api/admin/reports' + (handled ? '?handled=true' : '')); }
  catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; return; }
  if (!rows.length){ el.innerHTML = `<p class="adm-empty">${handled ? 'No closed reports.' : 'No open reports.'}</p>`; return; }
  el.innerHTML = `<div class="adm-scroll"><table class="adm-table"><thead><tr><th>When</th><th>Player</th><th>Reason</th><th>Note</th><th>From</th><th></th></tr></thead><tbody>${
    rows.map(r => `<tr>
      <td>${esc(new Date(r.created_at).toLocaleString())}</td>
      <td><a href="#" onclick="openAccount(${r.reported_id});return false">@${esc(r.reported)}</a></td>
      <td>${esc(REPORT_LABELS[r.reason] || r.reason)}</td>
      <td>${esc(r.note || '–')}</td>
      <td>@${esc(r.reporter)}</td>
      <td>${r.handled_at ? 'Closed' : `<button class="act minor" onclick="adminHandleReport(this, ${r.report_id})">Close</button>`}</td>
    </tr>`).join('')}</tbody></table></div>`;
}

async function adminHandleReport(ctrl, id){
  if (await adminPost(ctrl, `/api/admin/reports/${id}/handle`)){
    slip('Report closed.');
    loadReports();
  }
}

// --- Predict the Auction [A379] -------------------------------------------------------

async function loadPredict(){
  const el = $('#adminPredict');
  let d;
  try { d = await api('/api/admin/predict'); }
  catch(e){ el.innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; return; }
  $('#admPredictLock').value = d.lock_at;
  const flags = r => [r.admin ? 'admin' : '', r.founder ? 'has Founder' : ''].filter(Boolean).join(', ');
  const head = `<p>${d.entries} entries, ${d.counted} counted toward the minimum (more than ${d.min_entries} needed).
    Prizes <b>${d.prize_on ? 'on' : 'off'}</b>. ${d.locked ? 'Closed' : 'Open'} until ${esc(new Date(d.lock_at).toLocaleString())}.
    ${d.results_at ? 'Results loaded ' + esc(new Date(d.results_at).toLocaleString()) + '.' : 'No results yet.'}</p>`;
  if (!d.rows.length){ el.innerHTML = head + '<p class="adm-empty">No entries yet.</p>'; return; }
  const scored = d.rows.length && d.rows[0].rank !== undefined;
  el.innerHTML = head + `<div class="adm-scroll"><table class="adm-table"><thead><tr>${scored ? '<th>#</th><th>Points</th><th>Sold, out by</th>' : ''}<th>Player</th><th></th><th>Prize</th></tr></thead><tbody>${
    d.rows.map(r => `<tr>${scored ? `<td>${r.rank}</td><td>${r.points}</td><td>${r.sold_off}</td>` : ''}
      <td><a href="#" onclick="openAccount(${r.account_id});return false">@${esc(r.name)}</a></td>
      <td>${esc(flags(r))}</td><td>${r.prize ? '<b>Founder Pass</b>' : ''}</td></tr>`).join('')}</tbody></table></div>`;
}

async function adminPredictLock(ctrl){
  const at = $('#admPredictLock').value.trim();
  if (await adminPost(ctrl, '/api/admin/predict/lock', {at})){ slip('Moved.'); loadPredict(); }
}
