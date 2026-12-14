// [A384] The chart builder. A chart is an explorer question (explorer.js's `exAggregate`, every
// IPL ball since 2008, added up in the browser) plus a chart type and a measure, so it needs no
// server and the whole chart lives in the address. Drawn as SVG with literal colours, so the same
// drawing becomes the shareable image (statcard.js's canvas and share ladder).
//
// The rules that keep a chart honest live in `chRefusal`, and are pure so they are tested:
// a pie only for a total that adds up, split into parts of the whole, at most eight; a line only
// along an order; a split only into series a colour can name.

const CH_TYPES = [['bar', 'Bars'], ['line', 'Line'], ['pie', 'Pie'], ['stacked', 'Stacked'], ['scatter', 'Scatter']];
const CH_ORDERED = ['season', 'position', 'phase', 'innings', 'stage'];
const CH_ADDITIVE = {bat: ['runs', 'balls', 'outs', 'fours', 'sixes'], bowl: ['runs', 'balls', 'wkts', 'sixes']};
const CH_MAX_PARTS = 8;                 // a pie's slices, a stack's parts, a chart's series
const CH_MAX_PLAYERS = 8;
const CH_TOP = 12, CH_TOP_MAX = 25, CH_POINTS = 200;
const CH_PLAYER_MIN = 60;               // the explorer's own floor for a player row
// The dataviz reference palette's dark steps, validated against the site's panel (#0d1c3a):
// worst adjacent colour-blind separation 10.1, every slot over 3:1.
const CH_PALETTE = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'];
const CH_OTHER = '#7c89a3';             // 4.8:1 on the panel
const CH_T = {panel: '#0d1c3a', ink: '#f3f6fb', ink2: '#aebedb', ink3: '#8392b0', grid: '#22314f'};
const CH_FONT = 'Archivo, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';

// What a chart can measure: the explorer's own columns, less the ones that are a single best
// (highest score, best figures) or a count of overs, which reads wrongly on an axis.
const CH_MEASURES = {
  bat: [['runs', 'Runs'], ['balls', 'Balls faced'], ['sr', 'Strike rate'], ['avg', 'Average'], ['outs', 'Dismissals'],
        ['fours', 'Fours'], ['sixes', 'Sixes'], ['dotp', 'Dot ball %'], ['bdry', 'Runs in boundaries %'],
        ['fifties', 'Fifties'], ['hundreds', 'Hundreds'], ['inns', 'Innings']],
  bowl: [['wkts', 'Wickets'], ['runs', 'Runs conceded'], ['balls', 'Balls bowled'], ['econ', 'Economy'],
         ['avg', 'Average'], ['sr', 'Strike rate'], ['dotp', 'Dot ball %'], ['sixes', 'Sixes conceded'],
         ['w4', 'Four-wicket hauls'], ['inns', 'Innings']],
};
const CH_GROUPS = [['season', 'Season'], ['player', 'Player'], ['team', 'Team'], ['opponent', 'Opponent'],
  ['ground', 'Ground'], ['phase', 'Phase'], ['position', 'Batting position'], ['style', 'Pace or spin'],
  ['innings', 'Innings'], ['stage', 'Stage'], ['howout', 'How out']];
// A split is a set of series told apart by colour, so it must be a set a colour can name.
const CH_SPLITS = ['player', 'team', 'opponent', 'phase', 'position', 'style', 'innings', 'stage', 'howout'];
// A pie or a stack's parts, likewise: nineteen seasons or forty grounds cannot be read as slices.
const CH_PARTS = CH_SPLITS;
const CH_FIELDS = ['type', 'mode', 'by', 'by2', 'm', 'x', 'players', 'from', 'to', 'team', 'opp', 'ground',
  'phase', 'pos', 'style', 'inn', 'stage', 'min', 'top', 'title'];
const CH_NUM = ['from', 'to', 'phase', 'pos', 'style', 'inn', 'stage', 'min', 'top'];

function chCol(mode, key){
  const cols = mode === 'bowl' ? EX_BOWL_COLS : EX_BAT_COLS;
  return cols.find(c => c[0] === key);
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
function chLowBetter(mode, key){ return exLowFirst(mode !== 'bowl', key); }
function chAdditive(mode, key){ return (CH_ADDITIVE[mode] || []).includes(key); }

// ------------------------------------------------------------------ the rules

// Why a chart cannot be drawn as asked, and what would draw it: {msg, fix} or null. Pure.
function chRefusal(s){
  const mode = s.mode === 'bowl' ? 'bowl' : 'bat';
  const measures = CH_MEASURES[mode].map(m => m[0]);
  const ml = chMeasureLabel(mode, s.m), what = mode === 'bowl' ? 'wickets' : 'dismissals';
  if (!CH_TYPES.some(t => t[0] === s.type)) return {msg: 'Pick a chart type.', fix: {type: 'bar'}};
  if (!measures.includes(s.m)) return {msg: 'Pick something to measure.', fix: {m: measures[0]}};
  if (!CH_GROUPS.some(g => g[0] === s.by)) return {msg: 'Pick what to show the figures by.', fix: {by: 'season'}};
  if (s.by2 && s.by2 === s.by) return {msg: 'Split by something other than what the chart is already by.', fix: {by2: ''}};
  if (s.by2 && !CH_SPLITS.includes(s.by2))
    return {msg: `There are too many ${chGroupLabel(s.by2, mode).toLowerCase()}s to tell apart by colour. Put them along the bottom instead.`,
            fix: {by: s.by2, by2: ''}};
  if ((s.players || []).length > CH_MAX_PLAYERS)
    return {msg: `A chart can follow at most ${CH_MAX_PLAYERS} players.`, fix: {players: s.players.slice(0, CH_MAX_PLAYERS)}};
  if (s.by2 === 'player' && !(s.players || []).length)
    return {msg: 'Pick the players to split by, up to eight.', fix: {by2: ''}};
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
  s.type = s.type || 'bar'; s.mode = s.mode === 'bowl' ? 'bowl' : 'bat';
  s.by = s.by || 'season'; s.m = s.m || (s.mode === 'bowl' ? 'wkts' : 'runs');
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
  for (const f of ['from', 'to', 'phase', 'pos', 'style', 'inn', 'stage']) q[f] = s[f] ?? null;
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
  // A scatter marks its players instead of keeping only them.
  q.players = s.type === 'scatter' ? null : ids;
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
    default: return String(k);
  }
}

// A group's own order, where it has one: phases powerplay to death, then unknown; positions 1-11.
function chDomainRank(by, k){
  if (by === 'phase' || by === 'style') return k === 0 ? 99 : k;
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
  for (const k of ['inns', 'runs', 'balls', 'outs', 'fours', 'sixes', 'dots', 'wkts', 'fifties', 'hundreds', 'w4'])
    if (k in b) o[k] = (o[k] || 0) + b[k];
  return o;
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

  if (s.type === 'scatter'){
    const res = exAggregate(idx, c, {...q, by2: null});
    let pts = Object.entries(res).filter(([, r]) => r.balls >= min)
      .map(([k, r]) => ({key: Number(k), label: chText(s.by, Number(k), idx), x: chValue(mode, s.x, r),
                         y: chValue(mode, s.m, r), balls: r.balls, mark: s.by === 'player' && ids.includes(Number(k))}))
      .filter(p => p.x !== null && p.y !== null);
    const all = pts.length;
    pts.sort((a, b) => b.balls - a.balls || a.key - b.key);
    pts = pts.slice(0, CH_POINTS);
    if (all > pts.length) base.note = `The ${pts.length} with the most balls of ${all}.`;
    return {...base, xMeasure: chMeasureLabel(mode, s.x), xPlaces: chCol(mode, s.x)[3], points: pts};
  }

  const whole = exAggregate(idx, c, {...q, by2: null});
  let cats = Object.keys(whole).map(Number).filter(k => whole[k].balls >= min || how);

  if (!s.by2){
    let rows = cats.map(k => ({key: k, label: chText(s.by, k, idx), value: chValue(mode, s.m, whole[k]), raw: whole[k]}))
      .filter(r => r.value !== null);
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
    return {...base, cats: rows.map(r => ({key: r.key, label: r.label})),
            series: [{key: 'all', label: base.measure, colour: CH_PALETTE[0], values: rows.map(r => r.value),
                      colours: rows.map(r => r.other ? CH_OTHER : named[parts.indexOf(r.key)])}]};
  }

  // Two groupings: categories along the axis, series split by colour.
  const res = exAggregate(idx, c, q);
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
  if (keys.length > CH_MAX_PARTS){
    const big = [...keys].sort((a, b) => (seriesTotal.get(b).balls - seriesTotal.get(a).balls) || a - b);
    if (chAdditive(mode, s.m)){
      const keep = new Set(big.slice(0, CH_MAX_PARTS - 1));
      other = keys.filter(k => !keep.has(k));
      keys = keys.filter(k => keep.has(k));
    } else {
      const keep = new Set(big.slice(0, CH_MAX_PARTS));
      keys = keys.filter(k => keep.has(k));
      base.note = (base.note ? base.note + ' ' : '') + `The ${CH_MAX_PARTS} with the most balls.`;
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
  const vals = ser.flatMap(s => s.values).filter(v => v !== null);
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
    if (ends){
      const last = s.values.map((v, i) => [v, i]).filter(([v]) => v !== null).pop();
      if (last) out += `<text x="${X(last[1]) + 10}" y="${ax.Y(last[0]) + 4}" fill="${CH_T.ink}" font-size="12">${chEsc(chClip(ser.length > 1 ? s.label : chFmt(last[0], model.places), 16))}</text>`;
    }
  });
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
  const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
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
  out += pts.filter(p => !p.mark).map(draw).join('') + pts.filter(p => p.mark).map(draw).join('');
  for (const p of pts) if (named.has(p.key))
    out += `<text x="${X(p.x) + 8}" y="${ax.Y(p.y) - 8}" fill="${CH_T.ink}" font-size="12">${chEsc(chClip(p.label, 20))}</text>`;
  return out;
}

function chEmpty(W, H){
  return `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="${CH_T.ink2}" font-size="15">Nothing in the archive matches that. Loosen a filter.</text>`;
}

// The same numbers as a table, so nothing the chart shows is only in its colours.
function chTableHtml(model){
  if (model.type === 'scatter'){
    const rows = [...model.points].sort((a, b) => b.y - a.y);
    return `<table class="hx-table ch-table"><thead><tr><th>${chEsc(chGroupLabel(model.by, model.mode))}</th><th class="n">${chEsc(model.xMeasure)}</th><th class="n">${chEsc(model.measure)}</th></tr></thead><tbody>`
      + rows.map(p => `<tr><td>${chEsc(p.label)}</td><td class="n">${chFmt(p.x, model.xPlaces)}</td><td class="n">${chFmt(p.y, model.places)}</td></tr>`).join('') + '</tbody></table>';
  }
  const ser = model.series, multi = ser.length > 1;
  const head = `<tr><th>${chEsc(chGroupLabel(model.by, model.mode))}</th>` + (multi ? ser.map(s => `<th class="n">${chEsc(s.label)}</th>`).join('') : `<th class="n">${chEsc(model.measure)}</th>`) + '</tr>';
  const body = model.cats.map((c, i) => `<tr><td>${chEsc(c.label)}</td>` + ser.map(s => `<td class="n">${chFmt(s.values[i], model.places)}</td>`).join('') + '</tr>').join('');
  return `<table class="hx-table ch-table"><thead>${head}</thead><tbody>${body}</tbody></table>`;
}

// ------------------------------------------------------------------ words

function chTitle(s, idx){
  if (s.title) return s.title;
  const mode = s.mode, m = chMeasureLabel(mode, s.m);
  const names = (s.players || []).map(slug => { const p = idx.people.find(x => x[1] === slug); return p ? p[0] : slug; });
  const who = names.length ? (names.length <= 3 ? names.join(', ') : `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`) + ': ' : '';
  // A scatter marks its players rather than keeping only them, so they do not lead its title.
  if (s.type === 'scatter') return `${m} against ${chMeasureLabel(mode, s.x).toLowerCase()}, by ${chGroupLabel(s.by, mode).toLowerCase()}`;
  if (s.by === 'howout' && !s.by2) return `${who}${chGroupLabel(s.by, mode)}`;
  return `${who}${m} by ${chGroupLabel(s.by, mode).toLowerCase()}${s.by2 && s.by2 !== 'player' ? ` and ${chGroupLabel(s.by2, mode).toLowerCase()}` : ''}`;
}

function chSubtitle(s, idx, model){
  const bits = [s.mode === 'bowl' ? 'Bowling' : 'Batting'];
  if (s.from || s.to) bits.push(s.from && s.to ? (s.from === s.to ? `${s.from}` : `${s.from}–${s.to}`) : s.from ? `from ${s.from}` : `to ${s.to}`);
  else bits.push('2008–' + Math.max(...idx.matches.map(x => x[0])));
  const name = (list, slugOf, v) => { const x = list.find(y => slugOf(y) === v); return x ? (Array.isArray(x) ? x[0] : x) : v; };
  if (s.team) bits.push(`${s.mode === 'bowl' ? 'bowling' : 'batting'} for ${name(idx.teams, exSlug, s.team)}`);
  if (s.opp) bits.push(`against ${name(idx.teams, exSlug, s.opp)}`);
  if (s.ground) bits.push(`at ${name(idx.grounds, g => g[1], s.ground)}`);
  if (s.phase) bits.push(EX_PHASE[s.phase].toLowerCase());
  if (s.style) bits.push(`against ${EX_STYLE[s.style].toLowerCase()}`);
  if (s.pos) bits.push(`batting at No. ${s.pos}`);
  if (s.inn) bits.push(s.inn === 1 ? 'batting first' : 'batting second');
  if (s.stage !== undefined && s.stage !== null && s.stage !== '') bits.push(EX_STAGE[s.stage].toLowerCase());
  if (model && model.min) bits.push(`${model.min}+ balls`);
  return bits.join(' · ');
}

// The explorer's question as a chart [A384]: its sort becomes the measure where a chart can
// draw it, an ordered grouping becomes a line, anything else bars.
function chFromExplorer(q, sort, idx){
  const mode = q.mode === 'bowl' ? 'bowl' : 'bat';
  const measures = CH_MEASURES[mode].map(m => m[0]);
  const s = {type: CH_ORDERED.includes(q.by) ? 'line' : 'bar', mode, by: q.by || 'player',
             m: measures.includes(sort) ? sort : measures[0]};
  for (const f of ['from', 'to', 'phase', 'pos', 'style', 'inn', 'stage', 'min'])
    if (q[f] !== null && q[f] !== undefined && q[f] !== '') s[f] = q[f];
  if (q.team !== null && q.team !== undefined) s.team = exSlug(idx.teams[q.team]);
  if (q.opp !== null && q.opp !== undefined) s.opp = exSlug(idx.teams[q.opp]);
  if (q.ground !== null && q.ground !== undefined) s.ground = idx.grounds[q.ground][1];
  if (q.player !== null && q.player !== undefined && idx.people[q.player][1]) s.players = [idx.people[q.player][1]];
  return s;
}

// ------------------------------------------------------------------ the page

const CH = {idx: null, c: null, s: null, model: null, teamColours: null};

function chById(id){ return document.getElementById(id); }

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
             ground: v('chGround') || undefined, phase: n('chPhase'), pos: n('chPos'), style: n('chStyle'),
             inn: n('chInn'), stage: n('chStage'), min: n('chMin'), top: n('chTop'),
             title: v('chTitleIn').trim().slice(0, 80) || undefined};
  if (s.type !== 'scatter') delete s.x;
  return s;
}

function chWriteForm(s){
  document.querySelectorAll('.ch-types button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.type === s.type)));
  document.querySelectorAll('.ch-mode button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === s.mode)));
  chFillMeasures(s.mode);
  const set = (id, v) => { chById(id).value = v === undefined || v === null ? '' : String(v); };
  set('chM', s.m); set('chX', s.x || CH_MEASURES[s.mode].find(m => m[0] !== s.m)[0]);
  set('chBy', s.by); set('chBy2', s.by2);
  for (const [id, f] of [['chFrom', 'from'], ['chTo', 'to'], ['chTeam', 'team'], ['chOpp', 'opp'], ['chGround', 'ground'],
                         ['chPhase', 'phase'], ['chPos', 'pos'], ['chStyle', 'style'], ['chInn', 'inn'], ['chStage', 'stage'],
                         ['chMin', 'min'], ['chTop', 'top'], ['chTitleIn', 'title']]) set(id, s[f]);
  chById('chXWrap').classList.toggle('hide', s.type !== 'scatter');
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
  chById('chTable').innerHTML = chTableHtml(model);
  chById('chActions').classList.remove('hide');
  const ex = chById('chExplore');
  if (ex) ex.href = chExplorerUrl(s);
}

// A chart is drawn at the width it is shown at, so its text stays its real size on a phone.
function chSize(model, width){
  const W = Math.max(320, Math.round(width || 900));
  if (model.type === 'pie' && W < 560) return [W, Math.min(W - 60, 260) + 70 + 30 * model.cats.length];
  if (model.type !== 'pie' && model.type !== 'line' && model.type !== 'scatter' && !CH_ORDERED.includes(model.by))
    return [W, Math.max(260, 110 + model.cats.length * (model.series.length > 1 && model.type === 'bar' ? 14 * model.series.length + 10 : 30))];
  return [W, W < 560 ? 400 : Math.round(Math.min(560, W * 0.6))];
}

// The same question in the explorer's own address, for the table with every column.
function chExplorerUrl(s){
  const p = new URLSearchParams({mode: s.mode, by: s.by === 'howout' ? 'player' : s.by});
  for (const f of ['from', 'to', 'team', 'opp', 'ground', 'phase', 'pos', 'style', 'inn', 'stage', 'min'])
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
    if (b.dataset.mode && b.dataset.mode !== s.mode){ s.mode = b.dataset.mode; s.m = CH_MEASURES[s.mode][0][0]; }
    chRun(s);
  }));
  box.querySelectorAll('select, #chMin, #chTop, #chTitleIn').forEach(el => el.addEventListener('change', () => chRun()));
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
