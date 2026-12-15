// [A384] The chart builder. A chart is an explorer question (explorer.js's `exAggregate`, every
// IPL ball since 2008, added up in the browser) plus a chart type and a measure, so it needs no
// server and the whole chart lives in the address. Drawn as SVG with literal colours, so the same
// drawing becomes the shareable image (statcard.js's canvas and share ladder).
//
// The rules that keep a chart honest live in `chRefusal`, and are pure so they are tested:
// a pie only for a total that adds up, split into parts of the whole, at most eight; a line only
// along an order; a split only into series a colour can name.

const CH_TYPES = [['bar', 'Bars'], ['line', 'Line'], ['pie', 'Pie'], ['stacked', 'Stacked'], ['scatter', 'Scatter'],
  ['strip', 'Dot strip'], ['heatmap', 'Heatmap']];
const CH_ORDERED = ['season', 'position', 'phase', 'innings', 'stage', 'batting'];
const CH_ADDITIVE = {bat: ['runs', 'balls', 'outs', 'fours', 'sixes'], bowl: ['runs', 'balls', 'wkts', 'sixes'],
  team: ['won', 'lost', 'played', 'nr', 'tied']};
const CH_MAX_PARTS = 8;                 // a pie's slices, a stack's parts, a chart's series
const CH_MAX_PLAYERS = 8;
const CH_TOP = 12, CH_TOP_MAX = 25, CH_POINTS = 200, CH_STRIP = 400, CH_HEAT_COLS = 20;
// A heatmap cell from a handful of balls would set the whole colour range on its own, so a cell
// is only shaded with at least this many (the rest show a dash, and still sit in the table).
const CH_HEAT_MIN = 30;
const CH_HEAT_MIN_MATCHES = 5;          // [A386] the same for team results, in matches
const CH_PLAYER_MIN = 60;               // the explorer's own floor for a player row
// The dataviz reference palette's dark steps, validated against the site's panel (#0d1c3a):
// worst adjacent colour-blind separation 10.1, every slot over 3:1.
const CH_PALETTE = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'];
const CH_OTHER = '#7c89a3';             // 4.8:1 on the panel
// [A385] A heatmap's one-hue ramp, the dataviz reference's blue, dark (low) to light (high).
const CH_RAMP = ['#0e3d7e', '#1757ac', '#2370cd', '#338ced', '#6aabf1', '#9dc8f7', '#cce3fd'];
const CH_T = {panel: '#0d1c3a', ink: '#f3f6fb', ink2: '#aebedb', ink3: '#8392b0', grid: '#22314f'};
const CH_FONT = 'Archivo, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';

// What a chart can measure: the explorer's own columns, less the ones that are a single best
// (highest score, best figures) or a count of overs, which reads wrongly on an axis.
const CH_MEASURES = {
  bat: [['runs', 'Runs'], ['balls', 'Balls faced'], ['sr', 'Strike rate'], ['avg', 'Average'], ['outs', 'Dismissals'],
        ['fours', 'Fours'], ['sixes', 'Sixes'], ['dotp', 'Dot ball %'], ['bdry', 'Runs in boundaries %'],
        ['fifties', 'Fifties'], ['hundreds', 'Hundreds'], ['inns', 'Innings'], ['bdryb', 'Boundary %'],
        ['bpb', 'Balls per boundary'], ['bp6', 'Balls per six'], ['share', 'Share of team runs %']],
  bowl: [['wkts', 'Wickets'], ['runs', 'Runs conceded'], ['balls', 'Balls bowled'], ['econ', 'Economy'],
         ['avg', 'Average'], ['sr', 'Strike rate'], ['dotp', 'Dot ball %'], ['sixes', 'Sixes conceded'],
         ['w4', 'Four-wicket hauls'], ['inns', 'Innings'], ['bdryb', 'Boundary %'], ['bpb', 'Balls per boundary']],
  // [A386] Team results: matches, not balls. A match level after twenty overs is won or lost by its
  // super over, as the league table counts it, and is counted as tied too.
  team: [['winp', 'Win %'], ['won', 'Won'], ['lost', 'Lost'], ['played', 'Played'], ['nr', 'No result'],
         ['tied', 'Tied']],
};
const CH_TEAM_COLS = [['winp', 'Win %', r => (r.won + r.lost) ? 100 * r.won / (r.won + r.lost) : null, 1],
  ['won', 'Won', r => r.won, 0], ['lost', 'Lost', r => r.lost, 0], ['played', 'Played', r => r.played, 0],
  ['nr', 'No result', r => r.nr, 0], ['tied', 'Tied', r => r.tied, 0]];
// [A385] Measures the charts add to the explorer's columns, and which are better low.
const CH_EXTRA = {
  bat: [['bpb', 'Balls per boundary', r => (r.fours + r.sixes) ? r.balls / (r.fours + r.sixes) : null, 1],
        ['bdryb', 'Boundary %', r => r.balls ? 100 * (r.fours + r.sixes) / r.balls : null, 1],
        ['bp6', 'Balls per six', r => r.sixes ? r.balls / r.sixes : null, 1],
        ['share', 'Share of team runs %', r => r.team_runs ? 100 * r.runs / r.team_runs : null, 1]],
  bowl: [['bdryb', 'Boundary %', r => r.balls ? 100 * (r.fours + r.sixes) / r.balls : null, 1],
         ['bpb', 'Balls per boundary', r => (r.fours + r.sixes) ? r.balls / (r.fours + r.sixes) : null, 1]],
};
const CH_LOW = {bat: ['bpb', 'bp6'], bowl: ['econ', 'avg', 'sr', 'bdryb'], team: []};
const CH_GROUPS = [['season', 'Season'], ['player', 'Player'], ['team', 'Team'], ['opponent', 'Opponent'],
  ['ground', 'Ground'], ['phase', 'Phase'], ['position', 'Batting position'], ['style', 'Pace or spin'],
  ['innings', 'Innings'], ['stage', 'Stage'], ['howout', 'How out'], ['venue', 'Home or away'],
  ['batting', 'Batting first or chasing'], ['toss', 'The toss'], ['outcome', 'Result']];
const CH_BALL_GROUPS = ['season', 'player', 'team', 'opponent', 'ground', 'phase', 'position', 'style', 'innings', 'stage', 'howout'];
const CH_TEAM_GROUPS = ['team', 'opponent', 'season', 'ground', 'stage', 'venue', 'batting', 'toss', 'outcome'];
// Filters that read balls, which team results (whole matches) cannot use, and the other way round.
const CH_BALL_FILTERS = ['phase', 'of', 'ot', 'pf', 'pt', 'style', 'inn', 'vs'];
const CH_TEAM_FILTERS = ['venue', 'bat', 'toss'];
// A split is a set of series told apart by colour, so it must be a set a colour can name.
const CH_SPLITS = ['player', 'team', 'opponent', 'phase', 'position', 'style', 'innings', 'stage', 'howout',
  'venue', 'batting', 'toss', 'outcome'];
// A pie or a stack's parts, likewise: nineteen seasons or forty grounds cannot be read as slices.
const CH_PARTS = CH_SPLITS;
const CH_FIELDS = ['type', 'mode', 'by', 'by2', 'm', 'x', 'cum', 'players', 'vs', 'from', 'to', 'team', 'opp', 'ground',
  'phase', 'of', 'ot', 'pf', 'pt', 'style', 'inn', 'stage', 'venue', 'bat', 'toss', 'min', 'top', 'title'];
const CH_NUM = ['from', 'to', 'phase', 'of', 'ot', 'pf', 'pt', 'pos', 'style', 'inn', 'stage', 'venue', 'bat', 'toss',
  'min', 'top', 'cum'];

function chModeOf(m){ return m === 'bowl' || m === 'team' ? m : 'bat'; }
function chGroupsFor(mode){ return mode === 'team' ? CH_TEAM_GROUPS : CH_BALL_GROUPS; }
// A group's size: balls for batting and bowling, matches for team results.
function chVol(mode, r){ return mode === 'team' ? r.played : r.balls; }
function chAgg(mode, idx, c, q){ return mode === 'team' ? exResults(idx, q) : exAggregate(idx, c, q); }

function chCol(mode, key){
  if (mode === 'team') return CH_TEAM_COLS.find(c => c[0] === key);
  const cols = mode === 'bowl' ? EX_BOWL_COLS : EX_BAT_COLS;
  return cols.find(c => c[0] === key) || CH_EXTRA[mode].find(c => c[0] === key);
}
function chMeasureLabel(mode, key){
  const m = (CH_MEASURES[mode] || []).find(x => x[0] === key);
  return m ? m[1] : key;
}
function chGroupLabel(g, mode){
  if (g === 'howout') return mode === 'bowl' ? 'How the wicket fell' : 'How out';
  const x = CH_GROUPS.find(y => y[0] === g);
  return x ? x[1] : g;
}
function chLowBetter(mode, key){ return CH_LOW[mode].includes(key); }
function chAdditive(mode, key){ return (CH_ADDITIVE[mode] || []).includes(key); }

// ------------------------------------------------------------------ the rules

// Why a chart cannot be drawn as asked, and what would draw it: {msg, fix} or null. Pure.
function chRefusal(s){
  const mode = chModeOf(s.mode);
  const measures = CH_MEASURES[mode].map(m => m[0]);
  const ml = chMeasureLabel(mode, s.m), what = mode === 'bowl' ? 'wickets' : 'dismissals';
  if (!CH_TYPES.some(t => t[0] === s.type)) return {msg: 'Pick a chart type.', fix: {type: 'bar'}};
  if (!measures.includes(s.m)) return {msg: 'Pick something to measure.', fix: {m: measures[0]}};
  if (!chGroupsFor(mode).includes(s.by))
    return {msg: 'Pick what to show the figures by.', fix: {by: mode === 'team' ? 'team' : 'season'}};
  if (s.by2 && !chGroupsFor(mode).includes(s.by2)) return {msg: 'Pick a split from the list.', fix: {by2: ''}};
  if (mode === 'team' && ((s.players || []).length || CH_BALL_FILTERS.some(f => s[f] !== undefined && s[f] !== null && s[f] !== '')))
    return {msg: 'Team results count whole matches, so they cannot follow players or be cut by phase, over, '
                 + 'batting position, bowling type or innings. Use batting first or chasing instead.',
            fix: Object.fromEntries(CH_BALL_FILTERS.map(f => [f, undefined]).concat([['players', []]]))};
  if (mode !== 'team' && CH_TEAM_FILTERS.some(f => s[f]))
    return {msg: 'Home or away, batting first or chasing, and the toss are filters for team results.',
            fix: Object.fromEntries(CH_TEAM_FILTERS.map(f => [f, undefined]))};
  if (s.by2 && s.by2 === s.by) return {msg: 'Split by something other than what the chart is already by.', fix: {by2: ''}};
  if (s.by2 && !CH_SPLITS.includes(s.by2) && !(s.type === 'heatmap' && s.by2 === 'season'))
    return {msg: `There are too many ${chGroupLabel(s.by2, mode).toLowerCase()}s to tell apart by colour. Put them along the bottom instead.`,
            fix: {by: s.by2, by2: ''}};
  if ((s.players || []).length > CH_MAX_PLAYERS)
    return {msg: `A chart can follow at most ${CH_MAX_PLAYERS} players.`, fix: {players: s.players.slice(0, CH_MAX_PLAYERS)}};
  if (s.by2 === 'player' && !(s.players || []).length)
    return {msg: 'Pick the players to split by, up to eight.', fix: {by2: ''}};
  if (s.of && s.ot && s.of > s.ot) return {msg: 'The first over comes after the last.', fix: {of: s.ot, ot: s.of}};
  if (s.pf && s.pt && s.pf > s.pt) return {msg: 'The first batting position comes after the last.', fix: {pf: s.pt, pt: s.pf}};
  if (s.m === 'share' && s.by !== 'player' && s.by2 !== 'player')
    return {msg: 'Share of team runs is a player\'s own figure: show it by player, or split by player.', fix: {by: 'player', by2: ''}};
  const how = s.by === 'howout' || s.by2 === 'howout';
  if (how && s.m !== (mode === 'bowl' ? 'wkts' : 'outs'))
    return {msg: `How out counts ${what}, so it can only show ${what}.`, fix: {m: mode === 'bowl' ? 'wkts' : 'outs'}};
  if (s.type === 'pie' || s.type === 'stacked'){
    if (!chAdditive(mode, s.m))
      return {msg: `A ${s.type === 'pie' ? 'pie' : 'stack'} shows parts of a whole, so it needs a total that adds up, `
                   + `like runs or wickets. ${ml} doesn't add up: try bars.`, fix: {type: 'bar'}};
  }
  if (s.type === 'pie'){
    if (s.by2) return {msg: 'A pie has one set of parts. Remove the split, or use stacked bars.', fix: {type: 'stacked'}};
    if (!CH_PARTS.includes(s.by))
      return {msg: `A pie of every ${chGroupLabel(s.by, mode).toLowerCase()} can't be read as slices. Try a line or bars.`,
              fix: {type: CH_ORDERED.includes(s.by) ? 'line' : 'bar'}};
  }
  if (s.type === 'stacked' && !s.by2) return {msg: 'A stack needs something to split each bar by.', fix: {type: 'bar'}};
  if (s.type === 'heatmap' && !s.by2) return {msg: 'A heatmap needs a second grouping across the top.', fix: {by2: s.by === 'phase' ? 'style' : 'phase'}};
  if (s.type === 'strip'){
    if (s.by2) return {msg: 'A dot strip shows one set of dots. Remove the split.', fix: {by2: ''}};
    if (how) return {msg: 'How out has too few parts for a strip. Try a pie.', fix: {type: 'pie'}};
  }
  if (s.cum && (s.type !== 'line' || !chAdditive(mode, s.m)))
    return {msg: 'A running total needs a line of a total that adds up, like runs or wickets.', fix: {cum: 0}};
  if (s.type === 'line' && !CH_ORDERED.includes(s.by))
    return {msg: 'A line needs an order along the bottom: season, batting position, phase, innings or stage.', fix: {type: 'bar'}};
  if (s.type === 'scatter'){
    if (!measures.includes(s.x) || s.x === s.m)
      return {msg: 'A scatter needs a second, different measure along the bottom.',
              fix: {x: measures.find(k => k !== s.m)}};
    if (s.by2) return {msg: 'A scatter shows one set of points. Remove the split.', fix: {by2: ''}};
    if (how) return {msg: 'How out has one measure only. Pick another grouping.', fix: {by: 'player'}};
  }
  return null;
}

// ------------------------------------------------------------------ the address

function chFromUrl(search){
  const p = new URLSearchParams(search);
  const s = {};
  for (const f of CH_FIELDS){
    if (!p.has(f) || p.get(f) === '') continue;
    const v = p.get(f);
    s[f] = f === 'players' ? v.split(',').filter(Boolean) : CH_NUM.includes(f) ? Number(v) : v;
  }
  // [A385] An older link names one batting position; it is a band of one.
  if (p.get('pos') && !s.pf){ s.pf = s.pt = Number(p.get('pos')); }
  if (!s.cum) delete s.cum;
  s.type = s.type || 'bar'; s.mode = chModeOf(s.mode);
  s.by = s.by || (s.mode === 'team' ? 'team' : 'season'); s.m = s.m || CH_MEASURES[s.mode][0][0];
  if (s.title) s.title = s.title.slice(0, 80);
  return s;
}

function chToUrl(s){
  const p = new URLSearchParams();
  for (const f of CH_FIELDS){
    const v = s[f];
    if (v === undefined || v === null || v === '' || (Array.isArray(v) && !v.length)) continue;
    p.set(f, Array.isArray(v) ? v.join(',') : String(v));
  }
  return '/almanack/charts?' + p.toString().replace(/%2C/g, ',');
}

// The explorer question the chart asks: names to indexes. {q} or {msg} when a name is unknown.
function chQuery(s, idx){
  const q = {mode: s.mode, by: s.by, by2: s.by2 || null};
  for (const f of ['from', 'to', 'phase', 'of', 'ot', 'pf', 'pt', 'style', 'inn', 'stage', 'venue', 'bat', 'toss']) q[f] = s[f] ?? null;
  const bySlug = (list, slugOf, v, what) => {
    const i = list.findIndex(x => slugOf(x) === v);
    return i < 0 ? {err: `No ${what} called “${v}” in the archive.`} : {i};
  };
  for (const [f, list, slugOf, what] of [['team', idx.teams, exSlug, 'team'], ['opp', idx.teams, exSlug, 'team'],
                                         ['ground', idx.grounds, g => g[1], 'ground']]){
    if (!s[f]) { q[f] = null; continue; }
    const r = bySlug(list, slugOf, s[f], what);
    if (r.err) return {msg: r.err};
    q[f] = r.i;
  }
  const ids = [];
  for (const slug of s.players || []){
    const r = bySlug(idx.people, p => p[1], slug, 'player');
    if (r.err) return {msg: r.err};
    ids.push(r.i);
  }
  q.vs = null;
  if (s.vs){
    const r = bySlug(idx.people, p => p[1], s.vs, 'player');
    if (r.err) return {msg: r.err};
    q.vs = r.i;
  }
  // A scatter or a strip marks its players instead of keeping only them.
  q.players = s.type === 'scatter' || s.type === 'strip' ? null : ids;
  return {q, ids};
}

// ------------------------------------------------------------------ the data a chart draws

function chText(by, k, idx){
  switch (by){
    case 'player': return idx.people[k][0];
    case 'team': case 'opponent': return idx.teams[k];
    case 'ground': return idx.grounds[k][0];
    case 'phase': return EX_PHASE[k];
    case 'position': return `No. ${k}`;
    case 'style': return EX_STYLE[k];
    case 'innings': return k === 1 ? 'Batting first' : 'Batting second';
    case 'stage': return EX_STAGE[k];
    case 'howout': { const t = idx.kinds[k] || ''; return t === 'lbw' ? 'LBW' : t.charAt(0).toUpperCase() + t.slice(1); }
    case 'venue': return ['Unknown', 'Home', 'Away', 'Neutral'][k];
    case 'batting': return k === 1 ? 'Batting first' : k === 2 ? 'Chasing' : 'Unknown';
    case 'toss': return k === 1 ? 'Won the toss' : k === 2 ? 'Lost the toss' : 'Unknown';
    case 'outcome': return ['Unknown', 'Won', 'Lost', 'No result'][k];
    default: return String(k);
  }
}

// A group's own order, where it has one: phases powerplay to death, then unknown; positions 1-11.
function chDomainRank(by, k){
  if (['phase', 'style', 'batting', 'toss', 'venue', 'outcome'].includes(by)) return Number(k) === 0 ? 99 : Number(k);
  return Number(k);
}

// Colour follows the entity, never its rank: a player by the order the players were picked, a
// team by its own colours, a phase, pace or spin, an innings or a stage by its fixed place (an
// unknown phase or bowling type grey). A batting position or a kind of dismissal has more values
// than colours, so it takes its colour by its order among the parts shown, which keeps every
// colour in one chart its own. `keys`: every key the chart shows, in its own order.
function chColours(by, keys, ctx){
  const domain = [...keys].sort((a, b) => chDomainRank(by, a) - chDomainRank(by, b));
  return keys.map(k => {
    if (by === 'player'){ const i = ctx.ids.indexOf(Number(k)); return CH_PALETTE[(i < 0 ? 0 : i) % CH_PALETTE.length]; }
    if ((by === 'team' || by === 'opponent') && ctx.teamColours && ctx.teamColours[ctx.idx.teams[k]])
      return ctx.teamColours[ctx.idx.teams[k]];
    if ((by === 'phase' || by === 'style') && Number(k) === 0) return CH_OTHER;
    if (by === 'phase' || by === 'style' || by === 'innings') return CH_PALETTE[Number(k) - 1];
    if (by === 'stage') return CH_PALETTE[Number(k)];
    // [A386] A result's own colours, fixed: won the first, lost the second, no result grey.
    if (by === 'outcome') return Number(k) === 3 ? CH_OTHER : CH_PALETTE[Number(k) - 1];
    if (by === 'venue' || by === 'batting' || by === 'toss') return CH_PALETTE[Number(k) - 1];
    return CH_PALETTE[domain.indexOf(k) % CH_PALETTE.length];
  });
}

function chValue(mode, m, r){
  if (!r) return null;
  const v = chCol(mode, m)[2](r);
  return v === null || v === undefined || !isFinite(v) ? null : v;
}

// Adds two of exFinish's rows, counts only, for an "Other" part (only ever of an additive measure).
function chSum(a, b){
  if (!a) return {...b};
  const o = {...a};
  for (const k of ['inns', 'runs', 'balls', 'outs', 'fours', 'sixes', 'dots', 'wkts', 'fifties', 'hundreds', 'w4', 'team_runs',
                   'played', 'won', 'lost', 'nr', 'tied'])
    if (k in b) o[k] = (o[k] || 0) + b[k];
  return o;
}

// [A385] The figure a reference line marks, over every group that qualifies (not only those
// shown): for a rate the league's own figure, worked out from the summed counts ("Overall"); for a
// count the mean group ("Average"). Null when nothing qualifies.
function chRef(mode, m, raws){
  if (!raws.length) return null;
  if (chCol(mode, m)[3]){
    const v = chValue(mode, m, raws.reduce((t, r) => chSum(t, r), null));
    return v === null ? null : {label: 'Overall', value: v, places: chCol(mode, m)[3]};
  }
  const vals = raws.map(r => chValue(mode, m, r)).filter(v => v !== null);
  return vals.length ? {label: 'Average', value: vals.reduce((t, v) => t + v, 0) / vals.length, places: 1} : null;
}

// A running total along a line: nothing until the first value, then carried through a gap.
function chCumulative(values){
  let run = null;
  return values.map(v => { if (v !== null) run = (run || 0) + v; return run; });
}

// The model a chart is drawn from: categories along one axis, series of values, or points.
function chModel(s, idx, c, opts = {}){
  const why = chRefusal(s);
  if (why) return {refused: why};
  const asked = chQuery(s, idx);
  if (asked.msg) return {refused: {msg: asked.msg, fix: null}};
  const {q, ids} = asked, mode = s.mode, ctx = {ids, idx, teamColours: opts.teamColours || null};
  const how = s.by === 'howout' || s.by2 === 'howout';
  const min = how ? 0 : (s.min ?? (s.by === 'player' ? CH_PLAYER_MIN : 0));
  const top = Math.min(Math.max(1, s.top || CH_TOP), CH_TOP_MAX);
  const low = chLowBetter(mode, s.m);
  const base = {type: s.type, mode, by: s.by, by2: s.by2 || null, m: s.m, measure: chMeasureLabel(mode, s.m),
                places: chCol(mode, s.m)[3], min, note: ''};
  const order = (a, b) => chDomainRank(s.by, a) - chDomainRank(s.by, b);

  if (s.type === 'scatter' || s.type === 'strip'){
    const res = chAgg(mode, idx, c, {...q, by2: null});
    const xm = s.type === 'strip' ? s.m : s.x;
    const quali = Object.entries(res).filter(([, r]) => chVol(mode, r) >= min);
    let pts = quali
      .map(([k, r]) => ({key: Number(k), label: chText(s.by, Number(k), idx), x: chValue(mode, xm, r),
                         y: chValue(mode, s.m, r), balls: chVol(mode, r), mark: s.by === 'player' && ids.includes(Number(k))}))
      .filter(p => p.x !== null && p.y !== null);
    const all = pts.length, cap = s.type === 'strip' ? CH_STRIP : CH_POINTS;
    pts.sort((a, b) => b.balls - a.balls || a.key - b.key);
    pts = pts.slice(0, cap);
    if (all > pts.length) base.note = `The ${pts.length} with the most ${mode === 'team' ? 'matches' : 'balls'} of ${all}.`;
    const raws = quali.map(([, r]) => r);
    return {...base, xMeasure: chMeasureLabel(mode, xm), xPlaces: chCol(mode, xm)[3], points: pts,
            refX: chRef(mode, xm, raws), refY: s.type === 'scatter' ? chRef(mode, s.m, raws) : null};
  }

  const whole = chAgg(mode, idx, c, {...q, by2: null});
  let cats = Object.keys(whole).map(Number).filter(k => chVol(mode, whole[k]) >= min || how);

  if (!s.by2){
    let rows = cats.map(k => ({key: k, label: chText(s.by, k, idx), value: chValue(mode, s.m, whole[k]), raw: whole[k]}))
      .filter(r => r.value !== null);
    const ref = s.type === 'bar' ? chRef(mode, s.m, rows.map(r => r.raw)) : null;
    if (s.type === 'pie'){
      rows = rows.filter(r => r.value > 0).sort((a, b) => b.value - a.value || order(a.key, b.key));
      if (rows.length > CH_MAX_PARTS){
        const rest = rows.slice(CH_MAX_PARTS - 1);
        rows = rows.slice(0, CH_MAX_PARTS - 1);
        rows.push({key: 'other', label: `Other (${rest.length})`, value: rest.reduce((t, r) => t + r.value, 0), other: true});
      }
    } else if (CH_ORDERED.includes(s.by)){
      rows.sort((a, b) => order(a.key, b.key));
      rows = rows.slice(0, CH_TOP_MAX);
    } else {
      rows.sort((a, b) => (low ? a.value - b.value : b.value - a.value) || a.key - b.key);
      if (rows.length > top) base.note = `The top ${top} of ${rows.length}.`;
      rows = rows.slice(0, top);
    }
    const parts = rows.filter(r => !r.other).map(r => r.key);
    const named = s.type === 'pie' ? chColours(s.by, parts, ctx) : parts.map(() => CH_PALETTE[0]);
    let values = rows.map(r => r.value);
    if (s.cum) values = chCumulative(values);
    return {...base, ref, cats: rows.map(r => ({key: r.key, label: r.label})),
            series: [{key: 'all', label: base.measure, colour: CH_PALETTE[0], values,
                      colours: rows.map(r => r.other ? CH_OTHER : named[parts.indexOf(r.key)])}]};
  }

  // Two groupings: categories along the axis, series split by colour.
  const res = chAgg(mode, idx, c, q);
  const cells = new Map();
  const seriesTotal = new Map();
  for (const [k, r] of Object.entries(res)){
    const [a, b] = k.split('~').map(Number);
    if (!cats.includes(a)) continue;
    cells.set(`${a}~${b}`, r);
    seriesTotal.set(b, chSum(seriesTotal.get(b), r));
  }
  if (CH_ORDERED.includes(s.by)) cats.sort(order);
  else {
    const v = k => chValue(mode, s.m, whole[k]);
    cats = cats.filter(k => v(k) !== null).sort((a, b) => (low ? v(a) - v(b) : v(b) - v(a)) || a - b);
    if (cats.length > top) base.note = `The top ${top} of ${cats.length}.`;
    cats = cats.slice(0, top);
  }
  let keys = [...seriesTotal.keys()];
  if (s.by2 === 'player') keys = ids.filter(i => seriesTotal.has(i));
  else keys.sort((a, b) => chDomainRank(s.by2, a) - chDomainRank(s.by2, b));
  let other = null;
  if (s.type === 'heatmap'){
    // An unknown phase or bowling type is a gap in the record, not a part of it: six innings of
    // unknown length, a bowler with no recorded style. A heatmap leaves it out.
    const known = (g, k) => !((g === 'phase' || g === 'style') && Number(k) === 0);
    keys = keys.filter(k => known(s.by2, k));
    cats = cats.filter(k => known(s.by, k));
    // A heatmap names its columns in words, not colours, so it keeps them all, to a width that fits.
    if (keys.length > CH_HEAT_COLS){
      const keep = new Set([...keys].sort((a, b) => (chVol(mode, seriesTotal.get(b)) - chVol(mode, seriesTotal.get(a))) || a - b).slice(0, CH_HEAT_COLS));
      keys = keys.filter(k => keep.has(k));
      base.note = (base.note ? base.note + ' ' : '') + `The ${CH_HEAT_COLS} with the most ${mode === 'team' ? 'matches' : 'balls'}.`;
    }
    const heatMin = mode === 'team' ? CH_HEAT_MIN_MATCHES : CH_HEAT_MIN;
    const cell = (a, b) => { const r = cells.get(`${a}~${b}`); return r && chVol(mode, r) >= heatMin ? chValue(mode, s.m, r) : null; };
    const cols = cats.map(a => keys.map(b => cell(a, b)));
    const all = cols.flat().filter(v => v !== null);
    return {...base, cats: cats.map(k => ({key: k, label: chText(s.by, k, idx)})),
            series: keys.map((b, n) => ({key: b, label: chText(s.by2, b, idx), colour: null, values: cols.map(r => r[n])})),
            lo: all.length ? Math.min(...all) : 0, hi: all.length ? Math.max(...all) : 0, low};
  }
  if (keys.length > CH_MAX_PARTS){
    const big = [...keys].sort((a, b) => (chVol(mode, seriesTotal.get(b)) - chVol(mode, seriesTotal.get(a))) || a - b);
    if (chAdditive(mode, s.m)){
      const keep = new Set(big.slice(0, CH_MAX_PARTS - 1));
      other = keys.filter(k => !keep.has(k));
      keys = keys.filter(k => keep.has(k));
    } else {
      const keep = new Set(big.slice(0, CH_MAX_PARTS));
      keys = keys.filter(k => keep.has(k));
      base.note = (base.note ? base.note + ' ' : '') + `The ${CH_MAX_PARTS} with the most ${mode === 'team' ? 'matches' : 'balls'}.`;
    }
  }
  const colours = chColours(s.by2, keys, ctx);
  const series = keys.map((b, n) => ({key: b, label: chText(s.by2, b, idx), colour: colours[n],
    values: cats.map(a => {
      const v = chValue(mode, s.m, cells.get(`${a}~${b}`));
      // An absent cell is nothing scored in a stack or a bar, but a gap in a line: a season a
      // player did not play is not a season of none.
      return v === null && chAdditive(mode, s.m) && s.type !== 'line' ? 0 : v;
    })}));
  if (other) series.push({key: 'other', label: `Other (${other.length})`, colour: CH_OTHER,
    values: cats.map(a => other.reduce((t, b) => t + (chValue(mode, s.m, cells.get(`${a}~${b}`)) || 0), 0))});
  if (s.cum) for (const x of series) x.values = chCumulative(x.values);
  return {...base, cats: cats.map(k => ({key: k, label: chText(s.by, k, idx)})), series};
}

// ------------------------------------------------------------------ numbers

// Round ticks from 0 (or below, for a negative) to past the top: steps of 1, 2 or 5 a power of ten.
function chTicks(lo, hi, want = 5){
  if (!(hi > lo)) hi = lo + 1;
  const raw = (hi - lo) / want, p = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map(f => f * p).find(st => st >= raw);
  const t = [];
  for (let v = Math.floor(lo / step) * step; v <= hi + step * 1e-9; v += step) t.push(Number(v.toFixed(10)));
  if (t[t.length - 1] < hi) t.push(Number((t[t.length - 1] + step).toFixed(10)));
  return t;
}

function chFmt(v, places){
  if (v === null || v === undefined) return '–';
  if (!places) return Math.round(v).toLocaleString('en-US');
  return v.toFixed(places);
}
function chTick(v){
  if (Math.abs(v) >= 10000) return (v / 1000).toLocaleString('en-US', {maximumFractionDigits: 1}) + 'K';
  return Number.isInteger(v) ? v.toLocaleString('en-US') : String(Number(v.toFixed(2)));
}
function chEsc(t){ return String(t ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
function chClip(t, n){ t = String(t); return t.length > n ? t.slice(0, n - 1) + '…' : t; }

// [A385] A reference line: 1.5px, dashed 6/4, in the secondary text colour, ending in its name
// and number (the dataviz skill's spec). Its words are the line's, never a series colour.
function chRefLine(x1, y1, x2, y2){
  return `<line x1="${x1.toFixed(1)}" x2="${x2.toFixed(1)}" y1="${y1.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${CH_T.ink2}" stroke-width="1.5" stroke-dasharray="6 4"/>`;
}
function chRefText(ref){ return `${ref.label} ${chFmt(ref.value, ref.places)}`; }

// ------------------------------------------------------------------ drawing

// A bar with a 4px rounded data end and a square foot on the baseline.
function chBar(x, y, w, h, horizontal, colour, tip){
  if (w <= 0 || h <= 0) return '';
  const r = Math.min(4, horizontal ? h / 2 : w / 2, horizontal ? w : h);
  const d = horizontal
    ? `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h - r}Q${x + w},${y + h} ${x + w - r},${y + h}H${x}Z`
    : `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  return `<path d="${d}" fill="${colour}" data-tip="${chEsc(tip)}"/>`;
}

function chLegend(series, x, y, W){
  if (series.length < 2) return {svg: '', h: 0};
  let cx = x, cy = y, out = '';
  for (const s of series){
    const t = chClip(s.label, 26), w = 22 + t.length * 7.4 + 18;
    if (cx + w > W - 10 && cx > x){ cx = x; cy += 22; }
    out += `<rect x="${cx}" y="${cy - 9}" width="12" height="12" rx="3" fill="${s.colour}"/>`
      + `<text x="${cx + 18}" y="${cy + 1}" fill="${CH_T.ink2}" font-size="13">${chEsc(t)}</text>`;
    cx += w;
  }
  return {svg: out, h: cy - y + 26};
}

// The whole chart as an SVG string, at W x H, with every colour written out so the string can
// also be drawn into the shareable image.
function chSvg(model, W = 900, H = 520){
  const head = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" `
    + `font-family='${CH_FONT}' role="img">`;
  const bg = `<rect width="${W}" height="${H}" fill="${CH_T.panel}"/>`;
  let body;
  if (model.type === 'pie') body = chPie(model, W, H);
  else if (model.type === 'scatter') body = chScatter(model, W, H);
  else if (model.type === 'strip') body = chStrip(model, W, H);
  else if (model.type === 'heatmap') body = chHeatmap(model, W, H);
  else if (model.type === 'line') body = chLine(model, W, H);
  else body = chBars(model, W, H);
  return head + bg + body + '</svg>';
}

function chAxisY(ticks, y0, y1, x0, x1, label){
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const Y = v => y0 - (v - lo) / (hi - lo) * (y0 - y1);
  let out = '';
  for (const t of ticks){
    out += `<line x1="${x0}" x2="${x1}" y1="${Y(t)}" y2="${Y(t)}" stroke="${CH_T.grid}" stroke-width="1"/>`
      + `<text x="${x0 - 8}" y="${Y(t) + 4}" text-anchor="end" fill="${CH_T.ink3}" font-size="12">${chTick(t)}</text>`;
  }
  out += `<text x="${x0}" y="${y1 - 14}" fill="${CH_T.ink2}" font-size="13" font-weight="600">${chEsc(label)}</text>`;
  return {svg: out, Y};
}

function chBars(model, W, H){
  const n = model.cats.length, ser = model.series, stacked = model.type === 'stacked';
  if (!n) return chEmpty(W, H);
  const leg = chLegend(ser, 20, 26, W);
  const longNames = !CH_ORDERED.includes(model.by);
  const ref = ser.length === 1 && model.ref ? model.ref : null;
  const vals = ser.flatMap(s => s.values).filter(v => v !== null).concat(ref ? [ref.value] : []);
  const totals = model.cats.map((_, i) => ser.reduce((t, s) => t + (s.values[i] || 0), 0));
  const max = stacked ? Math.max(0, ...totals) : Math.max(0, ...vals);
  const min = stacked ? 0 : Math.min(0, ...vals);
  const ticks = chTicks(min, max || 1);
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  let out = leg.svg;
  const top = 26 + leg.h + 26;
  const groups = stacked ? 1 : ser.length;
  if (longNames){
    // Horizontal bars: names down the left, the measure along the bottom.
    const x0 = Math.round(Math.min(190, W * 0.34)), x1 = W - 60, y1 = top, y0 = H - 40;
    const chars = Math.max(10, Math.floor(x0 / 7.4));
    const band = (y0 - y1) / n, thick = Math.min(24, (band - 6) / groups);
    const X = v => x0 + (v - lo) / (hi - lo) * (x1 - x0);
    for (const t of ticks)
      out += `<line x1="${X(t)}" x2="${X(t)}" y1="${y1}" y2="${y0}" stroke="${CH_T.grid}"/>`
        + `<text x="${X(t)}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${chTick(t)}</text>`;
    out += `<text x="${x0}" y="${y1 - 10}" fill="${CH_T.ink2}" font-size="13" font-weight="600">${chEsc(model.measure)}</text>`;
    model.cats.forEach((c, i) => {
      const cy = y1 + band * i + (band - thick * groups) / 2;
      out += `<text x="${x0 - 10}" y="${y1 + band * i + band / 2 + 4}" text-anchor="end" fill="${CH_T.ink2}" font-size="13">${chEsc(chClip(c.label, chars))}</text>`;
      let run = 0;
      ser.forEach((s, j) => {
        const v = s.values[i];
        if (v === null) return;
        const colour = s.colours ? s.colours[i] : s.colour;
        const tip = `${c.label}${ser.length > 1 ? ' · ' + s.label : ''}: ${chFmt(v, model.places)} ${model.measure.toLowerCase()}`;
        if (stacked){
          out += chBar(X(run) + (run ? 2 : 0), cy, X(run + v) - X(run) - (run ? 2 : 0), thick, true, colour, tip);
          run += v;
        } else {
          const a = X(Math.min(0, v)), b = X(Math.max(0, v));
          out += chBar(a, cy + j * thick, b - a, thick - 2, true, colour, tip);
          if (ser.length === 1) out += `<text x="${b + 6}" y="${cy + j * thick + thick / 2 + 3}" fill="${CH_T.ink}" font-size="12">${chFmt(v, model.places)}</text>`;
        }
      });
      if (stacked) out += `<text x="${X(run) + 6}" y="${cy + thick / 2 + 4}" fill="${CH_T.ink}" font-size="12">${chFmt(run, model.places)}</text>`;
    });
    if (ref) out += chRefLine(X(ref.value), y1 - 4, X(ref.value), y0)
      + `<text x="${X(ref.value)}" y="${y0 + 34}" text-anchor="middle" fill="${CH_T.ink2}" font-size="12" font-weight="600">${chEsc(chRefText(ref))}</text>`;
    return out;
  }
  // Columns: the order along the bottom.
  const x0 = 64, x1 = W - 20, y1 = top, y0 = H - 48;
  const ax = chAxisY(ticks, y0, y1, x0, x1, model.measure);
  out += ax.svg;
  const band = (x1 - x0) / n, thick = Math.min(24, (band - 4) / groups);
  model.cats.forEach((c, i) => {
    const cx = x0 + band * i + (band - thick * groups) / 2;
    if (n <= 20 || i % 2 === 0)
      out += `<text x="${x0 + band * i + band / 2}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${chEsc(chClip(c.label, Math.max(4, Math.floor(band / 7))))}</text>`;
    let run = 0;
    ser.forEach((s, j) => {
      const v = s.values[i];
      if (v === null) return;
      const colour = s.colours ? s.colours[i] : s.colour;
      const tip = `${c.label}${ser.length > 1 ? ' · ' + s.label : ''}: ${chFmt(v, model.places)} ${model.measure.toLowerCase()}`;
      if (stacked){
        out += chBar(cx, ax.Y(run + v) + (run ? 2 : 0), thick, ax.Y(run) - ax.Y(run + v) - (run ? 2 : 0), false, colour, tip);
        run += v;
      } else {
        const a = ax.Y(Math.max(0, v)), b = ax.Y(Math.min(0, v));
        out += chBar(cx + j * thick, a, thick - 2, b - a, false, colour, tip);
      }
    });
  });
  if (ref) out += chRefLine(x0, ax.Y(ref.value), x1, ax.Y(ref.value))
    + `<text x="${x1}" y="${ax.Y(ref.value) - 6}" text-anchor="end" fill="${CH_T.ink2}" font-size="12" font-weight="600">${chEsc(chRefText(ref))}</text>`;
  return out;
}

function chLine(model, W, H){
  const n = model.cats.length, ser = model.series;
  if (!n) return chEmpty(W, H);
  const leg = chLegend(ser, 20, 26, W);
  const vals = ser.flatMap(s => s.values).filter(v => v !== null);
  const ticks = chTicks(Math.min(0, ...vals), Math.max(0, ...vals) || 1);
  const ends = ser.length <= 4;
  const x0 = 64, x1 = W - (ends ? 130 : 24), y1 = 26 + leg.h + 26, y0 = H - 48;
  const ax = chAxisY(ticks, y0, y1, x0, x1, model.measure);
  let out = leg.svg + ax.svg;
  const X = i => n === 1 ? (x0 + x1) / 2 : x0 + 12 + i * (x1 - x0 - 24) / (n - 1);
  const every = Math.ceil(n / 14);
  model.cats.forEach((c, i) => {
    if (i % every === 0 || i === n - 1)
      out += `<text x="${X(i)}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${chEsc(chClip(c.label, 12))}</text>`;
  });
  ser.forEach(s => {
    let d = '', pen = false;
    s.values.forEach((v, i) => {
      if (v === null){ pen = false; return; }
      d += `${pen ? 'L' : 'M'}${X(i).toFixed(1)},${ax.Y(v).toFixed(1)}`; pen = true;
    });
    out += `<path d="${d}" fill="none" stroke="${s.colour}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    s.values.forEach((v, i) => {
      if (v === null) return;
      out += `<circle cx="${X(i).toFixed(1)}" cy="${ax.Y(v).toFixed(1)}" r="4" fill="${s.colour}" stroke="${CH_T.panel}" stroke-width="2" `
        + `data-tip="${chEsc(`${model.cats[i].label}${ser.length > 1 ? ' · ' + s.label : ''}: ${chFmt(v, model.places)} ${model.measure.toLowerCase()}`)}"/>`;
    });
  });
  // End labels, where they sit well apart; two that would collide are left to the legend.
  if (ends){
    const lab = ser.map(s => { const last = s.values.map((v, i) => [v, i]).filter(([v]) => v !== null).pop();
      return last ? {y: ax.Y(last[0]), x: X(last[1]), t: chClip(ser.length > 1 ? s.label : chFmt(last[0], model.places), 16)} : null; })
      .filter(Boolean).sort((a, b) => a.y - b.y);
    lab.forEach((l, i) => {
      if ((i > 0 && l.y - lab[i - 1].y < 14) || (i < lab.length - 1 && lab[i + 1].y - l.y < 14)) return;
      out += `<text x="${l.x + 10}" y="${l.y + 4}" fill="${CH_T.ink}" font-size="12">${chEsc(l.t)}</text>`;
    });
  }
  return out;
}

function chPie(model, W, H){
  const s = model.series[0], vals = s.values, total = vals.reduce((t, v) => t + v, 0);
  if (!total) return chEmpty(W, H);
  // Narrow: the ring on top, the legend under it. Wide: the legend beside the ring.
  const narrow = W < 560;
  const cx = narrow ? W / 2 : Math.min(W * 0.32, 260), R = narrow ? Math.min(W / 2 - 30, 130) : Math.min(cx - 30, H / 2 - 40);
  const cy = narrow ? R + 24 : H / 2, r = R * 0.58;
  let a = -Math.PI / 2, out = '';
  const pt = (rad, ang) => [cx + rad * Math.cos(ang), cy + rad * Math.sin(ang)];
  vals.forEach((v, i) => {
    const sweep = 2 * Math.PI * v / total, b = a + sweep;
    const tip = `${model.cats[i].label}: ${chFmt(v, model.places)} (${(100 * v / total).toFixed(1)}%)`;
    if (vals.length === 1)
      out += `<circle cx="${cx}" cy="${cy}" r="${(R + r) / 2}" fill="none" stroke="${s.colours[i]}" stroke-width="${R - r}" data-tip="${chEsc(tip)}"/>`;
    else {
      const [x1, y1] = pt(R, a), [x2, y2] = pt(R, b), [x3, y3] = pt(r, b), [x4, y4] = pt(r, a), big = sweep > Math.PI ? 1 : 0;
      out += `<path d="M${x1.toFixed(2)},${y1.toFixed(2)}A${R},${R} 0 ${big} 1 ${x2.toFixed(2)},${y2.toFixed(2)}`
        + `L${x3.toFixed(2)},${y3.toFixed(2)}A${r},${r} 0 ${big} 0 ${x4.toFixed(2)},${y4.toFixed(2)}Z" fill="${s.colours[i]}" `
        + `stroke="${CH_T.panel}" stroke-width="2" data-sweep="${(sweep * 180 / Math.PI).toFixed(4)}" data-tip="${chEsc(tip)}"/>`;
    }
    a = b;
  });
  out += `<text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="${CH_T.ink}" font-size="26" font-weight="700">${chFmt(total, model.places)}</text>`
    + `<text x="${cx}" y="${cy + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${chEsc(model.measure.toLowerCase())}</text>`;
  const lx = narrow ? 20 : cx + R + 50;
  const step = narrow ? 30 : Math.min(40, (H - 60) / vals.length);
  let ly = narrow ? cy + R + 40 : cy - step * (vals.length - 1) / 2;
  vals.forEach((v, i) => {
    out += `<rect x="${lx}" y="${ly - 9}" width="12" height="12" rx="3" fill="${s.colours[i]}"/>`
      + `<text x="${lx + 20}" y="${ly + 1}" fill="${CH_T.ink2}" font-size="14">${chEsc(chClip(model.cats[i].label, 24))}</text>`
      + `<text x="${W - 24}" y="${ly + 1}" text-anchor="end" fill="${CH_T.ink}" font-size="14" font-weight="600">${chFmt(v, model.places)}`
      + ` <tspan fill="${CH_T.ink3}" font-weight="400">${(100 * v / total).toFixed(0)}%</tspan></text>`;
    ly += step;
  });
  return out;
}

function chScatter(model, W, H){
  const pts = model.points;
  if (!pts.length) return chEmpty(W, H);
  const xs = pts.map(p => p.x).concat(model.refX ? [model.refX.value] : []);
  const ys = pts.map(p => p.y).concat(model.refY ? [model.refY.value] : []);
  const pad = (lo, hi) => { const d = (hi - lo) || 1; return [lo - d * 0.05, hi + d * 0.05]; };
  const tx = chTicks(...pad(Math.min(...xs), Math.max(...xs))), ty = chTicks(...pad(Math.min(...ys), Math.max(...ys)));
  const x0 = 64, x1 = W - 30, y1 = 52, y0 = H - 56;
  const ax = chAxisY(ty, y0, y1, x0, x1, model.measure);
  const lo = tx[0], hi = tx[tx.length - 1], X = v => x0 + (v - lo) / (hi - lo) * (x1 - x0);
  let out = ax.svg;
  for (const t of tx) out += `<text x="${X(t)}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${chTick(t)}</text>`;
  out += `<text x="${x1}" y="${y0 + 40}" text-anchor="end" fill="${CH_T.ink2}" font-size="13" font-weight="600">${chEsc(model.xMeasure)}</text>`;
  // Name the few points worth naming: the picked players, and the best two on each measure.
  const named = new Set(pts.filter(p => p.mark).map(p => p.key));
  for (const k of ['x', 'y']) [...pts].sort((a, b) => b[k] - a[k]).slice(0, 2).forEach(p => named.add(p.key));
  const draw = p => {
    const c = p.mark ? CH_PALETTE[1] : CH_PALETTE[0];
    return `<circle cx="${X(p.x).toFixed(1)}" cy="${ax.Y(p.y).toFixed(1)}" r="${p.mark ? 6 : 4}" fill="${c}" stroke="${CH_T.panel}" stroke-width="2" `
      + `data-tip="${chEsc(`${p.label}: ${chFmt(p.x, model.xPlaces)} ${model.xMeasure.toLowerCase()}, ${chFmt(p.y, model.places)} ${model.measure.toLowerCase()}`)}"/>`;
  };
  // League figures as dashed lines, and the four corners they make named in words.
  if (model.refX) out += chRefLine(X(model.refX.value), y1, X(model.refX.value), y0)
    + `<text x="${X(model.refX.value) + 6}" y="${y1 + 12}" fill="${CH_T.ink2}" font-size="12" font-weight="600">${chEsc(chRefText(model.refX))}</text>`;
  if (model.refY) out += chRefLine(x0, ax.Y(model.refY.value), x1, ax.Y(model.refY.value))
    + `<text x="${x1}" y="${ax.Y(model.refY.value) - 6}" text-anchor="end" fill="${CH_T.ink2}" font-size="12" font-weight="600">${chEsc(chRefText(model.refY))}</text>`;
  if (model.refX && model.refY){
    const yw = model.measure.toLowerCase(), xw = model.xMeasure.toLowerCase();
    for (const [tx, ty, anchor, hy, hx] of [[x1 - 8, y1 + 30, 'end', 'Higher', 'higher'], [x0 + 8, y1 + 30, 'start', 'Higher', 'lower'],
                                            [x1 - 8, y0 - 10, 'end', 'Lower', 'higher'], [x0 + 8, y0 - 10, 'start', 'Lower', 'lower']])
      out += `<text x="${tx}" y="${ty}" text-anchor="${anchor}" fill="${CH_T.ink3}" font-size="11">${chEsc(`${hy} ${yw}, ${hx} ${xw}`)}</text>`;
  }
  out += pts.filter(p => !p.mark).map(draw).join('') + pts.filter(p => p.mark).map(draw).join('');
  for (const p of pts) if (named.has(p.key)){
    // A name that would run off the right edge sits on the dot's left instead.
    const t = chClip(p.label, 20), left = X(p.x) + 8 + t.length * 6.6 > W - 4;
    out += `<text x="${X(p.x) + (left ? -8 : 8)}" y="${ax.Y(p.y) - 8}" text-anchor="${left ? 'end' : 'start'}" fill="${CH_T.ink}" font-size="12">${chEsc(t)}</text>`;
  }
  return out;
}

// [A385] A dot strip: every group as a dot along one measure, packed so none hides another.
function chSwarm(xs, r, band){
  const order = xs.map((x, i) => i).sort((a, b) => xs[a] - xs[b]);
  const placed = [], ys = new Array(xs.length).fill(0), d = 2 * r + 1;
  for (const i of order){
    let y = 0;
    for (let k = 0; k < 200; k++){
      y = (k % 2 ? 1 : -1) * Math.ceil(k / 2) * d;
      if (!placed.some(j => Math.abs(xs[j] - xs[i]) < d && Math.abs(ys[j] - y) < d)) break;
    }
    ys[i] = Math.max(-band, Math.min(band, y));
    placed.push(i);
  }
  return ys;
}

function chStrip(model, W, H){
  const pts = model.points;
  if (!pts.length) return chEmpty(W, H);
  const vals = pts.map(p => p.x).concat(model.refX ? [model.refX.value] : []);
  const lo = Math.min(...vals), hi = Math.max(...vals), pad = (hi - lo || 1) * 0.04;
  const t = chTicks(lo - pad, hi + pad), x0 = 28, x1 = W - 28, y1 = 46, y0 = H - 50, mid = (y1 + y0) / 2;
  const X = v => x0 + (v - t[0]) / (t[t.length - 1] - t[0]) * (x1 - x0);
  let out = `<line x1="${x0}" x2="${x1}" y1="${y0}" y2="${y0}" stroke="${CH_T.grid}"/>`;
  for (const v of t) out += `<text x="${X(v)}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${chTick(v)}</text>`;
  out += `<text x="${x1}" y="${y0 + 40}" text-anchor="end" fill="${CH_T.ink2}" font-size="13" font-weight="600">${chEsc(model.measure)}</text>`;
  const ys = chSwarm(pts.map(p => X(p.x)), 4, (y0 - y1) / 2 - 10);
  if (model.refX) out += chRefLine(X(model.refX.value), y1 - 6, X(model.refX.value), y0)
    + `<text x="${X(model.refX.value)}" y="${y1 - 12}" text-anchor="middle" fill="${CH_T.ink2}" font-size="12" font-weight="600">${chEsc(chRefText(model.refX))}</text>`;
  const dot = (p, i) => `<circle cx="${X(p.x).toFixed(1)}" cy="${(mid + ys[i]).toFixed(1)}" r="${p.mark ? 6 : 4}" fill="${p.mark ? CH_PALETTE[1] : CH_PALETTE[0]}" stroke="${CH_T.panel}" stroke-width="2" `
    + `data-tip="${chEsc(`${p.label}: ${chFmt(p.x, model.places)} ${model.measure.toLowerCase()}`)}"/>`;
  out += pts.map((p, i) => p.mark ? '' : dot(p, i)).join('') + pts.map((p, i) => p.mark ? dot(p, i) : '').join('');
  // Name the picked players and the one at each end, in rows above the dots so no two names
  // overlap, each joined to its dot by a hairline.
  const named = new Set(pts.filter(p => p.mark).map(p => p.key));
  const sorted = [...pts].sort((a, b) => a.x - b.x);
  for (const p of [sorted[0], sorted[sorted.length - 1]]) named.add(p.key);
  const top = mid + Math.min(...ys) - 18, rows = [];
  pts.map((p, i) => [p, i]).filter(([p]) => named.has(p.key)).sort((a, b) => a[0].x - b[0].x).forEach(([p, i]) => {
    const t = chClip(p.label, 18), w = t.length * 6.6 + 8, cx = Math.max(x0 + w / 2, Math.min(x1 - w / 2, X(p.x)));
    let level = rows.findIndex(r => r < cx - w / 2);
    if (level < 0){ level = rows.length; rows.push(0); }
    rows[level] = cx + w / 2;
    const ly = Math.max(y1 + 4, top - level * 15);
    out += `<line x1="${X(p.x).toFixed(1)}" x2="${cx.toFixed(1)}" y1="${(mid + ys[i] - 6).toFixed(1)}" y2="${(ly + 3).toFixed(1)}" stroke="${CH_T.ink3}" stroke-width="1"/>`
      + `<text x="${cx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" fill="${CH_T.ink}" font-size="12">${chEsc(t)}</text>`;
  });
  return out;
}

// [A385] A heatmap: one grouping down the side, another across, each cell shaded on one hue by
// its value, light for high. Columns are named in words, so it is the one part-by-part view that
// suits a rate. A cell with nothing in it is left empty, never shaded as a nought.
function chHeatStep(model, v){
  if (v === null) return -1;
  const n = CH_RAMP.length;
  return model.hi > model.lo ? Math.round((v - model.lo) / (model.hi - model.lo) * (n - 1)) : n - 1;
}

function chHeatmap(model, W, H){
  const rows = model.cats, cols = model.series;
  if (!rows.length || !cols.length) return chEmpty(W, H);
  const x0 = Math.round(Math.min(190, W * 0.34)), top = 70, cw = (W - x0 - 12) / cols.length, chh = 28;
  let out = `<text x="20" y="20" fill="${CH_T.ink2}" font-size="12">${chEsc(chFmt(model.lo, model.places))}</text>`;
  CH_RAMP.forEach((c, i) => { out += `<rect x="${70 + i * 18}" y="10" width="16" height="12" rx="2" fill="${c}"/>`; });
  out += `<text x="${70 + CH_RAMP.length * 18 + 6}" y="20" fill="${CH_T.ink2}" font-size="12">${chEsc(chFmt(model.hi, model.places))}`
    + ` <tspan fill="${CH_T.ink3}">${chEsc(model.measure.toLowerCase())}: lighter is higher</tspan></text>`;
  const chars = Math.max(3, Math.floor(cw / 7));
  cols.forEach((c, j) => { out += `<text x="${x0 + cw * j + cw / 2}" y="${top - 10}" text-anchor="middle" fill="${CH_T.ink2}" font-size="12">${chEsc(chClip(c.label, chars))}</text>`; });
  rows.forEach((r, i) => {
    const y = top + i * chh;
    out += `<text x="${x0 - 10}" y="${y + chh / 2 + 4}" text-anchor="end" fill="${CH_T.ink2}" font-size="13">${chEsc(chClip(r.label, Math.floor(x0 / 7.4)))}</text>`;
    cols.forEach((c, j) => {
      const v = c.values[i], st = chHeatStep(model, v), x = x0 + cw * j;
      if (st < 0){ out += `<text x="${x + cw / 2}" y="${y + chh / 2 + 4}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">–</text>`; return; }
      out += `<rect x="${(x + 1).toFixed(1)}" y="${y + 1}" width="${(cw - 2).toFixed(1)}" height="${chh - 2}" rx="3" fill="${CH_RAMP[st]}" `
        + `data-step="${st}" data-tip="${chEsc(`${r.label} · ${c.label}: ${chFmt(v, model.places)} ${model.measure.toLowerCase()}`)}"/>`;
      if (cw >= 34) out += `<text x="${x + cw / 2}" y="${y + chh / 2 + 4}" text-anchor="middle" fill="${st >= 4 ? CH_T.panel : '#ffffff'}" font-size="11" pointer-events="none">${chFmt(v, model.places)}</text>`;
    });
  });
  return out;
}

function chEmpty(W, H){
  return `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="${CH_T.ink2}" font-size="15">Nothing in the archive matches that. Loosen a filter.</text>`;
}

// The same numbers as a table, so nothing the chart shows is only in its colours.
function chTableHtml(model){
  const foot = cells => `<tfoot><tr>${cells}</tr></tfoot>`;
  if (model.type === 'strip'){
    const rows = [...model.points].sort((a, b) => b.x - a.x);
    return `<table class="hx-table ch-table"><thead><tr><th>${chEsc(chGroupLabel(model.by, model.mode))}</th><th class="n">${chEsc(model.measure)}</th></tr></thead><tbody>`
      + rows.map(p => `<tr><td>${chEsc(p.label)}</td><td class="n">${chFmt(p.x, model.places)}</td></tr>`).join('') + '</tbody>'
      + (model.refX ? foot(`<td>${chEsc(model.refX.label)}</td><td class="n">${chFmt(model.refX.value, model.refX.places)}</td>`) : '') + '</table>';
  }
  if (model.type === 'scatter'){
    const rows = [...model.points].sort((a, b) => b.y - a.y);
    return `<table class="hx-table ch-table"><thead><tr><th>${chEsc(chGroupLabel(model.by, model.mode))}</th><th class="n">${chEsc(model.xMeasure)}</th><th class="n">${chEsc(model.measure)}</th></tr></thead><tbody>`
      + rows.map(p => `<tr><td>${chEsc(p.label)}</td><td class="n">${chFmt(p.x, model.xPlaces)}</td><td class="n">${chFmt(p.y, model.places)}</td></tr>`).join('') + '</tbody>'
      + (model.refX && model.refY ? foot(`<td>${chEsc(model.refX.label)}</td><td class="n">${chFmt(model.refX.value, model.refX.places)}</td><td class="n">${chFmt(model.refY.value, model.refY.places)}</td>`) : '')
      + '</table>';
  }
  const ser = model.series, multi = ser.length > 1;
  const head = `<tr><th>${chEsc(chGroupLabel(model.by, model.mode))}</th>` + (multi ? ser.map(s => `<th class="n">${chEsc(s.label)}</th>`).join('') : `<th class="n">${chEsc(model.measure)}</th>`) + '</tr>';
  const body = model.cats.map((c, i) => `<tr><td>${chEsc(c.label)}</td>` + ser.map(s => `<td class="n">${chFmt(s.values[i], model.places)}</td>`).join('') + '</tr>').join('');
  const ref = !multi && model.ref ? foot(`<td>${chEsc(model.ref.label)}</td><td class="n">${chFmt(model.ref.value, model.ref.places)}</td>`) : '';
  return `<table class="hx-table ch-table"><thead>${head}</thead><tbody>${body}</tbody>${ref}</table>`;
}

// ------------------------------------------------------------------ words

function chTitle(s, idx){
  if (s.title) return s.title;
  const mode = s.mode, m = chMeasureLabel(mode, s.m);
  const names = (s.players || []).map(slug => { const p = idx.people.find(x => x[1] === slug); return p ? p[0] : slug; });
  const who = names.length ? (names.length <= 3 ? names.join(', ') : `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`) + ': ' : '';
  // A scatter marks its players rather than keeping only them, so they do not lead its title.
  if (s.type === 'strip') return `${m} by ${chGroupLabel(s.by, mode).toLowerCase()}`;
  if (s.type === 'scatter') return `${m} against ${chMeasureLabel(mode, s.x).toLowerCase()}, by ${chGroupLabel(s.by, mode).toLowerCase()}`;
  if (s.by === 'howout' && !s.by2) return `${who}${chGroupLabel(s.by, mode)}`;
  if (s.cum) return `${who}${m}, running total by ${chGroupLabel(s.by, mode).toLowerCase()}`;
  return `${who}${m} by ${chGroupLabel(s.by, mode).toLowerCase()}${s.by2 && s.by2 !== 'player' ? ` and ${chGroupLabel(s.by2, mode).toLowerCase()}` : ''}`;
}

function chSubtitle(s, idx, model){
  const bits = [s.mode === 'team' ? 'Team results' : s.mode === 'bowl' ? 'Bowling' : 'Batting'];
  if (s.from || s.to) bits.push(s.from && s.to ? (s.from === s.to ? `${s.from}` : `${s.from}–${s.to}`) : s.from ? `from ${s.from}` : `to ${s.to}`);
  else bits.push('2008–' + Math.max(...idx.matches.map(x => x[0])));
  const name = (list, slugOf, v) => { const x = list.find(y => slugOf(y) === v); return x ? (Array.isArray(x) ? x[0] : x) : v; };
  if (s.team) bits.push(`${s.mode === 'team' ? '' : s.mode === 'bowl' ? 'bowling ' : 'batting '}for ${name(idx.teams, exSlug, s.team)}`);
  if (s.opp) bits.push(`against ${name(idx.teams, exSlug, s.opp)}`);
  if (s.ground) bits.push(`at ${name(idx.grounds, g => g[1], s.ground)}`);
  if (s.phase) bits.push(EX_PHASE[s.phase].toLowerCase());
  if (s.style) bits.push(`against ${EX_STYLE[s.style].toLowerCase()}`);
  if (s.of || s.ot) bits.push(`overs ${s.of || 1}–${s.ot || 20}`);
  if (s.pf || s.pt) bits.push((s.pf || 1) === (s.pt || 11) ? `batting at No. ${s.pf}` : `batting at No. ${s.pf || 1}–${s.pt || 11}`);
  if (s.vs){ const p = idx.people.find(x => x[1] === s.vs); bits.push(`${s.mode === 'bowl' ? 'to' : 'against'} ${p ? p[0] : s.vs}`); }
  if (s.inn) bits.push(s.inn === 1 ? 'batting first' : 'batting second');
  if (s.stage !== undefined && s.stage !== null && s.stage !== '') bits.push(EX_STAGE[s.stage].toLowerCase());
  if (s.venue) bits.push(['', 'at home', 'away', 'at neutral grounds'][s.venue]);
  if (s.bat) bits.push(s.bat === 1 ? 'batting first' : 'chasing');
  if (s.toss) bits.push(s.toss === 1 ? 'after winning the toss' : 'after losing the toss');
  if (model && model.min) bits.push(`${model.min}+ ${s.mode === 'team' ? 'matches' : 'balls'}`);
  return bits.join(' · ');
}

// The explorer's question as a chart [A384]: its sort becomes the measure where a chart can
// draw it, an ordered grouping becomes a line, anything else bars.
function chFromExplorer(q, sort, idx){
  const mode = q.mode === 'bowl' ? 'bowl' : 'bat';
  const measures = CH_MEASURES[mode].map(m => m[0]);
  const s = {type: CH_ORDERED.includes(q.by) ? 'line' : 'bar', mode, by: q.by || 'player',
             m: measures.includes(sort) ? sort : measures[0]};
  for (const f of ['from', 'to', 'phase', 'style', 'inn', 'stage', 'min'])
    if (q[f] !== null && q[f] !== undefined && q[f] !== '') s[f] = q[f];
  if (q.pos) s.pf = s.pt = q.pos;
  if (q.team !== null && q.team !== undefined) s.team = exSlug(idx.teams[q.team]);
  if (q.opp !== null && q.opp !== undefined) s.opp = exSlug(idx.teams[q.opp]);
  if (q.ground !== null && q.ground !== undefined) s.ground = idx.grounds[q.ground][1];
  if (q.player !== null && q.player !== undefined && idx.people[q.player][1]) s.players = [idx.people[q.player][1]];
  return s;
}

// ------------------------------------------------------------------ the page

const CH = {idx: null, c: null, s: null, model: null, teamColours: null};

function chById(id){ return document.getElementById(id); }

// [A386] The groupings a mode offers: balls for batting and bowling, matches for team results.
function chFillGroups(mode){
  const opts = keys => CH_GROUPS.filter(g => keys.includes(g[0])).map(([k, t]) => `<option value="${k}">${chEsc(t)}</option>`).join('');
  chById('chBy').innerHTML = opts(chGroupsFor(mode));
  chById('chBy2').innerHTML = '<option value="">No split</option>' + opts(chGroupsFor(mode).filter(g => CH_SPLITS.includes(g)));
}

function chFillMeasures(mode){
  for (const [id, keep] of [['chM', 'm'], ['chX', 'x']]){
    const el = chById(id), was = el.value;
    el.innerHTML = CH_MEASURES[mode].map(([k, t]) => `<option value="${k}">${chEsc(t)}</option>`).join('');
    if (CH_MEASURES[mode].some(m => m[0] === was)) el.value = was;
  }
}

function chReadForm(){
  const v = id => chById(id).value;
  const n = id => v(id) === '' ? undefined : Number(v(id));
  const s = {type: document.querySelector('.ch-types button[aria-pressed=true]').dataset.type,
             mode: document.querySelector('.ch-mode button[aria-pressed=true]').dataset.mode,
             by: v('chBy'), by2: v('chBy2') || undefined, m: v('chM'), x: v('chX'),
             players: [...document.querySelectorAll('#chPicked [data-slug]')].map(b => b.dataset.slug),
             from: n('chFrom'), to: n('chTo'), team: v('chTeam') || undefined, opp: v('chOpp') || undefined,
             ground: v('chGround') || undefined, phase: n('chPhase'), of: n('chOf'), ot: n('chOt'),
             pf: n('chPf'), pt: n('chPt'), style: n('chStyle'), cum: chById('chCum').checked ? 1 : undefined,
             venue: n('chVenue'), bat: n('chBat'), toss: n('chToss'),
             vs: chSlugOf(v('chVs')),
             inn: n('chInn'), stage: n('chStage'), min: n('chMin'), top: n('chTop'),
             title: v('chTitleIn').trim().slice(0, 80) || undefined};
  if (s.type !== 'scatter') delete s.x;
  if (s.type !== 'line') delete s.cum;
  return s;
}

// A player typed by name, as his slug (or the text, so an unknown name is refused by name).
function chSlugOf(name){
  name = (name || '').trim();
  if (!name) return undefined;
  const p = CH.idx.people.find(x => x[1] && x[0].toLowerCase() === name.toLowerCase());
  return p ? p[1] : name;
}

function chWriteForm(s){
  document.querySelectorAll('.ch-types button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.type === s.type)));
  document.querySelectorAll('.ch-mode button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === s.mode)));
  chFillMeasures(s.mode);
  chFillGroups(s.mode);
  const team = s.mode === 'team';
  document.querySelectorAll('.ch-ball-only').forEach(el => el.classList.toggle('hide', team));
  document.querySelectorAll('.ch-team-only').forEach(el => el.classList.toggle('hide', !team));
  chById('chMinLabel').textContent = team ? 'Min matches' : 'Min balls';
  chById('chMin').placeholder = team ? '0' : '60 for players';
  const set = (id, v) => { chById(id).value = v === undefined || v === null ? '' : String(v); };
  set('chM', s.m); set('chX', s.x || CH_MEASURES[s.mode].find(m => m[0] !== s.m)[0]);
  set('chBy', s.by); set('chBy2', s.by2);
  for (const [id, f] of [['chFrom', 'from'], ['chTo', 'to'], ['chTeam', 'team'], ['chOpp', 'opp'], ['chGround', 'ground'],
                         ['chPhase', 'phase'], ['chOf', 'of'], ['chOt', 'ot'], ['chPf', 'pf'], ['chPt', 'pt'],
                         ['chStyle', 'style'], ['chInn', 'inn'], ['chStage', 'stage'],
                         ['chVenue', 'venue'], ['chBat', 'bat'], ['chToss', 'toss'],
                         ['chMin', 'min'], ['chTop', 'top'], ['chTitleIn', 'title']]) set(id, s[f]);
  chById('chXWrap').classList.toggle('hide', s.type !== 'scatter');
  chById('chCumWrap').classList.toggle('hide', s.type !== 'line');
  chById('chCum').checked = !!s.cum;
  const vsP = s.vs ? CH.idx.people.find(x => x[1] === s.vs) : null;
  chById('chVs').value = s.vs ? (vsP ? vsP[0] : s.vs) : '';
  chById('chVsLabel').textContent = s.mode === 'bowl' ? 'Bowling to' : 'Against bowler';
  chById('chPicked').innerHTML = (s.players || []).map(slug => {
    const p = CH.idx.people.find(x => x[1] === slug);
    return `<button type="button" class="ch-chip" data-slug="${chEsc(slug)}" title="Remove">${chEsc(p ? p[0] : slug)} ×</button>`;
  }).join('');
  chById('chPicked').querySelectorAll('button').forEach(b => b.addEventListener('click', () => { b.remove(); chRun(); }));
}

function chRun(s = chReadForm()){
  if (!CH.idx) return;
  CH.s = s;
  chWriteForm(s);
  history.replaceState(null, '', chToUrl(s).replace('/almanack/charts', location.pathname));
  const model = chModel(s, CH.idx, CH.c, {teamColours: CH.teamColours});
  CH.model = model;
  const note = chById('chNote'), fig = chById('chFig');
  if (model.refused){
    note.innerHTML = '';
    const p = document.createElement('span'); p.textContent = model.refused.msg; note.appendChild(p);
    if (model.refused.fix){
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'act'; b.textContent = 'Fix it';
      b.addEventListener('click', () => chRun({...s, ...model.refused.fix}));
      note.appendChild(b);
    }
    note.classList.remove('hide');
    fig.classList.add('ch-dim');
    chById('chActions').classList.add('hide');
    return;
  }
  note.classList.add('hide');
  fig.classList.remove('ch-dim');
  chById('chTitleOut').textContent = chTitle(s, CH.idx);
  chById('chSub').textContent = chSubtitle(s, CH.idx, model) + (model.note ? ` · ${model.note}` : '');
  const [W, H] = chSize(model, fig.clientWidth);
  fig.innerHTML = chSvg(model, W, H);
  if (W > fig.clientWidth) fig.querySelector('svg').style.cssText = `width:${W}px;max-width:none`;
  chById('chTable').innerHTML = chTableHtml(model);
  chById('chActions').classList.remove('hide');
  const ex = chById('chExplore');
  // [A386] The explorer adds up balls; team results have no explorer question to open.
  if (ex){ ex.classList.toggle('hide', s.mode === 'team'); if (s.mode !== 'team') ex.href = chExplorerUrl(s); }
}

// A chart is drawn at the width it is shown at, so its text stays its real size on a phone.
function chSize(model, width){
  let W = Math.max(320, Math.round(width || 900));
  if (model.type === 'heatmap'){
    // Wider than the screen if it must be: the box scrolls sideways rather than squeeze the cells.
    W = Math.max(W, Math.round(Math.min(190, W * 0.34)) + model.series.length * 36 + 20);
    return [W, 84 + model.cats.length * 28];
  }
  if (model.type === 'strip') return [W, W < 560 ? 340 : 380];
  if (model.type === 'pie' && W < 560) return [W, Math.min(W - 60, 260) + 70 + 30 * model.cats.length];
  if (model.type !== 'pie' && model.type !== 'line' && model.type !== 'scatter' && !CH_ORDERED.includes(model.by))
    return [W, Math.max(260, 110 + model.cats.length * (model.series.length > 1 && model.type === 'bar' ? 14 * model.series.length + 10 : 30))];
  return [W, W < 560 ? 400 : Math.round(Math.min(560, W * 0.6))];
}

// The same question in the explorer's own address, for the table with every column.
function chExplorerUrl(s){
  const p = new URLSearchParams({mode: s.mode, by: s.by === 'howout' ? 'player' : s.by});
  if (s.pf && s.pf === s.pt) p.set('pos', s.pf);
  for (const f of ['from', 'to', 'team', 'opp', 'ground', 'phase', 'style', 'inn', 'stage', 'min'])
    if (s[f] !== undefined && s[f] !== null && s[f] !== '') p.set(f, s[f]);
  if ((s.players || []).length === 1) p.set('player', s.players[0]);
  const sortable = {bat: ['runs', 'sr', 'sixes', 'avg'], bowl: ['wkts', 'econ', 'avg']}[s.mode];
  if (sortable.includes(s.m)) p.set('sort', s.m);
  return '/almanack/explorer?' + p.toString();
}

function chTipOn(e){
  const tip = chById('chTip'), t = e.target.closest && e.target.closest('[data-tip]');
  if (!t){ tip.classList.add('hide'); return; }
  tip.textContent = t.getAttribute('data-tip');
  tip.classList.remove('hide');
  const box = chById('chFigWrap').getBoundingClientRect();
  tip.style.left = Math.min(e.clientX - box.left + 12, box.width - tip.offsetWidth - 4) + 'px';
  tip.style.top = (e.clientY - box.top - tip.offsetHeight - 12) + 'px';
}

function chSvgImage(svg){
  return new Promise(res => {
    const im = new Image();
    im.onload = () => res(im); im.onerror = () => res(null);
    im.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  });
}

// The chart as an image, the size a phone shares as a post, through statcard.js's share ladder.
async function chShareImage(){
  const s = CH.s, model = CH.model;
  if (!model || model.refused) return;
  const title = chTitle(s, CH.idx), sub = chSubtitle(s, CH.idx, model);
  const link = chToUrl(s);
  await scShow(async canvas => {
    const ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height;
    scBackground(ctx, W, H, {deep: '#0f2347', team: '#f5b83d'}, null);
    ctx.fillStyle = '#f5b83d'; ctx.font = `700 22px ${SC_FIGS}`; ctx.textAlign = 'left';
    ctx.fillText('IPL CHARTS · EVERY BALL SINCE 2008', 64, 96);
    const size = scFit(ctx, title, W - 128, 400, 64, SC_DISPLAY, 30);
    ctx.fillStyle = '#ffffff'; ctx.font = `400 ${size}px ${SC_DISPLAY}`; ctx.fillText(title, 64, 176);
    const ss = scFit(ctx, sub, W - 128, 600, 26, SC_BODY, 14);
    ctx.fillStyle = '#aebedb'; ctx.font = `600 ${ss}px ${SC_BODY}`; ctx.fillText(sub, 64, 222);
    // Lines, scatters and columns take the whole space; a pie or a list of bars its own height.
    const tall = model.type === 'line' || model.type === 'scatter' || (model.type !== 'pie' && CH_ORDERED.includes(model.by));
    const ih = tall ? 900 : Math.min(900, chSize(model, 952)[1]);
    const im = await chSvgImage(chSvg(model, 952, ih));
    if (im){ scRound(ctx, 52, 262, 976, ih + 24, 18); ctx.fillStyle = CH_T.panel; ctx.fill(); ctx.drawImage(im, 64, 274, 952, ih); }
    scFooter(ctx, W, H, '/almanack/charts');
  }, 'fine-leg-xi-chart.png', `${title} · ${SITE_ORIGIN}${link}`);
}

async function chCopyLink(btn){
  const url = SITE_ORIGIN + chToUrl(CH.s);
  try { await navigator.clipboard.writeText(url); btn.textContent = 'Link copied'; }
  catch (e){ prompt('Copy this link', url); }
  setTimeout(() => { btn.textContent = 'Copy link'; }, 2000);
}

function chAddPlayer(){
  const input = chById('chPlayer'), name = input.value.trim().toLowerCase();
  if (!name) return;
  const p = CH.idx.people.find(x => x[1] && x[0].toLowerCase() === name);
  if (!p){ chById('chPlayerNote').textContent = 'No player of that name. Pick one from the list.'; return; }
  chById('chPlayerNote').textContent = '';
  const s = chReadForm();
  if (!s.players.includes(p[1])) s.players.push(p[1]);
  input.value = '';
  chRun(s);
}

document.addEventListener('DOMContentLoaded', async () => {
  const box = chById('chBox');
  if (!box) return;
  const status = chById('chStatus');
  if (typeof DecompressionStream === 'undefined'){
    status.textContent = 'This browser cannot open the archive file; the worked examples below still read in full.';
    return;
  }
  status.textContent = 'Loading every ball since 2008…';
  try { await exLoad(box); } catch (e){ status.textContent = 'Could not load the archive. Try again in a moment.'; return; }
  CH.idx = EX.idx; CH.c = EX.c;
  try { CH.teamColours = JSON.parse(chById('chTeamColours').textContent); } catch (e){ CH.teamColours = null; }
  status.textContent = '';
  box.classList.add('ready');
  const opts = (id, items) => { chById(id).insertAdjacentHTML('beforeend', items.map(([v, t]) => `<option value="${chEsc(v)}">${chEsc(t)}</option>`).join('')); };
  const years = [...new Set(CH.idx.matches.map(m => m[0]))].sort();
  opts('chFrom', years.map(y => [y, y])); opts('chTo', years.map(y => [y, y]));
  opts('chTeam', CH.idx.teams.map(t => [exSlug(t), t])); opts('chOpp', CH.idx.teams.map(t => [exSlug(t), t]));
  opts('chGround', CH.idx.grounds.map(g => [g[1], g[0]]).sort((a, b) => a[1].localeCompare(b[1])));
  chById('chPlayers').innerHTML = CH.idx.people.filter(p => p[1]).map(p => `<option value="${chEsc(p[0])}">`).join('');
  const start = location.search.length > 1 ? chFromUrl(location.search) : chFromUrl(box.dataset.start || '');
  chRun(start);
  document.querySelectorAll('.ch-types button, .ch-mode button').forEach(b => b.addEventListener('click', () => {
    const s = chReadForm();
    if (b.dataset.type) s.type = b.dataset.type;
    if (b.dataset.mode && b.dataset.mode !== s.mode){
      const was = s.mode;
      s.mode = b.dataset.mode; s.m = CH_MEASURES[s.mode][0][0];
      // [A386] Moving between balls and whole matches: keep what still means something.
      if (!chGroupsFor(s.mode).includes(s.by)) s.by = s.mode === 'team' ? 'team' : 'season';
      if (s.by2 && !chGroupsFor(s.mode).includes(s.by2)) delete s.by2;
      if (s.mode === 'team'){ s.players = []; CH_BALL_FILTERS.forEach(f => delete s[f]); delete s.min; }
      else if (was === 'team'){ CH_TEAM_FILTERS.forEach(f => delete s[f]); delete s.min; }
      if (s.type === 'scatter') s.x = CH_MEASURES[s.mode].find(m => m[0] !== s.m)[0];
    }
    chRun(s);
  }));
  box.querySelectorAll('select, #chMin, #chTop, #chTitleIn, #chVs, #chCum').forEach(el => el.addEventListener('change', () => chRun()));
  chById('chPlayerAdd').addEventListener('click', chAddPlayer);
  chById('chPlayer').addEventListener('keydown', e => { if (e.key === 'Enter'){ e.preventDefault(); chAddPlayer(); } });
  chById('chFigWrap').addEventListener('pointermove', chTipOn);
  chById('chFigWrap').addEventListener('pointerleave', () => chById('chTip').classList.add('hide'));
  chById('chShare').addEventListener('click', chShareImage);
  chById('chCopy').addEventListener('click', e => chCopyLink(e.currentTarget));
  let width = chById('chFig').clientWidth;
  window.addEventListener('resize', () => {
    const w = chById('chFig').clientWidth;
    if (Math.abs(w - width) > 8 && CH.model && !CH.model.refused){ width = w; chRun(CH.s); }
  });
  document.querySelectorAll('.ch-example').forEach(a => a.addEventListener('click', e => {
    e.preventDefault(); chRun(chFromUrl(new URL(a.href).search)); box.scrollIntoView({behavior: 'smooth', block: 'start'});
  }));
});
