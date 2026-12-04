"""Voice chat in a room [A362].

Ratified by the user 2026-12-04: voice in draft and auction rooms joined by CODE (never one
listed on the public Join page), only when the host holds a pass -- a Pro room (A311) --
and only for seats: a computer seat or somebody watching (A345) neither talks nor listens.

Cloudflare Realtime carries the audio; this server never touches it. Each seat in the call
has ONE Cloudflare session: it sends its mic into it and receives everyone else's through
it. The server's whole job is deciding who may do what and passing the setup messages (SDP)
between the browser and Cloudflare, because Cloudflare's app secret must never reach a
browser.

That makes this module the only gatekeeper. Cloudflare checks nothing about who may listen
to whom (its own docs: "authorization belongs to your application"), so a seat's session
id is effectively a key to its audio. It never leaves the server, and nor does the seat's
id (A233): a page names somebody in the call by `tag`, a random handle that means nothing
to Cloudflare.

The call's state lives in `room_voice` (migration 070). The room poll carries
`rooms.voice_seq`, and a page fetches the call only when that moves -- A360's pattern -- so
a room with nobody talking costs nothing extra.

Where Cloudflare is reached is `TRANSPORT`, a plain function, so tests replace it with a
fake SFU and no test ever reaches Cloudflare.
"""

from __future__ import annotations

import json
import os
import secrets
import urllib.error
import urllib.request

from web import room_chat, rooms

SFU_BASE = "https://rtc.live.cloudflare.com/v1"
STUN = [{"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:443"]}]
VOICE_MAX = 10           # people in one call; a room holds at most ten seats anyway
SEEN_S = 60              # a member whose page has not polled for this long is not shown
ICE_TTL_S = 4 * 3600     # how long the relay credentials handed to a browser last
HTTP_TIMEOUT_S = 8
TRACK = "mic"            # every seat sends one track, by this name, in its own session
TAG_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
USER_AGENT = "FineLegXI-voice/1.0 (+https://fineleg.app)"


class VoiceUnavailable(Exception):
    """Cloudflare could not be reached or refused us -- a 503 the page can retry, never a
    refusal of the player."""


# --- configuration -----------------------------------------------------------------------
#
# Read when asked, never at import: `load_dotenv()` runs after import (A154's rule).

def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def enabled() -> bool:
    """Voice is on for the site: Cloudflare is configured and VOICE_ON is not switched off.
    VOICE_ON exists so voice can be turned off everywhere with no deploy."""
    if _env("VOICE_ON").lower() in ("0", "off", "false", "no"):
        return False
    return bool(_env("CF_RTC_APP_ID") and _env("CF_RTC_APP_SECRET"))


def room_allows(room: rooms.Room) -> bool:
    """Voice is a Pro room's (the host's pass, A311), and only one joined by code: a room
    listed publicly puts strangers together, and voice cannot be filtered or reviewed."""
    return bool(room.pro) and not room.is_open


def _seat(room: rooms.Room, player_id: str | None):
    """The caller's seat, or a refusal. Watchers and computer seats are not in the call."""
    p = room.players.get(player_id) if player_id else None
    if p is None or p.is_cpu:
        raise rooms.RoomError("only players seated in this room can use voice")
    return p


def why_not(room: rooms.Room, player_id: str | None) -> str | None:
    """Why the caller may not join this room's call, in words, or None if they may."""
    if not enabled():
        return "Voice is switched off at the moment."
    if room.is_open:
        return "Voice is only for rooms joined by code."
    if not room.pro:
        return "Voice comes with a Pro room: the host needs a pass."
    p = room.players.get(player_id) if player_id else None
    if p is None or p.is_cpu:
        return "Only players seated in the room can use voice."
    return None


def _require(room: rooms.Room, player_id: str | None) -> None:
    reason = why_not(room, player_id)
    if reason:
        raise rooms.RoomError(reason)


# --- Cloudflare ----------------------------------------------------------------------------

def _http(method: str, url: str, body: dict | None, token: str) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    # A named User-Agent, not Python's default: Cloudflare's edge refuses `Python-urllib/x`
    # with "error code: 1010" before the request reaches the API (seen on the first try).
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as res:
            raw = res.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise VoiceUnavailable(f"voice service refused ({exc.code}): {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise VoiceUnavailable("the voice service could not be reached") from exc
    return json.loads(raw) if raw else {}


# (method, url, body, token) -> dict. Tests replace it; nothing else should.
TRANSPORT = _http


def _sfu(method: str, path: str, body: dict | None = None) -> dict:
    out = TRANSPORT(method, f"{SFU_BASE}/apps/{_env('CF_RTC_APP_ID')}/{path}", body,
                    _env("CF_RTC_APP_SECRET"))
    if isinstance(out, dict) and out.get("errorCode"):
        raise VoiceUnavailable(f"voice service: {out.get('errorDescription') or out['errorCode']}")
    return out


def ice_servers() -> list:
    """STUN always; Cloudflare's relay (TURN) too when a TURN key is configured, for
    networks that block a direct connection. TURN is free used with the SFU."""
    key, token = _env("CF_TURN_KEY_ID"), _env("CF_TURN_KEY_TOKEN")
    if not (key and token):
        return STUN
    try:
        out = TRANSPORT("POST", f"{SFU_BASE}/turn/keys/{key}/credentials/generate-ice-servers",
                        {"ttl": ICE_TTL_S}, token)
    except VoiceUnavailable:
        return STUN            # a call that only works on open networks beats no call
    servers = out.get("iceServers") if isinstance(out, dict) else None
    return servers if isinstance(servers, list) and servers else STUN


def _close_mic(session_id: str | None, mid: str | None) -> None:
    """Stop a seat's mic at Cloudflare, by force (no SDP from its browser). Best effort: a
    track nobody sends to is collected by Cloudflare after 30 seconds anyway."""
    if not (session_id and mid):
        return
    try:
        _sfu("PUT", f"sessions/{session_id}/tracks/close",
             {"tracks": [{"mid": mid}], "force": True})
    except VoiceUnavailable:
        pass


# --- the call's rows -----------------------------------------------------------------------

def _bump(conn, code: str) -> None:
    """Move the call's counter, so every page in the room fetches the call again. Its own
    statement: never the room's full save, and never `version` (A124's reasoning)."""
    conn.execute("update rooms set voice_seq = voice_seq + 1 where code = %s", (code,))


def _new_tag() -> str:
    return "".join(secrets.choice(TAG_CHARS) for _ in range(10))


def _row(conn, code: str, member: str, *, lock: bool = False) -> dict:
    """The seat's row, made if it has none. `lock` holds it for the rest of the request, so
    a page that sends the same request twice cannot make two Cloudflare sessions."""
    conn.execute(
        "insert into room_voice (room_code, member, tag) values (%s, %s, %s) "
        "on conflict (room_code, member) do nothing", (code, member, _new_tag()))
    r = conn.execute(
        "select tag, session_id, mic_mid, mic_rev, muted from room_voice "
        f"where room_code = %s and member = %s{' for update' if lock else ''}",
        (code, member)).fetchone()
    return dict(tag=r[0], session_id=r[1], mic_mid=r[2], mic_rev=r[3], muted=r[4])


def _in_call_count(conn, code: str) -> int:
    return conn.execute("select count(*) from room_voice where room_code = %s "
                        "and session_id is not null", (code,)).fetchone()[0]


# --- what a page does ------------------------------------------------------------------------

def join(conn, room: rooms.Room, player_id: str | None) -> dict:
    """The seat enters the call: a fresh Cloudflare session (any old one is let go), and the
    servers its browser needs to connect. Sending the mic is the next step (`publish`)."""
    _require(room, player_id)
    row = _row(conn, room.code, player_id, lock=True)
    if row["session_id"] is None and _in_call_count(conn, room.code) >= VOICE_MAX:
        raise rooms.RoomError(f"the call is full ({VOICE_MAX} people)")
    _close_mic(row["session_id"], row["mic_mid"])
    session = _sfu("POST", "sessions/new").get("sessionId")
    if not session:
        raise VoiceUnavailable("the voice service gave no session")
    conn.execute(
        "update room_voice set session_id = %s, mic_mid = null, joined_at = now() "
        "where room_code = %s and member = %s", (session, room.code, player_id))
    _bump(conn, room.code)
    return dict(ice_servers=ice_servers(), tag=row["tag"], muted=row["muted"])


def publish(conn, room: rooms.Room, player_id: str | None, sdp: str, mid: str) -> dict:
    """The seat starts sending its mic: its browser's offer goes to Cloudflare and the answer
    comes back. Refused while the host has the seat muted."""
    _require(room, player_id)
    row = _row(conn, room.code, player_id, lock=True)
    if row["session_id"] is None:
        raise rooms.RoomError("join the call first")
    if row["muted"]:
        raise rooms.RoomError("the host has muted you in voice")
    out = _sfu("POST", f"sessions/{row['session_id']}/tracks/new", {
        "sessionDescription": {"type": "offer", "sdp": sdp},
        "tracks": [{"location": "local", "mid": str(mid), "trackName": TRACK}]})
    answer = (out.get("sessionDescription") or {}).get("sdp")
    if not answer:
        raise VoiceUnavailable("the voice service did not answer")
    conn.execute(
        "update room_voice set mic_mid = %s, mic_rev = mic_rev + 1 "
        "where room_code = %s and member = %s", (str(mid), room.code, player_id))
    _bump(conn, room.code)
    return dict(sdp=answer)


def pull(conn, room: rooms.Room, player_id: str | None, tags: list[str]) -> dict:
    """The seat starts hearing the people named by `tags`. Only people in the call, sending
    and not the caller are pulled (a muted seat is not sending: `mute` clears its mic); anything else asked for is skipped, never
    refused, because the call may have moved on since the page looked. Returns Cloudflare's
    offer for the browser to answer (`answer`), and which receiving slot is whose."""
    _require(room, player_id)
    me = _row(conn, room.code, player_id)
    if me["session_id"] is None:
        raise rooms.RoomError("join the call first")
    wanted = [str(t) for t in tags][:VOICE_MAX]
    if not wanted:
        return dict(sdp=None, tracks=[])
    rows = conn.execute(
        "select tag, session_id, mic_rev from room_voice where room_code = %s "
        "and tag = any(%s) and member <> %s and session_id is not null "
        "and mic_mid is not null", (room.code, wanted, player_id)).fetchall()
    rows = [r for r in rows if r[0] in set(wanted)]
    if not rows:
        return dict(sdp=None, tracks=[])
    out = _sfu("POST", f"sessions/{me['session_id']}/tracks/new", {
        "tracks": [{"location": "remote", "sessionId": r[1], "trackName": TRACK}
                   for r in rows]})
    tracks = []
    for r, t in zip(rows, out.get("tracks") or []):
        if isinstance(t, dict) and t.get("mid") and not t.get("errorCode"):
            tracks.append(dict(tag=r[0], mid=str(t["mid"]), rev=r[2]))
    offer = (out.get("sessionDescription") or {}).get("sdp")
    needs = bool(out.get("requiresImmediateRenegotiation"))
    return dict(sdp=offer if (needs and tracks) else None, tracks=tracks)


def answer(conn, room: rooms.Room, player_id: str | None, sdp: str) -> None:
    """The browser's answer to an offer Cloudflare made in `pull`."""
    _require(room, player_id)
    me = _row(conn, room.code, player_id)
    if me["session_id"] is None:
        raise rooms.RoomError("join the call first")
    _sfu("PUT", f"sessions/{me['session_id']}/renegotiate",
         {"sessionDescription": {"type": "answer", "sdp": sdp}})


def leave(conn, room: rooms.Room, player_id: str | None) -> None:
    """The seat leaves the call. Allowed even where joining no longer is (the room stopped
    being Pro, the seat left), so a page can always hang up."""
    if not player_id:
        return
    drop(conn, room.code, player_id)


def drop(conn, code: str, member: str | None = None) -> None:
    """Take one seat, or everybody (`member` None), out of the room's call: their mic is
    stopped at Cloudflare and they no longer appear in it. Used when a seat leaves or is
    removed from the room and when the room stops being a Pro room. The rows stay, so a
    host's mute still holds if the seat comes back."""
    where = "room_code = %s and session_id is not null"
    args: tuple = (code,)
    if member is not None:
        where += " and member = %s"
        args = (code, member)
    gone = conn.execute(f"select session_id, mic_mid from room_voice where {where} "
                        "for update", args).fetchall()
    if not gone:
        return
    conn.execute("update room_voice set session_id = null, mic_mid = null, joined_at = null "
                 f"where {where}", args)
    _bump(conn, code)
    for session_id, mid in gone:
        _close_mic(session_id, mid)


def mute(conn, room: rooms.Room, player_id: str | None, tag: str, on: bool) -> None:
    """The host mutes or unmutes a seat in the call. A muted seat stays in the call and still
    hears it; its mic is stopped at Cloudflare and `publish` refuses it until unmuted, so
    the mute holds whatever its page does. It survives the seat leaving and rejoining."""
    if player_id is None or player_id != room.host_id:
        raise rooms.RoomError("only the host can do that")
    row = conn.execute(
        "select member, session_id, mic_mid, muted from room_voice "
        "where room_code = %s and tag = %s for update", (room.code, str(tag))).fetchone()
    if row is None:
        raise rooms.RoomError("that person is not in the call")
    member, session_id, mid, muted = row
    if member == room.host_id:
        raise rooms.RoomError("the host cannot mute themselves")
    if bool(on) == muted:
        return
    if on:
        conn.execute("update room_voice set muted = true, mic_mid = null "
                     "where room_code = %s and member = %s", (room.code, member))
        _close_mic(session_id, mid)
    else:
        conn.execute("update room_voice set muted = false "
                     "where room_code = %s and member = %s", (room.code, member))
    _bump(conn, room.code)


def call(conn, room: rooms.Room, caller_id: str | None) -> dict:
    """Who is in the call, as the caller's page shows it, and what the caller may do. Names,
    team colours and tags only -- never a seat's id or a Cloudflare id."""
    rows = conn.execute(
        "select member, tag, mic_mid is not null, mic_rev, muted from room_voice "
        "where room_code = %s and session_id is not null order by joined_at, tag",
        (room.code,)).fetchall()
    people, you = [], None
    for member, tag, sending, rev, muted in rows:
        if member not in room.players or room.players[member].is_cpu:
            continue                      # left the room; `drop` will catch up with them
        age = (room.presence.get(member) or {}).get("age")
        if age is not None and age > SEEN_S and member != caller_id:
            continue                      # their page has gone quiet: probably closed
        who = room_chat.sender_of(room, member)
        entry = dict(tag=tag, name=who["name"], team=who["team"],
                     kit_colour=who["kit_colour"], host=who["is_host"],
                     sending=bool(sending), rev=int(rev), muted=bool(muted),
                     you=member == caller_id)
        people.append(entry)
        if member == caller_id:
            you = entry
    reason = why_not(room, caller_id)
    you_muted = bool(you and you["muted"])
    if you is None and caller_id and not reason:
        r = conn.execute("select muted from room_voice where room_code = %s and member = %s",
                         (room.code, caller_id)).fetchone()
        you_muted = bool(r and r[0])
    full = you is None and len(people) >= VOICE_MAX
    return dict(
        people=people, in_call=you is not None, muted=you_muted,
        may_join=reason is None and not full,
        why_not=reason or (f"The call is full ({VOICE_MAX} people)." if full else None),
        is_host=caller_id is not None and caller_id == room.host_id,
        max=VOICE_MAX, seq=room.voice_seq,
    )
