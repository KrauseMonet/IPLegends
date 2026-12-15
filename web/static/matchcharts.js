// [A386] A real match's four charts on the replay page: the worm, the Manhattan, the run rate and
// the partnerships, from the figures the server worked out (game/match_charts.py). Drawn as SVG
// with charts.js's helpers and literal colours, so the same drawing becomes the shareable image.
// Each side wears its own team colour; names and numbers stay in the text inks.

const MC_KINDS = [['worm', 'Worm'], ['manhattan', 'Manhattan'], ['rate', 'Run rate'], ['stands', 'Partnerships']];
const MC = {kind: 'worm', match: null};
// Six sixes an over: a required rate past this cannot be scored, so the line stops there.
const MC_RATE_CAP = 36;

function mcMix(hex, toward, f){
  const a = parseInt(hex.slice(1), 16), b = parseInt(toward.slice(1), 16);
  const ch = s => Math.round(((a >> s) & 255) * (1 - f) + ((b >> s) & 255) * f);
  return '#' + [16, 8, 0].map(s => ch(s).toString(16).padStart(2, '0')).join('');
}

// The sides as series: name, colour, and which innings is theirs.
function mcSides(c){
  return c.innings.map((i, n) => ({label: i.short.replace(/ \d{4}$/, ''), name: i.name,
    colour: i.colour || CH_PALETTE[n], inn: i}));
}

function mcOvers(c){
  const sched = Math.max(...c.innings.map(i => Math.ceil((i.scheduled || 120) / 6)), ...c.innings.map(i => i.overs.length), 1);
  return Math.min(Math.max(sched, 1), 20);
}

// The run rate a side had after each over, and a chase's required rate.
function mcRates(c){
  return c.innings.map((i, n) => ({
    rate: i.overs.map(o => o.legal ? 6 * o.total / o.legal : null),
    need: n === 1 && c.target ? i.overs.map(o => mcRequired(c.target, o.total, o.legal)) : null,
  }));
}

function mcRequired(t, total, legal){
  const need = t.runs - total, left = (t.balls || 0) - legal;
  return need <= 0 || left <= 0 ? null : 6 * need / left;
}

function mcSvg(kind, c, W, H){
  const head = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" `
    + `font-family='${CH_FONT}' role="img">`;
  const body = kind === 'manhattan' ? mcManhattan(c, W, H) : kind === 'rate' ? mcRate(c, W, H)
    : kind === 'stands' ? mcStands(c, W, H) : mcWorm(c, W, H);
  return head + `<rect width="${W}" height="${H}" fill="${CH_T.panel}"/>` + body + '</svg>';
}

function mcOverAxis(n, x0, x1, y0){
  const X = v => x0 + v / n * (x1 - x0);
  let out = '';
  const step = n > 10 ? 2 : 1;
  for (let v = 0; v <= n; v += step)
    out += `<text x="${X(v).toFixed(1)}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${v}</text>`;
  out += `<text x="${x1}" y="${y0 + 36}" text-anchor="end" fill="${CH_T.ink2}" font-size="12">Overs</text>`;
  return {svg: out, X};
}

function mcWorm(c, W, H){
  const sides = mcSides(c), n = mcOvers(c);
  const leg = chLegend(sides, 20, 26, W);
  const max = Math.max(1, ...c.innings.map(i => i.runs), c.target ? c.target.runs : 0);
  const ticks = chTicks(0, max);
  const x0 = 56, x1 = W - 90, y1 = 26 + leg.h + 26, y0 = H - 52;
  const ax = chAxisY(ticks, y0, y1, x0, x1, 'Runs');
  const xa = mcOverAxis(n, x0, x1, y0);
  let out = leg.svg + ax.svg + xa.svg;
  if (c.target){
    const y = ax.Y(c.target.runs);
    out += chRefLine(x0, y, x1, y)
      + `<text x="${x0 + 8}" y="${y - 6}" fill="${CH_T.ink2}" font-size="12" font-weight="600">Target ${c.target.runs}</text>`;
  }
  sides.forEach(s => {
    const pts = [[0, 0]].concat(s.inn.overs.map(o => [o.x, o.total]));
    out += `<path d="${pts.map((p, i) => `${i ? 'L' : 'M'}${xa.X(p[0]).toFixed(1)},${ax.Y(p[1]).toFixed(1)}`).join('')}" `
      + `fill="none" stroke="${s.colour}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    s.inn.overs.forEach(o => {
      out += `<circle cx="${xa.X(o.x).toFixed(1)}" cy="${ax.Y(o.total).toFixed(1)}" r="9" fill="transparent" `
        + `data-tip="${chEsc(`${s.label} after ${o.x} ov: ${o.total}/${o.down}`)}"/>`;
    });
    s.inn.wickets_fell.forEach(w => {
      out += `<circle cx="${xa.X(w.x).toFixed(1)}" cy="${ax.Y(w.runs).toFixed(1)}" r="5" fill="${s.colour}" stroke="${CH_T.panel}" `
        + `stroke-width="2" data-tip="${chEsc(`${s.label} ${w.runs}/${w.n} (${w.over} ov): ${w.who}, ${w.how}`)}"/>`;
    });
    const end = s.inn.overs[s.inn.overs.length - 1];
    if (end) out += `<text x="${xa.X(end.x) + 8}" y="${ax.Y(end.total) + 4}" fill="${CH_T.ink}" font-size="12">${s.inn.runs}/${s.inn.wickets}</text>`;
  });
  return out;
}

function mcManhattan(c, W, H){
  const sides = mcSides(c), n = mcOvers(c);
  const leg = chLegend(sides, 20, 26, W);
  const max = Math.max(1, ...c.innings.flatMap(i => i.overs.map(o => o.runs)));
  const ticks = chTicks(0, max);
  const x0 = 56, x1 = W - 20, y1 = 26 + leg.h + 30, y0 = H - 52;
  const ax = chAxisY(ticks, y0, y1, x0, x1, 'Runs in the over');
  let out = leg.svg + ax.svg;
  const band = (x1 - x0) / n, thick = Math.min(18, (band - 4) / sides.length);
  for (let v = 1; v <= n; v++)
    if (n <= 12 || v % 2 === 1)
      out += `<text x="${(x0 + band * (v - 0.5)).toFixed(1)}" y="${y0 + 18}" text-anchor="middle" fill="${CH_T.ink3}" font-size="12">${v}</text>`;
  out += `<text x="${x1}" y="${y0 + 36}" text-anchor="end" fill="${CH_T.ink2}" font-size="12">Over · ● a wicket</text>`;
  sides.forEach((s, j) => {
    s.inn.overs.forEach(o => {
      const cx = x0 + band * (o.over - 1) + (band - thick * sides.length) / 2 + j * thick;
      const top = ax.Y(o.runs);
      const tip = `${s.label}, over ${o.over} (${o.bowler}): ${o.runs} run${o.runs === 1 ? '' : 's'}`
        + (o.wickets ? `, ${o.wickets} wicket${o.wickets === 1 ? '' : 's'}` : '');
      out += chBar(cx, top, thick - 2, y0 - top, false, s.colour, tip);
      for (let k = 0; k < o.wickets; k++)
        out += `<circle cx="${(cx + (thick - 2) / 2).toFixed(1)}" cy="${(top - 7 - k * 11).toFixed(1)}" r="4" fill="${CH_T.ink}" `
          + `stroke="${s.colour}" stroke-width="2" data-tip="${chEsc(tip)}"/>`;
    });
  });
  return out;
}

function mcRate(c, W, H){
  const sides = mcSides(c), n = mcOvers(c), rates = mcRates(c);
  const series = sides.map((s, i) => ({label: s.label, colour: s.colour, values: rates[i].rate}));
  const raw = rates[1] && rates[1].need;
  // Past six sixes an over the chase is out of reach: the line ends where it went past.
  const need = raw && raw.map(v => v === null || v > MC_RATE_CAP ? null : v);
  const gone = raw ? raw.findIndex(v => v !== null && v > MC_RATE_CAP) : -1;
  const shown = series.concat(need ? [{label: `${sides[1].label} needed`, colour: CH_T.ink2, values: need, dashed: true}] : []);
  const leg = chLegend(shown, 20, 26, W);
  const vals = shown.flatMap(s => s.values).filter(v => v !== null);
  const ticks = chTicks(0, Math.max(1, ...vals));
  const x0 = 56, x1 = W - 70, y1 = 26 + leg.h + 26, y0 = H - 52;
  const ax = chAxisY(ticks, y0, y1, x0, x1, 'Runs an over');
  const xa = mcOverAxis(n, x0, x1, y0);
  let out = leg.svg + ax.svg + xa.svg;
  shown.forEach((s, j) => {
    const inn = (j < sides.length ? sides[j] : sides[1]).inn;
    let d = '', pen = false;
    s.values.forEach((v, i) => {
      if (v === null){ pen = false; return; }
      d += `${pen ? 'L' : 'M'}${xa.X(inn.overs[i].x).toFixed(1)},${ax.Y(v).toFixed(1)}`; pen = true;
    });
    out += `<path d="${d}" fill="none" stroke="${s.colour}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"`
      + `${s.dashed ? ' stroke-dasharray="6 4"' : ''}/>`;
    s.values.forEach((v, i) => {
      if (v === null) return;
      out += `<circle cx="${xa.X(inn.overs[i].x).toFixed(1)}" cy="${ax.Y(v).toFixed(1)}" r="${s.dashed ? 3 : 4}" fill="${s.colour}" `
        + `stroke="${CH_T.panel}" stroke-width="2" data-tip="${chEsc(`${s.label} after ${inn.overs[i].x} ov: ${v.toFixed(2)} an over`)}"/>`;
    });
  });
  if (gone > 0 && need[gone - 1] !== null){
    const o = sides[1].inn.overs[gone - 1];
    out += `<text x="${xa.X(o.x) - 6}" y="${ax.Y(need[gone - 1]) - 10}" text-anchor="end" fill="${CH_T.ink2}" font-size="12">`
      + `past ${MC_RATE_CAP} an over from here</text>`;
  }
  return out;
}

// Each stand as a bar either side of a centre line: the batter who came in first to the left,
// the other to the right, each in the side's colour (the second a lighter step of it). Extras
// belong to neither and are in the words.
function mcStands(c, W, H){
  const sides = mcSides(c);
  const max = Math.max(1, ...c.innings.flatMap(i => i.partnerships.flatMap(p => [p.a_runs, p.b_runs])));
  const narrow = W < 560;
  const mid = W / 2, half = narrow ? (W - 40) / 2 : Math.min(W * 0.22, 220), row = narrow ? 54 : 34;
  let out = '', y = 28;
  sides.forEach(s => {
    const light = mcMix(s.colour, '#ffffff', 0.45);
    out += `<text x="20" y="${y}" fill="${CH_T.ink}" font-size="15" font-weight="700">${chEsc(s.name)}</text>`
      + `<text x="${W - 20}" y="${y}" text-anchor="end" fill="${CH_T.ink2}" font-size="13">${s.inn.runs}/${s.inn.wickets}</text>`;
    y += 18;
    s.inn.partnerships.forEach(p => {
      const cy = y + row / 2, la = half * p.a_runs / max, lb = half * p.b_runs / max;
      const what = `${mcOrdinal(p.wicket)} wkt: ${p.runs} (${p.balls})${p.end === 'unbroken' ? ' unbroken' : p.end === 'retired' ? ', ended by a retirement' : ''}`;
      const tip = `${what} · ${p.a} ${p.a_runs} (${p.a_balls}), ${p.b} ${p.b_runs} (${p.b_balls})${p.extras ? `, ${p.extras} extras` : ''}`;
      if (narrow){
        // A phone: the stand's number and both batters on two lines, the bar under them.
        const by = y + 38;
        out += `<text x="20" y="${y + 13}" fill="${CH_T.ink3}" font-size="12">${mcOrdinal(p.wicket)} wkt · `
            + `<tspan fill="${CH_T.ink}" font-weight="700">${p.runs}</tspan> (${p.balls})${p.end === 'unbroken' ? '*' : ''}</text>`
          + `<text x="20" y="${y + 29}" fill="${CH_T.ink2}" font-size="12">${chEsc(chClip(p.a, 15))} <tspan fill="${CH_T.ink}" font-weight="700">${p.a_runs}</tspan> (${p.a_balls})</text>`
          + `<text x="${W - 20}" y="${y + 29}" text-anchor="end" fill="${CH_T.ink2}" font-size="12"><tspan fill="${CH_T.ink}" font-weight="700">${p.b_runs}</tspan> (${p.b_balls}) ${chEsc(chClip(p.b, 15))}</text>`
          + `<line x1="${mid}" x2="${mid}" y1="${by - 3}" y2="${by + 13}" stroke="${CH_T.grid}"/>`
          + mcBarLeft(mid, by, la, 10, s.colour, tip) + chBar(mid, by, lb, 10, true, light, tip);
        y += row;
        return;
      }
      out += `<line x1="${mid}" x2="${mid}" y1="${y + 4}" y2="${y + row - 4}" stroke="${CH_T.grid}"/>`;
      out += mcBarLeft(mid, cy - 7, la, 14, s.colour, tip) + chBar(mid, cy - 7, lb, 14, true, light, tip);
      out += `<text x="${mid - half - 10}" y="${cy + 4}" text-anchor="end" fill="${CH_T.ink2}" font-size="12">${chEsc(chClip(p.a, 18))} <tspan fill="${CH_T.ink}" font-weight="700">${p.a_runs}</tspan> (${p.a_balls})</text>`
        + `<text x="${mid + half + 10}" y="${cy + 4}" fill="${CH_T.ink2}" font-size="12"><tspan fill="${CH_T.ink}" font-weight="700">${p.b_runs}</tspan> (${p.b_balls}) ${chEsc(chClip(p.b, 18))}</text>`
        + `<text x="20" y="${cy + 4}" fill="${CH_T.ink3}" font-size="12">${mcOrdinal(p.wicket)}</text>`
        + `<text x="${W - 20}" y="${cy + 4}" text-anchor="end" fill="${CH_T.ink}" font-size="12" font-weight="700">${p.runs}`
        + `<tspan fill="${CH_T.ink3}" font-weight="400"> (${p.balls})${p.end === 'unbroken' ? '*' : ''}</tspan></text>`;
      y += row;
    });
    y += 30;
  });
  return out;
}

// A bar growing leftwards from `x`, its rounded end on the left.
function mcBarLeft(x, y, w, h, colour, tip){
  if (w <= 0) return '';
  const r = Math.min(4, h / 2, w), l = x - w;
  return `<path d="M${x},${y}H${l + r}Q${l},${y} ${l},${y + r}V${y + h - r}Q${l},${y + h} ${l + r},${y + h}H${x}Z" `
    + `fill="${colour}" data-tip="${chEsc(tip)}"/>`;
}

function mcOverText(balls){ return balls % 6 ? `${Math.floor(balls / 6)}.${balls % 6}` : String(balls / 6); }

function mcOrdinal(n){ return n + ({1: 'st', 2: 'nd', 3: 'rd'}[n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] || 'th'); }

function mcSize(kind, c, width){
  const W = Math.max(320, Math.round(width || 900));
  if (kind === 'stands'){
    const rows = c.innings.reduce((t, i) => t + i.partnerships.length, 0);
    return [W, 28 + c.innings.length * 48 + rows * (W < 560 ? 54 : 34)];
  }
  return [W, W < 560 ? 360 : Math.round(Math.min(480, W * 0.55))];
}

// The numbers behind the charts, for reading without the drawing.
function mcTable(kind, c){
  const sides = mcSides(c);
  if (kind === 'stands'){
    return sides.map(s => `<h4>${chEsc(s.name)}</h4><table class="hx-table ch-table"><thead><tr><th>Wicket</th><th>Batters</th>`
      + `<th class="n">Runs</th><th class="n">Balls</th><th class="n">Extras</th></tr></thead><tbody>`
      + s.inn.partnerships.map(p => `<tr><td>${mcOrdinal(p.wicket)}</td><td>${chEsc(p.a)} ${p.a_runs} (${p.a_balls}), `
        + `${chEsc(p.b)} ${p.b_runs} (${p.b_balls})${p.end === 'unbroken' ? ', unbroken' : p.end === 'retired' ? ', ended by a retirement' : ''}</td>`
        + `<td class="n">${p.runs}</td><td class="n">${p.balls}</td><td class="n">${p.extras}</td></tr>`).join('')
      + '</tbody></table>').join('');
  }
  const rates = mcRates(c), n = Math.max(...c.innings.map(i => i.overs.length));
  const head = sides.map(s => `<th class="n">${chEsc(s.label)} runs</th><th class="n">Score</th><th class="n">Rate</th>`).join('')
    + (c.target && sides[1] ? `<th class="n">${chEsc(sides[1].label)} needed</th>` : '');
  let rows = '';
  for (let k = 0; k < n; k++){
    rows += `<tr><td>${k + 1}</td>` + sides.map((s, j) => {
      const o = s.inn.overs[k];
      return o ? `<td class="n">${o.runs}${o.wickets ? ' · ' + o.wickets + 'w' : ''}</td><td class="n">${o.total}/${o.down}</td>`
        + `<td class="n">${chFmt(rates[j].rate[k], 2)}</td>` : '<td></td><td></td><td></td>';
    }).join('') + (c.target && sides[1] ? `<td class="n">${chFmt(rates[1].need ? rates[1].need[k] : null, 2)}</td>` : '') + '</tr>';
  }
  return `<table class="hx-table ch-table"><thead><tr><th>Over</th>${head}</tr></thead><tbody>${rows}</tbody></table>`;
}

function mcTitle(kind){ return MC_KINDS.find(k => k[0] === kind)[1]; }

function mcSubtitle(m){
  const r = m.result;
  return `${r.home_name || r.home} v ${r.away_name || r.away} · ${m.stage} · ${rpDay(m.day)}`;
}

function mcSection(m){
  if (!m.charts || !m.charts.innings || !m.charts.innings.length) return '';
  const tabs = MC_KINDS.map(([k, t]) => `<button type="button" data-mc="${k}" aria-pressed="${k === MC.kind}">${t}</button>`).join('');
  const t = m.charts.target;
  return `<section class="al-mc">
      <h2>Match charts</h2>
      <div class="al-switch ch-types al-mc-tabs" role="group" aria-label="Chart">${tabs}</div>
      <div class="ch-fig-wrap" id="mcWrap"><div class="ch-fig" id="mcFig"></div><div class="ch-tip hide" id="mcTip"></div></div>
      <p class="hx-note" id="mcNote">${t ? `The chase's target was ${t.runs} off ${mcOverText(t.balls)} overs${t.runs !== m.charts.innings[0].runs + 1 ? ', a revised target' : ''}. ` : ''}A partnership is every ball the same two batters were together, extras included.</p>
      <div class="actions"><button class="act" id="mcShare">Share this chart</button></div>
      <details class="ch-numbers"><summary>The numbers</summary><div id="mcTable"></div></details>
    </section>`;
}

function mcDraw(){
  const m = MC.match, fig = document.getElementById('mcFig');
  if (!m || !fig) return;
  const [W, H] = mcSize(MC.kind, m.charts, fig.clientWidth);
  fig.innerHTML = mcSvg(MC.kind, m.charts, W, H);
  document.getElementById('mcTable').innerHTML = mcTable(MC.kind, m.charts);
  document.querySelectorAll('[data-mc]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mc === MC.kind)));
}

function mcTipOn(e){
  const tip = document.getElementById('mcTip'), t = e.target.closest && e.target.closest('[data-tip]');
  if (!t){ tip.classList.add('hide'); return; }
  tip.textContent = t.getAttribute('data-tip');
  tip.classList.remove('hide');
  const box = document.getElementById('mcWrap').getBoundingClientRect();
  tip.style.left = Math.max(4, Math.min(e.clientX - box.left + 12, box.width - tip.offsetWidth - 4)) + 'px';
  tip.style.top = (e.clientY - box.top - tip.offsetHeight - 12) + 'px';
}

async function mcShare(){
  const m = MC.match;
  if (!m) return;
  const title = mcTitle(MC.kind), sub = mcSubtitle(m);
  await scShow(async canvas => {
    const ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height;
    scBackground(ctx, W, H, {deep: '#0f2347', team: '#f5b83d'}, null);
    ctx.fillStyle = '#f5b83d'; ctx.font = `700 22px ${SC_FIGS}`; ctx.textAlign = 'left';
    ctx.fillText('IPL MATCH CHARTS', 64, 96);
    const size = scFit(ctx, title, W - 128, 400, 64, SC_DISPLAY, 30);
    ctx.fillStyle = '#ffffff'; ctx.font = `400 ${size}px ${SC_DISPLAY}`; ctx.fillText(title, 64, 176);
    const ss = scFit(ctx, sub, W - 128, 600, 26, SC_BODY, 14);
    ctx.fillStyle = '#aebedb'; ctx.font = `600 ${ss}px ${SC_BODY}`; ctx.fillText(sub, 64, 222);
    const ih = Math.min(900, mcSize(MC.kind, m.charts, 952)[1] * (MC.kind === 'stands' ? 1 : 1.6));
    const im = await chSvgImage(mcSvg(MC.kind, m.charts, 952, ih));
    if (im){ scRound(ctx, 52, 262, 976, ih + 24, 18); ctx.fillStyle = CH_T.panel; ctx.fill(); ctx.drawImage(im, 64, 274, 952, ih); }
    scFooter(ctx, W, H, '/almanack/replay');
  }, 'fine-leg-xi-match-chart.png', `${title}: ${sub} · ${SITE_ORIGIN}/almanack/replay?m=${encodeURIComponent(m.id)}`);
}

// Called by replay.js once a match is drawn.
function mcMount(m){
  MC.match = m;
  if (!document.getElementById('mcFig')) return;
  document.querySelectorAll('[data-mc]').forEach(b => b.addEventListener('click', () => { MC.kind = b.dataset.mc; mcDraw(); }));
  const wrap = document.getElementById('mcWrap');
  wrap.addEventListener('pointermove', mcTipOn);
  wrap.addEventListener('pointerleave', () => document.getElementById('mcTip').classList.add('hide'));
  document.getElementById('mcShare').addEventListener('click', mcShare);
  mcDraw();
}

window.addEventListener('resize', () => { if (MC.match) mcDraw(); });
