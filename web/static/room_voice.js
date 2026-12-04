// Voice chat in a room [A362].
//
// Only in a Pro room joined by code, and only for seats. Cloudflare carries the audio: this
// page sends its mic to Cloudflare and hears everyone else from it, over one
// RTCPeerConnection. The server only decides who may do what and passes the setup
// messages through (web/voice.py), so the page never holds a Cloudflare id, nor anybody's
// seat id: people in the call are named by `tag`.
//
// The room poll carries `voice_seq` and `voice_on`; room.js calls voiceOnRoom() with every
// room payload, and the call is fetched only when the counter moves, as chat does.
//
// The mic is off until the player presses Join. A player who refuses the mic still joins,
// to listen. Names go through esc(): they are what other people typed.

const VOICE = {
  code: null,
  seq: -1,              // the newest voice_seq the room poll has told us about
  shownSeq: -1,         // the voice_seq of the call we last fetched
  data: null,           // the last VoiceOut
  on: false,            // the caller may use voice in this room
  open: false,
  pc: null,
  stream: null,         // our mic, or null when listening only
  sender: null,         // the RTCRtpSender carrying the mic, while publishing
  published: false,
  selfMuted: false,
  joining: false,
  inflight: false,
  pulled: new Map(),    // tag -> {mid, rev}
  audio: new Map(),     // mid -> {el, stream}
  quiet: new Set(),     // tags this page has muted for itself
  chain: Promise.resolve(),
  ctx: null,
  meters: new Map(),    // key ('you' or a mid) -> AnalyserNode
  speaking: new Set(),
  meterTimer: null,
  retried: false,
};

function voiceEl(id){ return document.getElementById(id); }

function voiceSvg(name){
  const p = {
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7" stroke-linecap="round"/>',
    micoff: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7M4 4l16 16" stroke-linecap="round"/>',
    wave: '<path d="M4 12h1.5M7.5 8v8M11 5v14M14.5 8v8M18 10.5v3M20.5 12h-1" stroke-linecap="round"/>',
    down: '<path d="m6 9 6 6 6-6" stroke-linecap="round" stroke-linejoin="round"/>',
    ear: '<path d="M7 9a5 5 0 0 1 10 0c0 3-3 4-3 7a2.5 2.5 0 0 1-5 0" stroke-linecap="round"/><path d="M10 9.5a2 2 0 0 1 4 0" stroke-linecap="round"/>',
  }[name];
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">${p}</svg>`;
}

function voiceBuild(){
  if (voiceEl('voiceDock')) return;
  const dock = document.createElement('div');
  dock.id = 'voiceDock';
  dock.className = 'voice-dock hide';
  dock.innerHTML = `
    <section id="voicePanel" class="voice-panel" aria-label="Voice chat" aria-hidden="true">
      <header class="voice-head">
        <div class="voice-title"><span class="voice-live" aria-hidden="true"></span>
          <div><b>Voice</b><small id="voiceSub">Talk while you play</small></div></div>
        <button class="chat-icon" title="Minimise" aria-label="Minimise voice"
                onclick="voiceToggle(false)">${voiceSvg('down')}</button>
      </header>
      <div id="voiceList" class="voice-list"></div>
      <div id="voiceNote" class="voice-note"></div>
      <div class="voice-acts" id="voiceActs"></div>
    </section>
    <button id="voiceFab" class="voice-fab" onclick="voiceToggle()" aria-label="Open voice chat"
            aria-expanded="false">
      <span id="voiceFabIcon">${voiceSvg('wave')}</span>
      <span id="voiceCount" class="voice-count hide">0</span>
    </button>`;
  document.body.appendChild(dock);
  window.addEventListener('pagehide', voiceBeaconLeave);
}

function voiceToggle(force){
  const dock = voiceEl('voiceDock'); if (!dock) return;
  VOICE.open = force === undefined ? !VOICE.open : !!force;
  dock.classList.toggle('open', VOICE.open);
  voiceEl('voicePanel').setAttribute('aria-hidden', VOICE.open ? 'false' : 'true');
  voiceEl('voiceFab').setAttribute('aria-expanded', VOICE.open ? 'true' : 'false');
  // On a phone the two docks would cover each other: one open panel at a time.
  if (VOICE.open && typeof chatToggle === 'function' && window.matchMedia('(max-width:560px)').matches)
    chatToggle(false);
  voiceRender();
}

// Called by room.js with every room payload, before its own staleness check: the counter
// only grows, so an older payload can never move it backwards.
function voiceOnRoom(room){
  if (!room || !ROOM_CODE || !MY_PID) return;
  voiceBuild();
  if (VOICE.code !== room.code){
    voiceHangUp();
    VOICE.code = room.code; VOICE.seq = -1; VOICE.shownSeq = -1; VOICE.data = null;
    VOICE.quiet = new Set();
  }
  VOICE.on = !!room.voice_on;
  const dock = voiceEl('voiceDock');
  dock.classList.toggle('hide', !VOICE.on && !VOICE.pc);
  document.body.classList.toggle('has-voice', VOICE.on || !!VOICE.pc);
  if (!VOICE.on){
    if (VOICE.pc) voiceHangUp();      // the server has already let us go
    return;
  }
  VOICE.seq = Math.max(VOICE.seq, room.voice_seq || 0);
  if (VOICE.seq > VOICE.shownSeq || !VOICE.data) voiceFetch();
}

async function voiceFetch(){
  if (VOICE.inflight || !VOICE.code) return;
  VOICE.inflight = true;
  const code = VOICE.code, seq = VOICE.seq;
  try {
    const out = await api(`/api/rooms/${code}/voice?player_id=${encodeURIComponent(MY_PID)}`,
                          {retry: false, hedge: true, timeoutMs: 8000});
    if (code === VOICE.code){ VOICE.shownSeq = Math.max(VOICE.shownSeq, seq); voiceApply(out); }
  } catch(e){ /* the next poll that moves the counter tries again */ }
  finally { VOICE.inflight = false; }
  if (code === VOICE.code && VOICE.seq > VOICE.shownSeq) voiceFetch();
}

async function voicePost(what, payload){
  return api(`/api/rooms/${VOICE.code}/voice/${what}`, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({player_id: MY_PID, ...(payload || {})}),
    retry: false, timeoutMs: 10000});
}

// One negotiation at a time on the one connection: a pull's offer arriving while our own
// offer is out would leave the connection in a state neither side expects.
function voiceQueue(fn){
  const next = VOICE.chain.then(fn, fn);
  VOICE.chain = next.catch(() => {});
  return next;
}

function voiceApply(out){
  // A slower, older answer must not undo a newer one (a fetch sent before we joined
  // arriving after it would read as being thrown out of the call).
  if (VOICE.data && out.seq < VOICE.data.seq) return;
  VOICE.data = out;
  if (VOICE.pc && !out.in_call && !VOICE.joining){
    voiceHangUp();                     // removed from the call: the room moved on
    voiceNote('You are no longer in the call.');
  }
  if (VOICE.pc){
    if (out.muted && VOICE.published) voiceStopSending();
    if (!out.muted && !VOICE.published && VOICE.stream) voiceQueue(voicePublish);
    voiceQueue(voiceSync);
    voiceDropGone();
  }
  voiceRender();
}

// --- joining and leaving ---------------------------------------------------------------

async function voiceJoin(){
  if (VOICE.joining || VOICE.pc) return;
  if (!window.RTCPeerConnection){ voiceNote('This browser cannot do voice calls.'); return; }
  VOICE.joining = true; voiceNote(''); voiceRender();
  try {
    // The mic first, so a refusal costs nothing on the server. Refused: join to listen.
    try {
      VOICE.stream = await navigator.mediaDevices.getUserMedia({
        audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true},
        video: false});
    } catch(e){
      VOICE.stream = null;
      voiceNote('No microphone: you can listen, but not talk. Allow the mic in your browser to talk.');
    }
    const j = await voicePost('join');
    const pc = new RTCPeerConnection({iceServers: j.ice_servers, bundlePolicy: 'max-bundle'});
    VOICE.pc = pc; VOICE.pulled = new Map(); VOICE.retried = VOICE.retried || false;
    pc.ontrack = voiceOnTrack;
    pc.onconnectionstatechange = voiceOnState;
    VOICE.selfMuted = false;
    voiceAudioCtx();
    if (VOICE.stream) voiceMeter('you', VOICE.stream);
    VOICE.data = j.voice;
    if (!j.voice.muted && VOICE.stream) await voiceQueue(voicePublish);
    else if (j.voice.muted) voiceNote('The host has muted you: you can listen.');
    voiceQueue(voiceSync);
  } catch(e){
    voiceHangUp();
    voiceNote(e && e.message ? e.message : 'Could not join the call. Try again.');
  } finally {
    VOICE.joining = false; voiceRender();
  }
}

async function voicePublish(){
  const pc = VOICE.pc, stream = VOICE.stream;
  if (!pc || !stream || VOICE.published) return;
  const track = stream.getAudioTracks()[0];
  if (!track) return;
  track.enabled = !VOICE.selfMuted;
  const tr = pc.addTransceiver(track, {direction: 'sendonly', streams: [stream]});
  await pc.setLocalDescription(await pc.createOffer());
  try {
    const r = await voicePost('publish', {sdp: pc.localDescription.sdp, mid: tr.mid});
    await pc.setRemoteDescription({type: 'answer', sdp: r.sdp});
    VOICE.sender = tr.sender; VOICE.published = true;
  } catch(e){
    // The offer was never answered: put the connection back where it was.
    try { await pc.setLocalDescription({type: 'rollback'}); } catch(_){}
    try { tr.stop(); } catch(_){}
    voiceNote(e && e.message ? e.message : 'Your mic could not reach the call.');
  }
  voiceRender();
}

function voiceStopSending(){
  if (VOICE.sender){ try { VOICE.sender.replaceTrack(null); } catch(e){} }
  VOICE.sender = null; VOICE.published = false;
  voiceNote('The host has muted you: you can still listen.');
}

async function voiceLeave(){
  const had = !!VOICE.pc;
  voiceHangUp();
  if (!had) return;
  try { voiceApply(await voicePost('leave')); } catch(e){ /* the room lets us go anyway */ }
}

// Close the connection and everything hanging off it. Telling the server is the caller's
// business: voiceLeave does, and a hang-up the server caused needs none.
function voiceHangUp(){
  if (VOICE.pc){ try { VOICE.pc.close(); } catch(e){} }
  VOICE.pc = null; VOICE.sender = null; VOICE.published = false;
  if (VOICE.stream){ VOICE.stream.getTracks().forEach(t => t.stop()); }
  VOICE.stream = null;
  for (const {el} of VOICE.audio.values()){ el.srcObject = null; el.remove(); }
  VOICE.audio = new Map(); VOICE.pulled = new Map();
  VOICE.meters = new Map(); VOICE.speaking = new Set();
  if (VOICE.meterTimer){ clearInterval(VOICE.meterTimer); VOICE.meterTimer = null; }
  if (VOICE.ctx){ try { VOICE.ctx.close(); } catch(e){} VOICE.ctx = null; }
  VOICE.chain = Promise.resolve();
  voiceRender();
}

// Closing the tab: tell the server, so the others stop seeing us at once. sendBeacon,
// because an ordinary request does not survive the page going away.
function voiceBeaconLeave(){
  if (!VOICE.pc || !VOICE.code || !navigator.sendBeacon) return;
  try {
    navigator.sendBeacon(`/api/rooms/${VOICE.code}/voice/leave`,
      new Blob([JSON.stringify({player_id: MY_PID})], {type: 'application/json'}));
  } catch(e){}
}

function voiceOnState(){
  const pc = VOICE.pc; if (!pc) return;
  if (pc.connectionState === 'failed'){
    voiceHangUp();
    if (!VOICE.retried){ VOICE.retried = true; voiceNote('Voice dropped. Reconnecting…'); voiceJoin(); }
    else {
      // Giving up: tell the server, or the others keep seeing a dead connection in the call.
      voicePost('leave').then(voiceApply).catch(() => {});
      voiceNote('Voice dropped. Press Join to try again.');
    }
  } else if (pc.connectionState === 'connected'){
    VOICE.retried = false;
  }
  voiceRender();
}

// --- hearing the others ----------------------------------------------------------------

// Who this page should start hearing: everybody else sending, whom it does not hear yet or
// hears on an old track (they rejoined or were unmuted since). A host-muted seat is never
// sending: the server clears its mic when it mutes it.
function voiceWanted(people, pulled){
  return people.filter(p => !p.you && p.sending
    && (!pulled.has(p.tag) || pulled.get(p.tag).rev !== p.rev));
}

async function voiceSync(){
  const pc = VOICE.pc, d = VOICE.data;
  if (!pc || !d || !d.in_call) return;
  const want = voiceWanted(d.people, VOICE.pulled);
  if (!want.length) return;
  const r = await voicePost('pull', {tags: want.map(p => p.tag)});
  for (const t of r.tracks || []){
    const old = VOICE.pulled.get(t.tag);
    if (old && old.mid !== t.mid) voiceRemoveAudio(old.mid);
    VOICE.pulled.set(t.tag, {mid: t.mid, rev: t.rev});
  }
  if (r.sdp && VOICE.pc === pc){
    await pc.setRemoteDescription({type: 'offer', sdp: r.sdp});
    await pc.setLocalDescription(await pc.createAnswer());
    await voicePost('answer', {sdp: pc.localDescription.sdp});
  }
  voiceApplyQuiet();
}

function voiceOnTrack(e){
  const mid = e.transceiver && e.transceiver.mid;
  if (!mid || VOICE.audio.has(mid)) return;
  const stream = new MediaStream([e.track]);
  const el = document.createElement('audio');
  el.autoplay = true; el.playsInline = true; el.srcObject = stream;
  el.className = 'voice-audio';
  document.body.appendChild(el);
  el.play().catch(() => voiceNote('Tap anywhere to hear the call.'));
  VOICE.audio.set(mid, {el, stream});
  voiceMeter(mid, stream);
  voiceApplyQuiet();
}

function voiceRemoveAudio(mid){
  const a = VOICE.audio.get(mid);
  if (a){ a.el.srcObject = null; a.el.remove(); }
  VOICE.audio.delete(mid); VOICE.meters.delete(mid); VOICE.speaking.delete(mid);
}

// People who left the call: stop drawing and playing them. Their slot on the connection
// stays until we leave; Cloudflare stops sending into it on its own.
function voiceDropGone(){
  for (const tag of voiceGone(VOICE.data ? VOICE.data.people : [], VOICE.pulled)){
    voiceRemoveAudio(VOICE.pulled.get(tag).mid); VOICE.pulled.delete(tag);
  }
}

// The tags this page hears that are no longer sending into the call.
function voiceGone(people, pulled){
  const here = new Set(people.filter(p => p.sending).map(p => p.tag));
  return [...pulled.keys()].filter(tag => !here.has(tag));
}

function voiceApplyQuiet(){
  for (const [tag, {mid}] of VOICE.pulled){
    const a = VOICE.audio.get(mid);
    if (a) a.el.muted = VOICE.quiet.has(tag);
  }
}

// --- who is speaking ---------------------------------------------------------------------

function voiceAudioCtx(){
  if (VOICE.ctx || !(window.AudioContext || window.webkitAudioContext)) return;
  try { VOICE.ctx = new (window.AudioContext || window.webkitAudioContext)(); } catch(e){ return; }
  VOICE.meterTimer = setInterval(voiceMeasure, 160);
}

function voiceMeter(key, stream){
  if (!VOICE.ctx) return;
  try {
    const an = VOICE.ctx.createAnalyser(); an.fftSize = 512;
    VOICE.ctx.createMediaStreamSource(stream).connect(an);
    VOICE.meters.set(key, an);
  } catch(e){}
}

const VOICE_SPEAK_LEVEL = 0.025;    // RMS of the waveform, 0-1: above it, someone is talking
function voiceMeasure(){
  const buf = new Float32Array(512);
  const now = new Set();
  for (const [key, an] of VOICE.meters){
    an.getFloatTimeDomainData(buf);
    let sum = 0; for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
    if (Math.sqrt(sum / buf.length) > VOICE_SPEAK_LEVEL) now.add(key);
  }
  if (VOICE.selfMuted || !VOICE.published) now.delete('you');
  const changed = now.size !== VOICE.speaking.size || [...now].some(k => !VOICE.speaking.has(k));
  VOICE.speaking = now;
  if (changed) voiceMarkSpeaking();
}

function voiceIsSpeaking(p){
  if (p.you) return VOICE.speaking.has('you');
  const pulled = VOICE.pulled.get(p.tag);
  return !!(pulled && VOICE.speaking.has(pulled.mid) && !VOICE.quiet.has(p.tag));
}

function voiceMarkSpeaking(){
  const d = VOICE.data; if (!d) return;
  let any = false;
  for (const p of d.people){
    const row = document.querySelector(`.voice-person[data-tag="${p.tag}"]`);
    const on = voiceIsSpeaking(p);
    if (on && !p.you) any = true;
    if (row) row.classList.toggle('speaking', on);
  }
  const fab = voiceEl('voiceFab'); if (fab) fab.classList.toggle('speaking', any);
}

// --- what the player presses ---------------------------------------------------------------

function voiceToggleMic(){
  if (!VOICE.stream || !VOICE.published) return;
  VOICE.selfMuted = !VOICE.selfMuted;
  VOICE.stream.getAudioTracks().forEach(t => { t.enabled = !VOICE.selfMuted; });
  voiceRender();
}

function voiceToggleQuiet(tag){
  if (VOICE.quiet.has(tag)) VOICE.quiet.delete(tag); else VOICE.quiet.add(tag);
  voiceApplyQuiet(); voiceRender();
}

async function voiceHostMute(tag, on){
  try { voiceApply(await voicePost('mute', {tag, on})); }
  catch(e){ voiceNote(e && e.message ? e.message : 'That did not work.'); }
}

function voiceNote(text){
  const el = voiceEl('voiceNote'); if (el) el.textContent = text || '';
}

// --- drawing ---------------------------------------------------------------------------------

function voiceTeamAttrs(p){
  if (p.team) return `class="chat-swatch crest-${esc(p.team)}"`;
  if (p.kit_colour) return `class="chat-swatch" style="${kitStyle({colour: p.kit_colour})}"`;
  return 'class="chat-swatch none"';
}

function voiceMark(p){
  if (p.team && typeof chatCrest === 'function') return chatCrest(p.team);
  return esc((p.name || '?').trim().charAt(0).toUpperCase());
}

function voiceRender(){
  const d = VOICE.data, list = voiceEl('voiceList'), acts = voiceEl('voiceActs');
  if (!list || !acts) return;
  const inCall = !!VOICE.pc;
  const people = d ? d.people : [];
  const count = voiceEl('voiceCount');
  count.textContent = people.length;
  count.classList.toggle('hide', !people.length);
  const fab = voiceEl('voiceFab');
  fab.classList.toggle('in-call', inCall);
  fab.classList.toggle('mic-off', inCall && (VOICE.selfMuted || !VOICE.published));
  voiceEl('voiceFabIcon').innerHTML = voiceSvg(inCall ? (VOICE.selfMuted || !VOICE.published
                                                        ? 'micoff' : 'mic') : 'wave');
  voiceEl('voiceSub').textContent = inCall
    ? (VOICE.published ? (VOICE.selfMuted ? 'You are muted' : 'You are live') : 'Listening')
    : people.length ? `${people.length} in the call` : 'Talk while you play';
  list.innerHTML = people.length ? people.map(p => {
    const mine = p.you;
    const quiet = VOICE.quiet.has(p.tag);
    const badges = [p.host ? '<span class="chat-tag host">Host</span>' : '',
      p.muted ? '<span class="voice-badge">Muted by host</span>' : '',
      mine && VOICE.selfMuted ? '<span class="voice-badge">Mic off</span>' : '',
      !p.sending && !p.muted ? '<span class="voice-badge">Listening</span>' : ''].join('');
    const btns = [];
    if (!mine && inCall && p.sending && !p.muted)
      btns.push(`<button class="voice-mini${quiet ? ' on' : ''}" onclick="voiceToggleQuiet('${esc(p.tag)}')"
        title="${quiet ? 'Hear them again' : 'Mute them for you only'}">${quiet ? 'Unmute' : 'Mute for me'}</button>`);
    if (d.is_host && !mine)
      btns.push(`<button class="voice-mini host" onclick="voiceHostMute('${esc(p.tag)}', ${!p.muted})"
        title="${p.muted ? 'Let them talk again' : 'Stop them talking in the call'}">${p.muted ? 'Allow' : 'Mute'}</button>`);
    return `<div class="voice-person${voiceIsSpeaking(p) ? ' speaking' : ''}${quiet ? ' quiet' : ''}" data-tag="${esc(p.tag)}">
      <span ${voiceTeamAttrs(p)}>${voiceMark(p)}</span>
      <div class="voice-who"><b>${esc(p.name)}${mine ? ' <i>(you)</i>' : ''}</b><span>${badges}</span></div>
      <div class="voice-btns">${btns.join('')}</div></div>`;
  }).join('') : '<p class="voice-empty">Nobody is talking yet. Join, and anyone else seated here can hear you.</p>';
  let a = '';
  if (inCall){
    if (VOICE.published)
      a += `<button class="btn ${VOICE.selfMuted ? '' : 'ghost'} voice-btn" onclick="voiceToggleMic()">
        ${voiceSvg(VOICE.selfMuted ? 'micoff' : 'mic')}${VOICE.selfMuted ? 'Unmute mic' : 'Mute mic'}</button>`;
    a += `<button class="btn ghost voice-btn leave" onclick="voiceLeave()">Leave call</button>`;
  } else if (d && d.may_join){
    a += `<button class="btn voice-btn" onclick="voiceJoin()" ${VOICE.joining ? 'disabled' : ''}>
      ${voiceSvg('mic')}${VOICE.joining ? 'Joining…' : 'Join voice'}</button>`;
  } else if (d && d.why_not){
    a += `<p class="voice-why">${esc(d.why_not)}</p>`;
  }
  acts.innerHTML = a + '<p class="voice-fine">Voice goes through Cloudflare and is never recorded.</p>';
}
