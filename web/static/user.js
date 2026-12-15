// [A344] A player's page, /u/<username>. Anybody sees the name and kit; two players who
// follow each other also see each other's career card and their record in rooms.

const UP_NAME = decodeURIComponent(location.pathname.replace(/^\/u\//, '').replace(/\/+$/, ''));
let UP = null;

function upStat(n, label){
  return `<div><b>${Number(n || 0).toLocaleString('en-IN')}</b><span>${esc(label)}</span></div>`;
}

function upLeaders(list, unit){
  if (!list || !list.length) return '<p class="adm-empty">None yet.</p>';
  return '<ol class="up-leaders">' + list.map(l =>
    `<li><span>${esc(l.name)}</span><b>${l.total} ${unit}</b></li>`).join('') + '</ol>';
}

function upActions(p){
  if (!p.signed_in)
    return `<button class="act lead" onclick="openAuthModal('login')">Sign in to follow</button>`;
  if (p.you) return `<a class="act" href="/profile">Your profile</a>`;
  if (p.you_blocked)
    return `<button class="act" onclick="upBlock(this, false)">Unblock</button>`;
  return `${p.you_follow
      ? `<button class="act" onclick="upFollow(this, false)">Following ✓</button>`
      : `<button class="act lead" onclick="upFollow(this, true)">${p.follows_you ? 'Follow back' : 'Follow'}</button>`}
    <button class="act minor" onclick="upBlock(this, true)">Block</button>
    <button class="act minor" onclick="upToggleReport()">Report</button>`;
}

function upCardHtml(p){
  const c = p.card;
  if (!c){
    if (!p.signed_in || p.you_blocked) return '';
    return `<div class="up-note">Follow each other to see each other's career card and your record
      in rooms.${p.you_follow ? ` You follow ${esc(p.username)}; it shows once they follow you back.` : ''}</div>`;
  }
  const r = p.rivalry;
  const rivalry = !r ? '' : r.games
    ? `<div class="up-rival"><div class="pf-head">You against ${esc(p.username)}</div>
        <div class="up-rival-line"><b>${r.won}</b><span>won</span><b>${r.lost}</b><span>lost</span>${r.drawn ? `<b>${r.drawn}</b><span>drawn</span>` : ''}</div>
        <p class="room-note">${r.games} room game${r.games === 1 ? '' : 's'} you both saved. Whoever finished higher wins it.${r.estimated
          ? ` ${r.estimated} played before finishing places were recorded ${r.estimated === 1 ? 'was' : 'were'} decided by the title, then matches won.` : ''}</p></div>`
    : `<div class="up-rival"><div class="pf-head">You against ${esc(p.username)}</div>
        <p class="room-note">No room game you both saved yet. <a href="/rooms">Start a room</a> and play one.</p></div>`;
  return `<div class="pf-panel">
      <div class="pf-head">${p.you ? 'Your card' : 'Career card'}</div>
      <div class="pf-stats">
        ${upStat(c.games_played, 'Games')}${upStat(c.titles_won, 'Titles')}${upStat(c.matches_won, 'Matches won')}
      </div>
      <div class="pf-stats">
        ${upStat(c.solo_titles, 'Solo titles')}${upStat(c.friend_titles, 'Room titles')}${upStat(c.total_runs, 'Runs')}
      </div>
      <div class="pf-split">
        <div><div class="pf-head">Top batters</div>${upLeaders(c.top_batters, 'runs')}</div>
        <div><div class="pf-head">Top bowlers</div>${upLeaders(c.top_bowlers, 'wkts')}</div>
      </div>
    </div>${rivalry}`;
}

function upRender(){
  const p = UP;
  document.title = `${p.username} · Fine Leg XI`;
  const side = {short: p.username, name: p.username, kit: p.kit};
  $('#upBody').innerHTML = `
    <div class="mr up-hero">
      ${sideBadge(side, 'up-badge')}
      <div class="up-who">
        <div class="over-line">Player</div>
        <h1 class="up-name">${esc(p.username)}</h1>
        ${p.kit ? `<div class="up-team">${esc(p.kit.name)}</div>` : ''}
        <div class="up-tags">${p.follows_you ? '<span class="up-tag">Follows you</span>' : ''}${p.mutual ? '<span class="up-tag gold">You follow each other</span>' : ''}${p.you_blocked ? '<span class="up-tag warn">Blocked</span>' : ''}</div>
      </div>
      <div class="actions up-actions">${upActions(p)}</div>
    </div>
    <div class="up-report hide" id="upReport">
      <label class="room-label" for="upReason">Why are you reporting ${esc(p.username)}?</label>
      <select id="upReason" class="room-input">${REPORT_REASONS.map(([k, l]) => `<option value="${k}">${l}</option>`).join('')}</select>
      <input id="upNote" class="room-input" maxlength="300" placeholder="Anything we should know (optional)" style="margin-top:10px">
      <div class="actions" style="margin-top:12px"><button class="act lead" onclick="upReport(this)">Send report</button></div>
      <p class="room-note">Reports go to the site's admin and are never shown to the player.</p>
    </div>
    ${upCardHtml(p)}${upAchievementsHtml(p)}`;
}

// [A388] Achievements from the Hall of Fame: yours, or a mutual follow's. The server sends none
// to anybody else, and none for an admin.
function upAchievementsHtml(p){
  const list = p.achievements || [];
  if (!p.card) return '';
  const head = `<div class="pf-head">Achievements <a class="pf-link" href="/hall-of-fame">Hall of Fame →</a></div>`;
  if (!list.length)
    return `<div class="pf-panel">${head}<p class="room-note">No achievements yet.</p></div>`;
  return `<div class="pf-panel">${head}<div class="hfm-chips">${list.map(a =>
    `<span class="hfm-chip" title="${esc(a.blurb)}"><span class="hfm-medal ${a.tier}"></span>${esc(a.name)}</span>`).join('')}</div></div>`;
}

async function upLoad(){
  try {
    UP = await api('/api/players/' + encodeURIComponent(UP_NAME));
    upRender();
  } catch(e){
    $('#upBody').innerHTML = `<div class="mr up-hero"><div class="up-who"><div class="over-line">Player</div>
      <h1 class="up-name">No such player</h1><p>There's no player called ${esc(UP_NAME)}.</p></div></div>`;
  }
}

async function upFollow(ctrl, on){
  await busyClick(ctrl, null, async () => {
    try { await socialFollow(UP.username, on); await upLoad(); } catch(e){ slip(e.message); }
  });
}

async function upBlock(ctrl, on){
  if (on && !confirm(`Block ${UP.username}? You'll stop following each other, and they won't be able to see this page or follow you.`)) return;
  await busyClick(ctrl, null, async () => {
    try { await socialBlock(UP.username, on); await upLoad(); slip(on ? 'Blocked.' : 'Unblocked.'); }
    catch(e){ slip(e.message); }
  });
}

function upToggleReport(){ $('#upReport').classList.toggle('hide'); }

async function upReport(ctrl){
  await busyClick(ctrl, 'Sending…', async () => {
    try {
      const r = await socialReport(UP.username, $('#upReason').value, $('#upNote').value.trim());
      $('#upReport').classList.add('hide');
      slip(r.already ? 'You already reported this player; it is with the admin.' : 'Report sent. Thank you.');
    } catch(e){ slip(e.message); }
  });
}

function boot(){
  loadMeta().then(renderDeckStats).catch(() => {});
  loadMe().catch(() => {});
  upLoad();
}

document.addEventListener('signedin', upLoad);
boot();
