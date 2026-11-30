// Past puzzles [A338]: every daily puzzle since each game began, newest first.
//
// A daily puzzle's seed is its date's ordinal, and each game already serves any seed at
// `/<game>?seed=`, so a past day needs no route of its own: this page only lists the days
// and links to them. Day N of a game is its first_seed + N - 1. Whether a day was played is
// read from the game's own store in this browser: `days` for a daily finished on the day,
// `archive` for one finished here later (puzzle.js `pzAfterFinish`).

let AR = {data: null, game: null};

function arDateIso(firstIso, offset){
  const d = new Date(Date.parse(firstIso + 'T00:00:00Z') + offset * 86400000);
  return d.toISOString().slice(0, 10);
}

function arDateWords(iso){
  return new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB',
    {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC'});
}

// Every day of one game, newest first, with what this browser knows about it.
function arDays(game, today, todaySeed, store){
  const out = [], days = new Set(store.days || []), later = new Set(store.archive || []);
  for (let seed = todaySeed; seed >= game.first_seed; seed--){
    const n = seed - game.first_seed + 1;
    const iso = arDateIso(game.first, n - 1);
    const isToday = seed === todaySeed;
    out.push({n, iso, seed, today: isToday,
              href: isToday ? game.path : `${game.path}?seed=${seed}`,
              status: days.has(iso) ? 'day' : later.has(iso) ? 'later' : ''});
  }
  return out;
}

function arRowHtml(d){
  const tag = d.status === 'day' ? '<span class="ar-done">Done on the day ✓</span>'
    : d.status === 'later' ? '<span class="ar-done later">Played ✓</span>'
    : `<span class="ar-go">${d.today ? 'Play today →' : 'Play →'}</span>`;
  return `<a class="ar-row${d.status ? ' done' : ''}" href="${esc(d.href)}">
    <b class="ar-n">#${d.n}</b><span class="ar-date">${d.today ? 'Today' : esc(arDateWords(d.iso))}</span>${tag}</a>`;
}

function arShow(gameKey){
  const data = AR.data, game = data.games.find(g => g.key === gameKey) || data.games[0];
  AR.game = game.key;
  document.querySelectorAll('#arTabs .room-choice')
    .forEach(b => b.classList.toggle('sel', b.dataset.game === game.key));
  const local = PZ_DAILIES.find(g => g.game === game.key);
  const rows = arDays(game, data.today, data.today_seed, local ? pzStore(local.key) : {});
  const played = rows.filter(r => r.status).length;
  $('#arList').innerHTML = `<p class="ar-count">${rows.length} puzzle${rows.length === 1 ? '' : 's'} so far · ${played} played on this device</p>`
    + rows.map(arRowHtml).join('');
  try { history.replaceState(null, '', '/past-puzzles?game=' + game.key); } catch(e){}
}

async function arBoot(){
  loadMe();
  loadMeta().then(renderDeckStats).catch(() => {});
  try { AR.data = await api('/api/puzzles/archive'); }
  catch(e){ $('#arList').innerHTML = `<p class="adm-empty">${esc(e.message)}</p>`; return; }
  $('#arTabs').innerHTML = AR.data.games.map(g =>
    `<button class="room-choice" data-game="${esc(g.key)}" onclick="arShow('${esc(g.key)}')">${esc(g.name)}</button>`).join('');
  arShow(new URLSearchParams(location.search).get('game') || AR.data.games[0].key);
}

if (typeof document !== 'undefined' && document.getElementById('arList')) arBoot();
