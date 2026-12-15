// The Hall of Fame [A388]: every board's top five, where you stand, and the achievements.
// Everything shown is the server's: ranks, values and the words for what it takes to reach the
// top five come back worded (web/hall_of_fame.py), so this file only draws them.

let HOF = {period: 'all', data: null, me: null};

const HOF_TIER_LABEL = {bronze: 'Bronze', silver: 'Silver', gold: 'Gold'};
const HOF_MEDAL = {1: 'gold', 2: 'silver', 3: 'bronze'};

function hofPeriodFromUrl(){
  return new URLSearchParams(location.search).get('period') === 'month' ? 'month' : 'all';
}

function hofPick(period){
  if (period === HOF.period) return;
  HOF.period = period;
  const url = new URL(location.href);
  if (period === 'month') url.searchParams.set('period', 'month'); else url.searchParams.delete('period');
  history.replaceState(null, '', url);
  hofLoad();
}

function hofWho(row, cls){
  const side = {short: row.username, name: row.username, kit: row.kit};
  return `${sideBadge(side, cls)}<span class="hfm-name">${playerLink(row.username)}</span>`;
}

function hofRowHtml(r, unit){
  const you = ME && ME.username === r.username;
  const label = r.label ? `<span class="hfm-label">${esc(r.label)}</span>` : '';
  const detail = r.detail ? `<span class="hfm-detail">${esc(r.detail)}</span>` : '';
  return `<div class="hfm-row${you ? ' you' : ''}${HOF_MEDAL[r.rank] ? ' ' + HOF_MEDAL[r.rank] : ''}">
    <span class="hfm-rank">${r.rank}</span>
    ${hofWho(r, 'pzb-badge')}${you ? ' <em class="hfm-you">you</em>' : ''}
    <span class="hfm-sub">${label}${detail}</span>
    <b class="hfm-val">${esc(r.shown)}</b></div>`;
}

function hofBoardHtml(b){
  const rows = b.rows.length ? b.rows.map(r => hofRowHtml(r, b.unit)).join('')
    : `<div class="pzb-empty">${HOF.period === 'month' ? 'Nobody on this board this month yet.' : 'Nobody on this board yet.'}</div>`;
  return `<div class="hfm-board" id="hof-${b.key}">
    <div class="hfm-board-head"><span>${esc(b.title)}</span><em>${b.of ? b.of + ' ranked' : ''}</em></div>
    <p class="hfm-blurb">${esc(b.blurb)}</p>${rows}</div>`;
}

function hofSectionsHtml(d){
  return d.sections.map(s => `
    <h2 class="pz-h2">${esc(s.title)}</h2>
    <p class="hfm-section-blurb">${esc(s.blurb)}</p>
    <div class="hfm-grid">${s.boards.map(hofBoardHtml).join('')}</div>`).join('');
}

function hofMedal(tier){
  return `<span class="hfm-medal ${tier}" title="${HOF_TIER_LABEL[tier] || tier}"></span>`;
}

function hofAchCard(a, mine){
  const got = mine && mine[a.key];
  const pct = Math.round(a.share * 100);
  const who = a.first.length
    ? `<span class="hfm-ach-who">First: ${a.first.map(p => playerLink(p.username)).join(', ')}</span>` : '';
  return `<div class="hfm-ach ${a.tier}${got ? ' got' : ''}${a.holders ? '' : ' none'}">
    ${hofMedal(a.tier)}
    <div class="hfm-ach-body"><b>${esc(a.name)}</b>${got ? ' <em class="hfm-you">yours</em>' : ''}
      <span class="hfm-ach-blurb">${esc(a.blurb)}</span>
      <span class="hfm-ach-share"><i style="width:${Math.max(pct, a.holders ? 3 : 0)}%"></i></span>
      <span class="hfm-ach-count">${a.holders ? `${a.holders} player${a.holders === 1 ? '' : 's'} · ${pct}%` : 'Nobody yet'}</span>
      ${who}</div></div>`;
}

function hofDate(iso){
  const d = new Date(iso + 'T00:00:00Z');
  return d.toLocaleDateString('en-GB', {day: 'numeric', month: 'short', timeZone: 'UTC'});
}

function hofAchievementsHtml(d){
  const mine = {};
  (HOF.me && HOF.me.achievements || []).forEach(a => { mine[a.key] = a.on; });
  const byKey = Object.fromEntries(d.achievements.map(a => [a.key, a]));
  const rarest = d.rarest.length ? `<h3 class="hfm-h3">Rarest</h3>
    <div class="hfm-ach-grid">${d.rarest.map(k => hofAchCard(byKey[k], mine)).join('')}</div>` : '';
  const recent = d.recent.length ? `<h3 class="hfm-h3">Recently earned</h3>
    <div class="hfm-recent">${d.recent.map(r => `<div class="hfm-recent-row">${hofMedal(r.tier)}
      ${hofWho(r, 'pzb-badge')}<span class="hfm-recent-what">${esc(r.name)}</span>
      <em>${hofDate(r.on)}</em></div>`).join('')}</div>` : '';
  const groups = [];
  d.achievements.forEach(a => {
    let g = groups.find(x => x.name === a.group);
    if (!g) groups.push(g = {name: a.group, items: []});
    g.items.push(a);
  });
  const all = `<h3 class="hfm-h3">Every achievement</h3>` + groups.map(g => `
    <div class="hfm-group"><div class="hfm-group-name">${esc(g.name)}</div>
      <div class="hfm-ach-grid">${g.items.map(a => hofAchCard(a, mine)).join('')}</div></div>`).join('');
  return {rarest, recent, all};
}

function hofMeHtml(){
  if (!ME || !ME.account_id){
    return `<div class="hfm-me-card"><b>Where do you stand?</b>
      <span>Sign in to see your place on every board, even outside the top five, and what it takes to get in.</span>
      <button class="act" onclick="openAuthModal('login')">Sign in</button></div>`;
  }
  const m = HOF.me;
  if (!m) return `<div class="hfm-me-card"><span>Finding where you stand…</span></div>`;
  if (m.state === 'admin')
    return `<div class="hfm-me-card"><b>You're an admin.</b><span>Admins are kept off the Hall of Fame.</span></div>`;
  if (m.state === 'hidden')
    return `<div class="hfm-me-card"><b>You're keeping yourself off the Hall of Fame.</b>
      <span>You have ${m.achievements.length} of ${m.total} achievements.</span>
      <button class="act" onclick="hofSetHidden(this, false)">Put me back on</button></div>`;
  const ranked = m.boards.filter(b => b.rank != null);
  const inTop = ranked.filter(b => b.rank <= (HOF.data ? HOF.data.top : 5)).length;
  const row = b => `<a class="hfm-me-row${b.rank != null && b.rank <= 5 ? ' in' : ''}" href="#hof-${b.key}">
      <span class="hfm-me-title">${esc(b.title)}<small>${esc(hofSectionTitle(b.section))}</small></span>
      <span class="hfm-me-rank">${b.rank != null ? '#' + b.rank + (b.of ? `<small> of ${b.of}</small>` : '') : '–'}</span>
      <span class="hfm-me-val">${b.shown != null ? esc(b.shown) : ''}</span>
      <span class="hfm-me-gap">${esc(b.gap)}</span></a>`;
  // The boards you are on come first; the ones you are not on yet fold away, so the page's own
  // boards are not pushed a screen and a half down on a phone.
  const off = m.boards.filter(b => b.rank == null);
  const rest = off.length ? `<details class="hfm-me-more"><summary>Boards you're not on yet · ${off.length}</summary>
      <div class="hfm-me-list">${off.map(row).join('')}</div></details>` : '';
  const on = ranked.length ? `<div class="hfm-me-list">${ranked.map(row).join('')}</div>`
    : `<p class="hfm-me-none">You're not on a board ${HOF.period === 'month' ? 'this month' : ''} yet. Finish a room, a season, a daily or a puzzle to get on.</p>`;
  return `<div class="hfm-me-card open"><div class="hfm-me-head"><b>Where you stand</b>
      <span>In the top five on ${inTop} board${inTop === 1 ? '' : 's'} · ${m.achievements.length} of ${m.total} achievements</span></div>
    ${on}${rest}</div>`;
}

function hofSectionTitle(key){
  const s = HOF.data && HOF.data.sections.find(x => x.key === key);
  return s ? s.title : '';
}

async function hofSetHidden(ctrl, hidden){
  await busyClick(ctrl, null, async () => {
    try {
      await api('/api/account/hall-hidden', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({hidden})});
      slip(hidden ? 'You are off the Hall of Fame.' : 'You are back on the Hall of Fame. It can take a few minutes to show.');
      await hofLoadMe();
    } catch(e){ slip(e.message); }
  });
}

function hofDraw(){
  document.querySelectorAll('.hfm-tab').forEach(b => {
    const on = b.dataset.period === HOF.period;
    b.classList.toggle('sel', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  $('#hofMe').innerHTML = hofMeHtml();
  const d = HOF.data;
  if (!d) return;
  $('#hofCount').textContent = `${d.players} player${d.players === 1 ? '' : 's'} ranked`
    + (d.period === 'month' && d.since ? ` · since ${hofDate(d.since)}` : '');
  $('#hofSections').innerHTML = hofSectionsHtml(d);
  const a = hofAchievementsHtml(d);
  const total = d.achievements.length;
  const held = d.achievements.filter(x => x.holders).length;
  $('#hofAchCount').textContent = `${held} of ${total} earned by someone`;
  $('#hofRarest').innerHTML = a.rarest;
  $('#hofRecent').innerHTML = a.recent;
  $('#hofCatalogue').innerHTML = a.all;
}

async function hofLoadMe(){
  if (!ME || !ME.account_id){ HOF.me = null; hofDraw(); return; }
  try { HOF.me = await api(`/api/hall-of-fame/me?period=${HOF.period}`); }
  catch(e){ HOF.me = null; }
  hofDraw();
}

async function hofLoad(){
  hofDraw();
  try {
    HOF.data = await api(`/api/hall-of-fame?period=${HOF.period}`);
  } catch(e){
    $('#hofSections').innerHTML = `<p class="pzb-empty">The Hall of Fame couldn't load: ${esc(e.message)}</p>`;
    return;
  }
  hofDraw();
  hofLoadMe();
}

function hofBoot(){
  HOF.period = hofPeriodFromUrl();
  loadMeta().then(m => { renderDeckStats(m); hofDraw(); }).catch(() => {});
  loadMe().then(hofLoadMe).catch(() => hofDraw());
  hofLoad();
}

document.addEventListener('signedin', () => loadMe().then(hofLoadMe).catch(() => {}));
hofBoot();
