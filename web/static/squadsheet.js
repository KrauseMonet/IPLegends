// [A353] The squad sheet: your squad once the hammer has fallen for the last time, in your
// franchise's own colours (A333's `.crest-KEY` classes, never a second palette), new
// signings first and priced loudest, the players you kept apart. Drawn twice from one
// model: as part of the twelve screen (and a room's wait screen), and as a 1080x1350 image
// to share, through the stat card's canvas, overlay and share ladder (statcard.js, A321).
// Single-player auctions and auction rooms both load it; it reads only the AuctionOut the
// floor already holds.

// The crest of an auction franchise, by its short code (which IS its crest key). Here
// rather than in auction.js since A376: the season page draws the sheet without it.
function teamCrestUrl(short){ return ((typeof META !== 'undefined' && META && META.crests) || {})[short] || null; }

const SS_HOW = {bought: '', rtm: 'Right to Match', fill: 'Fill round', traded: 'Traded',
                retained: 'Retained', legend: 'Legend'};
const SS_HOW_SHORT = {bought: '', rtm: 'RTM', fill: 'FILL ROUND', traded: 'TRADED',
                      retained: 'RETAINED', legend: 'LEGEND'};
const SS_FORMAT = {mini: 'IPL 2027 mini auction', mega: 'Mega auction', open: 'Auction'};
const SS_ROLE = {batter: 'BATTER', bowler: 'BOWLER', allrounder: 'ALL-ROUNDER', keeper: 'KEEPER'};

// What the sheet says, from an AuctionOut. Pure, so it is tested under node.
function ssModel(d){
  if (!d || !d.squad || !d.squad.length || !d.you) return null;
  const me = (d.teams || []).find(t => t.short === d.you) || {};
  const rows = d.squad.map(s => ({card: s.card, price: s.price,
    how: s.how || (s.legend ? 'legend' : s.retained ? 'retained' : 'bought')}));
  const isKept = r => r.how === 'retained' || r.how === 'legend';
  const byPrice = (a, b) => b.price - a.price || (b.card.rating || 0) - (a.card.rating || 0)
    || a.card.name.localeCompare(b.card.name);
  const kept = rows.filter(isKept).sort(byPrice);
  const signed = rows.filter(r => !isKept(r)).sort(byPrice);
  const sum = xs => xs.reduce((a, r) => a + r.price, 0);
  return {
    short: d.you, franchise: d.franchise, owner: me.owner || null, purse: me.purse,
    format: d.mini ? 'mini' : d.mega ? 'mega' : 'open',
    ratings: !d.ratings_hidden,
    signed, kept,
    // A traded player's price is what his old team paid, so it is no part of this auction's spend.
    spent: sum(signed.filter(r => r.how !== 'traded')),
    keptCost: sum(kept),
    size: rows.length,
    overseas: rows.filter(r => r.card.overseas === true).length,
    cap: d.squad_overseas_cap || null,
  };
}

function ssMoney(lakh){
  if (lakh == null) return '—';
  return lakh >= 100 ? `₹${(lakh / 100).toFixed(2).replace(/\.?0+$/, '')} cr` : `₹${lakh}L`;
}

// --- the page -------------------------------------------------------------------------------

function ssTileHtml(r, top){
  const c = r.card, tag = SS_HOW[r.how];
  return `<div class="ss-buy${top ? ' top' : ''}${r.how === 'fill' ? ' fill' : ''}">
    ${top ? '<div class="ss-flag">Marquee signing</div>' : ''}
    <div class="ss-buy-main">
      <div class="ss-name">${ICON[c.kind] || ''}<span>${esc(c.name)}</span>${c.overseas ? '<i class="ss-os" title="Overseas">OS</i>' : ''}</div>
      <div class="ss-sub">${bandTag(c)}${c.season_year ? `<span class="ss-yr">${c.season_year}</span>` : ''}${tag ? `<span class="ss-tag how-${r.how}">${tag}</span>` : ''}${ratingBadge(c, true)}</div>
    </div>
    <div class="ss-price">${ssMoney(r.price)}</div>
  </div>`;
}

function ssHtml(m){
  const crest = teamCrestUrl(m.short);
  const stat = (v, l) => `<div class="ss-stat"><b>${v}</b><span>${l}</span></div>`;
  const signed = m.signed.length
    ? `<div class="ss-grid">${m.signed.map((r, i) => ssTileHtml(r, i === 0 && r.price > 0 && m.signed.length > 1)).join('')}</div>`
    : '<p class="ss-none">No new signings: this squad is the one you kept.</p>';
  const kept = m.kept.length ? `<div class="ss-lbl"><span>Retained</span><em>${m.kept.length}${
      m.keptCost ? ` · ${ssMoney(m.keptCost)}` : ''}</em></div>
    <div class="ss-kept">${m.kept.map(r => `<span class="ss-keep">${ICON[r.card.kind] || ''}${esc(r.card.name)}${
      r.card.overseas ? '<i class="ss-os">OS</i>' : ''}${r.how === 'legend' ? '<em>Legend</em>' : r.price ? `<b>${ssMoney(r.price)}</b>` : ''}</span>`).join('')}</div>` : '';
  return `<div class="ss-top">
      ${crest ? `<img class="ss-crest" src="${crest}" alt="">` : ''}
      <div class="ss-id">
        <div class="ss-kicker">${SS_FORMAT[m.format]} · squad sheet</div>
        <h3>${esc(m.franchise)}</h3>
        ${m.owner ? `<div class="ss-owner">Bid by ${esc(m.owner)}</div>` : ''}
      </div>
      <button class="act lead ss-dl" type="button" onclick="ssOpen()">Download squad sheet</button>
    </div>
    <div class="ss-stats">
      ${stat(ssMoney(m.spent), 'Spent at the auction')}
      ${stat(ssMoney(m.purse), 'Purse left')}
      ${stat(m.signed.length, m.signed.length === 1 ? 'New signing' : 'New signings')}
      ${stat(`${m.size}<small> · ${m.overseas} OS</small>`, 'Squad · overseas')}
    </div>
    <div class="ss-lbl"><span>New signings</span><em>${m.signed.length}</em></div>
    ${signed}
    ${kept}`;
}

// Into the twelve screen (under its heading) or the wait screen, whichever is showing.
// `final` is false on a wait screen reached mid-auction (someone else's retention, fill or
// trade), where the squad is still being built and a sheet would be premature.
function ssRender(sectionId, final = true){
  const sec = document.getElementById(sectionId);
  if (!sec) return;
  let el = sec.querySelector('.ss');
  const m = final ? ssModel(typeof A !== 'undefined' ? A : null) : null;
  if (!m){ if (el) el.remove(); return; }
  if (!el){
    el = document.createElement('div');
    const hero = sec.querySelector('.auc-hero');
    if (hero) hero.after(el); else sec.prepend(el);
  }
  el.className = `ss crest-${m.short}`;
  el.innerHTML = ssHtml(m);
}

// --- the image ------------------------------------------------------------------------------

function ssWrap(ctx, items, maxW, gap){
  const lines = [[]];
  let w = 0;
  items.forEach(it => {
    if (w && w + gap + it.w > maxW){ lines.push([]); w = 0; }
    lines[lines.length - 1].push(it);
    w += (w ? gap : 0) + it.w;
  });
  return lines;
}

async function ssDraw(canvas, m){
  const ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height, L = 64, R = W - 64;
  const c = scColours(m.short), crest = await scImage(teamCrestUrl(m.short));
  scBackground(ctx, W, H, c, crest);
  ctx.textAlign = 'left';

  // the crest, crisp, top right
  if (crest){
    const s = 168, k = Math.min(s / crest.width, s / crest.height);
    ctx.drawImage(crest, R - crest.width * k, 44, crest.width * k, crest.height * k);
  }
  ctx.fillStyle = c.ink; ctx.font = `700 24px ${SC_FIGS}`;
  ctx.fillText(`${SS_FORMAT[m.format].toUpperCase()}  ·  SQUAD SHEET`, L, 92);
  const ns = scFit(ctx, m.franchise.toUpperCase(), R - L - 200, 400, 104, SC_DISPLAY, 54);
  ctx.fillStyle = '#ffffff'; ctx.font = `400 ${ns}px ${SC_DISPLAY}`;
  ctx.fillText(m.franchise.toUpperCase(), L, 92 + ns + 8);
  let y = 92 + ns + 8;
  if (m.owner){
    ctx.fillStyle = '#d6dff0'; ctx.font = `600 30px ${SC_BODY}`;
    ctx.fillText(`Bid by ${m.owner}`, L, y + 48); y += 48;
  }

  // four figures
  y += 34;
  const stats = [[ssMoney(m.spent), 'SPENT'], [ssMoney(m.purse), 'PURSE LEFT'],
                 [String(m.signed.length), m.signed.length === 1 ? 'NEW SIGNING' : 'NEW SIGNINGS'],
                 [`${m.size} · ${m.overseas} OS`, 'SQUAD']];
  const sw = (R - L - 3 * 16) / 4, sh = 116;
  stats.forEach(([v, l], i) => {
    const x = L + i * (sw + 16);
    scRound(ctx, x, y, sw, sh, 18); ctx.fillStyle = 'rgba(5,11,26,.6)'; ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,.12)'; ctx.lineWidth = 2; ctx.stroke();
    const vs = scFit(ctx, v, sw - 36, 400, 52, SC_DISPLAY, 28);
    ctx.fillStyle = i === 0 ? c.ink : '#ffffff'; ctx.font = `400 ${vs}px ${SC_DISPLAY}`;
    ctx.fillText(v, x + 18, y + 18 + vs);
    ctx.fillStyle = '#8aa0c6'; ctx.font = `700 16px ${SC_FIGS}`;
    ctx.fillText(l, x + 18, y + sh - 18);
  });
  y += sh + 44;

  // the retained strip, measured first so the signings take what is left
  const footTop = H - 92;
  let keptLines = [], chipH = 44, chipFont = 24;
  const measureKept = () => {
    ctx.font = `600 ${chipFont}px ${SC_BODY}`;
    const items = m.kept.map(r => {
      const tail = r.how === 'legend' ? 'LEGEND' : r.price ? ssMoney(r.price) : '';
      const nw = ctx.measureText(r.card.name).width;
      ctx.font = `700 ${chipFont - 6}px ${SC_FIGS}`;
      const tw = tail ? ctx.measureText(tail).width + 14 : 0;
      ctx.font = `600 ${chipFont}px ${SC_BODY}`;
      return {r, tail, nw, w: nw + tw + 32};
    });
    keptLines = ssWrap(ctx, items, R - L, 10);
  };
  // The signings' heading sits at y; what they need at a comfortable size, and at least.
  const marqueeOn = m.signed.length > 1 && m.signed[0].price > 0;
  const restN = marqueeOn ? m.signed.length - 1 : m.signed.length;
  const nRows = Math.ceil(restN / (restN > 26 ? 3 : restN > 1 ? 2 : 1));
  const sigNeed = (rowH, mq) => (marqueeOn ? mq + 12 : 0) + nRows * rowH + 12 * Math.max(0, nRows - 1);
  const room = footTop - 34 - (y + 22) - 26;
  const keptHeight = () => m.kept.length ? 46 + keptLines.length * (chipH + 10) : 0;
  if (m.kept.length){
    // the largest chips that leave the signings comfortable; failing that, merely legible
    for (const floor of [sigNeed(88, 150), sigNeed(52, 124)]){
      chipFont = 24; chipH = 44; measureKept();
      while (keptHeight() > room - floor && chipFont > 16){ chipFont -= 2; chipH -= 3; measureKept(); }
      if (keptHeight() <= room - floor) break;
    }
  }
  const keptH = keptHeight();
  const keptTop = footTop - 34 - keptH;

  // the signings
  const label = (text, count, yy) => {
    ctx.fillStyle = c.ink; ctx.font = `700 22px ${SC_FIGS}`; ctx.fillText(text, L, yy);
    const w = ctx.measureText(text).width;
    ctx.fillStyle = '#8aa0c6'; ctx.fillText(count, L + w + 14, yy);
    ctx.fillStyle = 'rgba(255,255,255,.14)'; ctx.fillRect(L + w + 28 + ctx.measureText(count).width, yy - 8, R - L - w - 28 - ctx.measureText(count).width, 2);
  };
  label('NEW SIGNINGS', String(m.signed.length), y);
  y += 22;
  const avail = keptTop - 26 - y;
  const tile = (r, x, yy, w, h, big) => {
    const cd = r.card;
    scRound(ctx, x, yy, w, h, big ? 20 : 14);
    ctx.fillStyle = big ? 'rgba(5,11,26,.72)' : 'rgba(5,11,26,.58)'; ctx.fill();
    ctx.strokeStyle = big ? c.team : 'rgba(255,255,255,.1)'; ctx.lineWidth = big ? 3 : 1.5; ctx.stroke();
    ctx.fillStyle = r.how === 'fill' ? '#5d6f92' : c.team;
    scRound(ctx, x, yy, 8, h, 4); ctx.fill();
    // the price, loudest
    const price = ssMoney(r.price);
    const ps = Math.min(big ? 76 : 44, Math.round(h * (big ? 0.5 : 0.52)));
    ctx.font = `400 ${ps}px ${SC_DISPLAY}`; ctx.textAlign = 'right';
    ctx.fillStyle = r.how === 'fill' ? '#aebedb' : c.ink;
    ctx.fillText(price, x + w - 20, yy + h / 2 + ps * 0.36);
    const pw = ctx.measureText(price).width;
    ctx.textAlign = 'left';
    let nx = x + 24;
    if (m.ratings && cd.rating != null){
      const rr = Math.min(big ? 40 : 24, h * 0.3);
      ctx.beginPath(); ctx.arc(nx + rr, yy + h / 2, rr, 0, Math.PI * 2);
      ctx.fillStyle = cd.rating >= 95 ? '#f5b83d' : cd.rating >= 88 ? c.team : 'rgba(255,255,255,.16)'; ctx.fill();
      ctx.fillStyle = cd.rating >= 88 ? '#0b1020' : '#ffffff'; ctx.textAlign = 'center';
      ctx.font = `400 ${Math.round(rr * 1.05)}px ${SC_DISPLAY}`;
      ctx.fillText(String(cd.rating), nx + rr, yy + h / 2 + rr * 0.37);
      ctx.textAlign = 'left'; nx += 2 * rr + 14;
    }
    const roomW = x + w - 20 - pw - 18 - nx;
    const subSize = Math.max(13, Math.min(big ? 20 : 16, Math.round(h * 0.22)));
    const nameSize = scFit(ctx, cd.name, roomW, 700,
      big ? Math.min(48, h - 64 - subSize) : Math.min(30, Math.round(h * 0.34)), SC_BODY, 15);
    const sub = [SS_ROLE[cd.kind] || '', cd.positions && cd.positions.length
      ? `BATS ${Math.min(...cd.positions)}${Math.max(...cd.positions) > Math.min(...cd.positions) ? '–' + Math.max(...cd.positions) : ''}` : '',
      cd.overseas ? 'OVERSEAS' : '', SS_HOW_SHORT[r.how] || ''].filter(Boolean).join(' · ');
    const twoLines = h >= 54;
    // A marquee tile stacks label, name and line from the top; the others centre the pair.
    const nameBase = big ? yy + 40 + nameSize : twoLines ? yy + h / 2 - 2 : yy + h / 2 + nameSize * 0.36;
    if (big){
      ctx.fillStyle = c.ink; ctx.font = `700 16px ${SC_FIGS}`;
      ctx.fillText('MARQUEE SIGNING', nx, yy + 30);
    }
    ctx.fillStyle = '#ffffff'; ctx.font = `700 ${nameSize}px ${SC_BODY}`;
    ctx.fillText(cd.name, nx, nameBase);
    if (twoLines){
      ctx.fillStyle = '#9fb2d4'; ctx.font = `700 ${subSize}px ${SC_FIGS}`;
      ctx.fillText(sub.slice(0, 60), nx, big ? nameBase + subSize + 12 : yy + h / 2 + subSize + 8, roomW);
    }
  };
  if (!m.signed.length){
    ctx.fillStyle = '#aebedb'; ctx.font = `600 30px ${SC_BODY}`;
    ctx.fillText('No new signings: this squad is the one they kept.', L, y + 50);
  } else {
    const marquee = m.signed.length > 1 && m.signed[0].price > 0;
    const rest = marquee ? m.signed.slice(1) : m.signed;
    const cols = rest.length > 26 ? 3 : rest.length > 1 ? 2 : 1, gap = 12;
    const rows = Math.ceil(rest.length / cols);
    let mh = 0;
    if (marquee) mh = Math.max(124, Math.min(160, avail * 0.26));
    const rh = rows ? Math.min(104, (avail - (marquee ? mh + gap : 0) - gap * (rows - 1)) / rows) : 0;
    if (marquee){ tile(m.signed[0], L, y, R - L, mh, true); y += mh + gap; }
    const cw = (R - L - gap * (cols - 1)) / cols;
    // Column-major, so the dearest read down the first column as a list would.
    rest.forEach((r, i) => {
      const col = Math.floor(i / rows), row = i % rows;
      tile(r, L + col * (cw + gap), y + row * (rh + gap), cw, rh, false);
    });
  }

  // the retained strip
  if (m.kept.length){
    let ky = keptTop;
    label('RETAINED', m.keptCost ? `${m.kept.length} · ${ssMoney(m.keptCost)}` : String(m.kept.length), ky + 20);
    ky += 40;
    keptLines.forEach(line => {
      let x = L;
      line.forEach(it => {
        scRound(ctx, x, ky, it.w, chipH, chipH / 2);
        ctx.fillStyle = 'rgba(255,255,255,.08)'; ctx.fill();
        ctx.strokeStyle = 'rgba(255,255,255,.16)'; ctx.lineWidth = 1.5; ctx.stroke();
        ctx.fillStyle = '#ffffff'; ctx.font = `600 ${chipFont}px ${SC_BODY}`;
        ctx.fillText(it.r.card.name, x + 16, ky + chipH / 2 + chipFont * 0.36);
        if (it.tail){
          ctx.fillStyle = c.ink; ctx.font = `700 ${chipFont - 6}px ${SC_FIGS}`;
          ctx.fillText(it.tail, x + 16 + it.nw + 14, ky + chipH / 2 + (chipFont - 6) * 0.36);
        }
        x += it.w + 10;
      });
      ky += chipH + 10;
    });
  }

  // footer
  ctx.fillStyle = 'rgba(255,255,255,.08)'; ctx.fillRect(0, footTop, W, 92);
  ctx.fillStyle = '#f5b83d'; ctx.font = `700 24px ${SC_FIGS}`; ctx.textAlign = 'left';
  ctx.fillText('FINE LEG XI · AUCTION', L, H - 38);
  ctx.fillStyle = '#aebedb'; ctx.textAlign = 'right'; ctx.font = `600 24px ${SC_BODY}`;
  ctx.fillText(SITE_ORIGIN.replace(/^https?:\/\//, '') + '/auction', R, H - 38);
  ctx.textAlign = 'left';
}

// What goes beside the image when it is shared: the squad, never a link to this auction's
// state (it would let anyone replay it from where you stand).
function ssShareText(m){
  const top = m.signed.find(r => r.how !== 'traded' && r.price > 0);
  return `${m.franchise} after the ${SS_FORMAT[m.format].toLowerCase()}: ${m.signed.length} new signing${
    m.signed.length === 1 ? '' : 's'}${top ? `, led by ${top.card.name} at ${ssMoney(top.price)}` : ''}. Build yours at ${SITE_ORIGIN}/auction`;
}

// `d` is any AuctionOut: the floor's own (`A`) by default, or [A376] one fetched once the
// matches have started -- a room's `ROOM.auction`, or the season page's own fetch.
async function ssOpen(d){
  const m = ssModel(d || (typeof A !== 'undefined' ? A : null));
  if (!m) return;
  try {
    await scShow(cv => ssDraw(cv, m), `${m.short.toLowerCase()}-squad-sheet.png`, ssShareText(m));
  } catch (e){ if (typeof slip === 'function') slip('Could not draw the squad sheet.'); }
}

if (typeof module !== 'undefined') module.exports = {ssModel, ssShareText, ssMoney, teamCrestUrl};
