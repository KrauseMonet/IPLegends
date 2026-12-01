// [A344] Follows, blocks and reports, shared by the player page (/u/<name>) and the profile.
// Rules live on the server (web/social.py): anyone may follow anyone; following each other
// shows the career card and the rivalry; a block removes follows both ways.

const SOCIAL_JSON = {'Content-Type': 'application/json'};

async function socialCall(method, path, body){
  return api(path, {method, headers: SOCIAL_JSON, body: body ? JSON.stringify(body) : undefined});
}

function socialFollow(username, on){
  return socialCall(on ? 'POST' : 'DELETE', `/api/players/${encodeURIComponent(username)}/follow`);
}

function socialBlock(username, on){
  return socialCall(on ? 'POST' : 'DELETE', `/api/players/${encodeURIComponent(username)}/block`);
}

function socialReport(username, reason, note){
  return socialCall('POST', `/api/players/${encodeURIComponent(username)}/report`, {reason, note});
}

const REPORT_REASONS = [
  ['name', 'Offensive username'], ['kit', 'Offensive team kit'],
  ['cheating', 'Cheating'], ['other', 'Something else'],
];

// One player in a list: badge, name linking to their page, and an optional button.
function socialPersonHtml(p, button){
  const side = {short: p.username, name: p.username, kit: p.kit};
  return `<div class="sp-row">${sideBadge(side, 'sp-badge')}
    <span class="sp-name">${playerLink(p.username)}${p.mutual ? ' <em class="sp-mutual">follows you back</em>' : ''}</span>
    ${button || ''}</div>`;
}
