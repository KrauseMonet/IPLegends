"""[A362] Voice chat in a room.

Cloudflare is never reached: `voice.TRANSPORT` is replaced by a fake SFU that records every
call and answers as Cloudflare's API does. The rules that need no database run always. The
rest is SQL a fake connection cannot check -- the call's rows, the counter the room poll
reads, the row lock -- so it runs against a REAL Postgres, opt-in like tests/test_room_chat.py:
point IPLEGENDS_SCRATCH_DB at a throwaway, fully migrated database. The page's own list rules
run under node.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from contextlib import contextmanager

import pytest

from web import rooms, voice

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")

CODE = "ZZVOX1"
HOST, GUEST, THIRD, CPU, WATCHER = "hostid123", "guestid456", "thirdid789", "cpuid000", "watchid9"


class FakeSFU:
    """Cloudflare's SFU and TURN API as far as voice.py uses them."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.n = 0

    def __call__(self, method, url, body, token):
        path = url.split("/v1/", 1)[1]
        self.calls.append((method, path, body))
        assert token, "a request went out with no secret"
        if path.endswith("generate-ice-servers"):
            return {"iceServers": [{"urls": ["turn:turn.cloudflare.com:3478"],
                                    "username": "u", "credential": "c"}]}
        if path.endswith("sessions/new"):
            self.n += 1
            return {"sessionId": f"cfsession{self.n}"}
        if path.endswith("tracks/new"):
            tracks = body.get("tracks") or []
            if tracks and tracks[0]["location"] == "local":
                return {"sessionDescription": {"type": "answer", "sdp": "ANSWER"},
                        "tracks": [{"mid": tracks[0]["mid"], "trackName": "mic"}]}
            return {"sessionDescription": {"type": "offer", "sdp": "OFFER"},
                    "requiresImmediateRenegotiation": True,
                    "tracks": [{"mid": str(10 + i), "trackName": "mic",
                                "sessionId": t["sessionId"]} for i, t in enumerate(tracks)]}
        return {}

    def paths(self, suffix):
        return [(m, p, b) for m, p, b in self.calls if p.endswith(suffix)]


@pytest.fixture
def sfu(monkeypatch):
    fake = FakeSFU()
    monkeypatch.setattr(voice, "TRANSPORT", fake)
    monkeypatch.setenv("CF_RTC_APP_ID", "app123")
    monkeypatch.setenv("CF_RTC_APP_SECRET", "secret123")
    monkeypatch.delenv("CF_TURN_KEY_ID", raising=False)
    monkeypatch.delenv("CF_TURN_KEY_TOKEN", raising=False)
    monkeypatch.delenv("VOICE_ON", raising=False)
    return fake


def _room(pro=True, is_open=False) -> rooms.Room:
    r = rooms.Room(code=CODE, format="league", timer_seconds=30, seed=1, host_id=HOST,
                   game="auction", pro=pro, is_open=is_open,
                   players={HOST: rooms.RoomPlayer(HOST, "Asha", False, franchise="MI"),
                            GUEST: rooms.RoomPlayer(GUEST, "Ben", False, franchise="KKR"),
                            THIRD: rooms.RoomPlayer(THIRD, "Cara", False, franchise="RCB"),
                            CPU: rooms.RoomPlayer(CPU, "CSK", True, franchise="CSK")})
    r.spectators = {WATCHER: "Kiran"}
    return r


# --- no database ----------------------------------------------------------------------

def test_voice_needs_cloudflare_configured_and_can_be_switched_off(sfu, monkeypatch):
    assert voice.enabled()
    for off in ("0", "off", "false", "OFF"):
        monkeypatch.setenv("VOICE_ON", off)
        assert not voice.enabled()
    monkeypatch.setenv("VOICE_ON", "1")
    assert voice.enabled()
    monkeypatch.delenv("CF_RTC_APP_SECRET")
    assert not voice.enabled()


def test_voice_is_only_a_pro_room_joined_by_code(sfu):
    assert voice.why_not(_room(), GUEST) is None
    assert "code" in voice.why_not(_room(is_open=True), GUEST)
    assert "pass" in voice.why_not(_room(pro=False), GUEST)
    assert "code" in voice.why_not(_room(pro=True, is_open=True), HOST)


def test_only_seated_players_may_use_voice(sfu):
    for pid in (CPU, WATCHER, "stranger", None, ""):
        assert "seated" in voice.why_not(_room(), pid)
    assert voice.why_not(_room(), HOST) is None


def test_the_relay_is_offered_only_when_a_turn_key_is_set(sfu, monkeypatch):
    assert voice.ice_servers() == voice.STUN and not sfu.calls
    monkeypatch.setenv("CF_TURN_KEY_ID", "key1")
    monkeypatch.setenv("CF_TURN_KEY_TOKEN", "tok1")
    servers = voice.ice_servers()
    assert servers[0]["credential"] == "c"
    method, path, body = sfu.calls[-1]
    assert (method, path) == ("POST", "turn/keys/key1/credentials/generate-ice-servers")
    assert body == {"ttl": voice.ICE_TTL_S}


def test_a_relay_that_fails_falls_back_to_stun(sfu, monkeypatch):
    monkeypatch.setenv("CF_TURN_KEY_ID", "key1")
    monkeypatch.setenv("CF_TURN_KEY_TOKEN", "tok1")

    def down(*a):
        raise voice.VoiceUnavailable("down")
    monkeypatch.setattr(voice, "TRANSPORT", down)
    assert voice.ice_servers() == voice.STUN


def test_a_cloudflare_error_body_is_unavailable_not_a_refusal(sfu, monkeypatch):
    monkeypatch.setattr(voice, "TRANSPORT",
                        lambda *a: {"errorCode": "bad", "errorDescription": "nope"})
    with pytest.raises(voice.VoiceUnavailable, match="nope"):
        voice._sfu("POST", "sessions/new")


def test_requests_to_cloudflare_carry_a_named_user_agent(monkeypatch):
    """Cloudflare's edge refuses Python's default User-Agent with error 1010 before the API
    sees the request -- found live, against the real service."""
    import io
    import urllib.request
    seen = {}

    def fake_urlopen(req, timeout):
        seen["ua"] = req.get_header("User-agent")
        seen["auth"] = req.get_header("Authorization")
        return io.BytesIO(b'{"sessionId": "s"}')
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert voice._http("POST", "https://rtc.live.cloudflare.com/v1/x", None, "tok") == \
        {"sessionId": "s"}
    assert seen["ua"] == voice.USER_AGENT and "Python" not in seen["ua"]
    assert seen["auth"] == "Bearer tok"


# --- a real Postgres ------------------------------------------------------------------

@pytest.fixture
def pg(sfu):
    import psycopg
    conn = psycopg.connect(SCRATCH, autocommit=True)
    conn.execute("delete from rooms where code = %s", (CODE,))
    rooms._save_room(conn, _room())
    try:
        yield conn
    finally:
        conn.execute("delete from rooms where code = %s", (CODE,))
        conn.close()


def _load(conn):
    return rooms._load_room(conn, CODE, lock=False)


def _cf(conn, member):
    return conn.execute("select session_id, mic_mid, mic_rev, muted, tag from room_voice "
                        "where room_code = %s and member = %s", (CODE, member)).fetchone()


def _in(conn, pid, mid="0"):
    voice.join(conn, _load(conn), pid)
    voice.publish(conn, _load(conn), pid, f"OFFER-{pid}", mid)


def _tag(conn, pid):
    return _cf(conn, pid)[4]


@needs_pg
def test_joining_makes_a_session_and_moves_the_counter(pg, sfu):
    before = _load(pg).voice_seq
    out = voice.join(pg, _load(pg), GUEST)
    assert out["ice_servers"] == voice.STUN and re.fullmatch(r"[a-z0-9]{10}", out["tag"])
    assert _cf(pg, GUEST)[0] == "cfsession1"
    assert _load(pg).voice_seq > before
    call = voice.call(pg, _load(pg), GUEST)
    assert call["in_call"] and [p["name"] for p in call["people"]] == ["Ben"]
    assert call["people"][0]["sending"] is False


@needs_pg
def test_the_call_never_carries_a_seat_id_or_a_cloudflare_id(pg, sfu):
    _in(pg, GUEST)
    _in(pg, HOST, "1")
    text = repr(voice.call(pg, _load(pg), HOST)) + repr(voice.call(pg, _load(pg), WATCHER))
    for secret in (HOST, GUEST, "cfsession1", "cfsession2"):
        assert secret not in text
    pulled = voice.pull(pg, _load(pg), HOST, [_tag(pg, GUEST)])
    assert "cfsession" not in repr(pulled) and GUEST not in repr(pulled)


@needs_pg
def test_rejoining_lets_the_old_session_go(pg, sfu):
    _in(pg, GUEST, "3")
    voice.join(pg, _load(pg), GUEST)
    assert _cf(pg, GUEST)[:2] == ("cfsession2", None)
    (_m, path, body), = sfu.paths("tracks/close")
    assert path.startswith("apps/app123/sessions/cfsession1/") and body["force"] is True
    assert body["tracks"] == [{"mid": "3"}]


@needs_pg
def test_publishing_sends_the_offer_and_moves_the_track_revision(pg, sfu):
    with pytest.raises(rooms.RoomError, match="join"):
        voice.publish(pg, _load(pg), GUEST, "OFFER", "0")
    voice.join(pg, _load(pg), GUEST)
    out = voice.publish(pg, _load(pg), GUEST, "OFFER-X", "4")
    assert out == {"sdp": "ANSWER"}
    _m, path, body = sfu.paths("tracks/new")[-1]
    assert path == "apps/app123/sessions/cfsession1/tracks/new"
    assert body["sessionDescription"] == {"type": "offer", "sdp": "OFFER-X"}
    assert body["tracks"] == [{"location": "local", "mid": "4", "trackName": "mic"}]
    assert _cf(pg, GUEST)[1:3] == ("4", 1)


@needs_pg
def test_pulling_hears_only_others_who_are_sending_and_not_muted(pg, sfu):
    _in(pg, HOST)
    _in(pg, GUEST)
    voice.join(pg, _load(pg), THIRD)                     # in the call, not sending
    tags = {pid: _tag(pg, pid) for pid in (HOST, GUEST, THIRD)}
    out = voice.pull(pg, _load(pg), HOST, list(tags.values()) + ["nosuchtag0"])
    assert [t["tag"] for t in out["tracks"]] == [tags[GUEST]]
    assert out["sdp"] == "OFFER"
    _m, path, body = sfu.paths("tracks/new")[-1]
    assert path == "apps/app123/sessions/cfsession1/tracks/new"     # the HOST's session
    assert body["tracks"] == [{"location": "remote", "sessionId": "cfsession2",
                               "trackName": "mic"}]
    voice.mute(pg, _load(pg), HOST, tags[GUEST], True)
    assert voice.pull(pg, _load(pg), HOST, [tags[GUEST]]) == {"sdp": None, "tracks": []}


@needs_pg
def test_pulling_and_answering_need_the_caller_in_the_call(pg, sfu):
    _in(pg, GUEST)
    with pytest.raises(rooms.RoomError, match="join"):
        voice.pull(pg, _load(pg), HOST, [_tag(pg, GUEST)])
    with pytest.raises(rooms.RoomError, match="join"):
        voice.answer(pg, _load(pg), HOST, "ANSWER")
    voice.join(pg, _load(pg), HOST)
    voice.answer(pg, _load(pg), HOST, "MY-ANSWER")
    (method, path, body), = sfu.paths("renegotiate")
    assert (method, path) == ("PUT", "apps/app123/sessions/cfsession2/renegotiate")
    assert body == {"sessionDescription": {"type": "answer", "sdp": "MY-ANSWER"}}


@needs_pg
def test_the_hosts_mute_stops_the_mic_and_holds_until_lifted(pg, sfu):
    _in(pg, GUEST, "7")
    tag = _tag(pg, GUEST)
    seq = _load(pg).voice_seq
    voice.mute(pg, _load(pg), HOST, tag, True)
    assert _load(pg).voice_seq > seq
    # a muted seat is not sending, which is what keeps every page from pulling it
    me = voice.call(pg, _load(pg), GUEST)["people"][0]
    assert (me["muted"], me["sending"]) == (True, False)
    (_m, path, body), = sfu.paths("tracks/close")
    assert "cfsession1" in path and body == {"tracks": [{"mid": "7"}], "force": True}
    with pytest.raises(rooms.RoomError, match="muted"):
        voice.publish(pg, _load(pg), GUEST, "OFFER", "8")
    # leaving and coming back does not lift it
    voice.leave(pg, _load(pg), GUEST)
    voice.join(pg, _load(pg), GUEST)
    assert voice.call(pg, _load(pg), GUEST)["muted"] is True
    with pytest.raises(rooms.RoomError, match="muted"):
        voice.publish(pg, _load(pg), GUEST, "OFFER", "8")
    voice.mute(pg, _load(pg), HOST, tag, False)
    voice.publish(pg, _load(pg), GUEST, "OFFER", "8")
    assert _cf(pg, GUEST)[1:3] == ("8", 2)


@needs_pg
def test_only_the_host_mutes_and_never_themselves(pg, sfu):
    _in(pg, GUEST)
    _in(pg, HOST, "1")
    with pytest.raises(rooms.RoomError, match="only the host"):
        voice.mute(pg, _load(pg), THIRD, _tag(pg, GUEST), True)
    with pytest.raises(rooms.RoomError, match="themselves"):
        voice.mute(pg, _load(pg), HOST, _tag(pg, HOST), True)
    with pytest.raises(rooms.RoomError, match="not in the call"):
        voice.mute(pg, _load(pg), HOST, "nosuchtag0", True)


@needs_pg
def test_leaving_takes_the_seat_out_and_closes_its_mic(pg, sfu):
    _in(pg, GUEST, "5")
    seq = _load(pg).voice_seq
    voice.leave(pg, _load(pg), GUEST)
    assert _cf(pg, GUEST)[:2] == (None, None)
    assert _load(pg).voice_seq > seq
    assert sfu.paths("tracks/close")[-1][2]["tracks"] == [{"mid": "5"}]
    assert voice.call(pg, _load(pg), HOST)["people"] == []


@needs_pg
def test_dropping_everybody_ends_the_call(pg, sfu):
    _in(pg, GUEST, "1")
    _in(pg, HOST, "2")
    voice.drop(pg, CODE)
    assert voice.call(pg, _load(pg), HOST)["people"] == []
    assert len(sfu.paths("tracks/close")) == 2
    seq = _load(pg).voice_seq
    voice.drop(pg, CODE)                         # nobody left: nothing moves
    assert _load(pg).voice_seq == seq


@needs_pg
def test_the_call_is_full_at_its_limit(pg, sfu, monkeypatch):
    monkeypatch.setattr(voice, "VOICE_MAX", 2)
    voice.join(pg, _load(pg), HOST)
    voice.join(pg, _load(pg), GUEST)
    with pytest.raises(rooms.RoomError, match="full"):
        voice.join(pg, _load(pg), THIRD)
    voice.join(pg, _load(pg), GUEST)             # rejoining is not a new place
    call = voice.call(pg, _load(pg), THIRD)
    assert call["may_join"] is False and "full" in call["why_not"]


@needs_pg
def test_an_open_room_a_plain_room_and_a_watcher_are_refused(pg, sfu):
    for pid in (WATCHER, CPU):
        with pytest.raises(rooms.RoomError, match="seated"):
            voice.join(pg, _load(pg), pid)
    pg.execute("update rooms set pro = false where code = %s", (CODE,))
    with pytest.raises(rooms.RoomError, match="pass"):
        voice.join(pg, _load(pg), GUEST)
    pg.execute("update rooms set pro = true, is_open = true where code = %s", (CODE,))
    with pytest.raises(rooms.RoomError, match="code"):
        voice.join(pg, _load(pg), GUEST)
    assert not sfu.calls


@needs_pg
def test_a_member_whose_page_went_quiet_is_not_shown_except_to_themselves(pg, sfu):
    _in(pg, GUEST)
    pg.execute("insert into room_presence (room_code, member, seen_at) "
               "values (%s, %s, now() - make_interval(secs => %s))",
               (CODE, GUEST, voice.SEEN_S + 30))
    assert voice.call(pg, _load(pg), HOST)["people"] == []
    assert [p["name"] for p in voice.call(pg, _load(pg), GUEST)["people"]] == ["Ben"]


@needs_pg
def test_the_room_poll_says_who_may_use_voice(pg, sfu):
    from web import app as app_mod
    room = _load(pg)
    assert app_mod._watch_fields(room, GUEST)["voice_on"] is True
    assert app_mod._watch_fields(room, WATCHER)["voice_on"] is False
    voice.join(pg, _load(pg), GUEST)
    assert app_mod._watch_fields(_load(pg), GUEST)["voice_seq"] == _load(pg).voice_seq > 0


@needs_pg
def test_the_routes_join_hear_and_refuse(pg, sfu, monkeypatch):
    from fastapi.testclient import TestClient
    from web import app as app_mod

    @contextmanager
    def scratch():
        yield pg
    monkeypatch.setattr(app_mod, "_db", scratch)
    with TestClient(app_mod.app) as client:
        base = f"/api/rooms/{CODE}/voice"
        r = client.post(f"{base}/join", json={"player_id": GUEST})
        assert r.status_code == 200 and r.json()["voice"]["in_call"] is True
        assert GUEST not in r.text and "cfsession" not in r.text
        r = client.post(f"{base}/publish", json={"player_id": GUEST, "sdp": "O", "mid": "0"})
        assert r.json() == {"sdp": "ANSWER", "tracks": []}
        client.post(f"{base}/join", json={"player_id": HOST})
        tag = client.get(base, params={"player_id": HOST}).json()["people"][0]["tag"]
        r = client.post(f"{base}/pull", json={"player_id": HOST, "tags": [tag]})
        assert r.json()["tracks"][0]["tag"] == tag and "cfsession" not in r.text
        assert client.post(f"{base}/answer",
                           json={"player_id": HOST, "sdp": "A"}).status_code == 204
        assert client.post(f"{base}/join", json={"player_id": WATCHER}).status_code == 400
        assert client.get("/api/rooms/NOROOM/voice").status_code == 404
        r = client.post(f"{base}/mute", json={"player_id": HOST, "tag": tag, "on": True})
        assert r.status_code == 200
        assert {q["tag"]: q["muted"] for q in r.json()["people"]}[tag] is True

        def down(*a):
            raise voice.VoiceUnavailable("down")
        monkeypatch.setattr(voice, "TRANSPORT", down)
        assert client.post(f"{base}/join", json={"player_id": THIRD}).status_code == 503


@needs_pg
def test_leaving_the_room_or_losing_pro_ends_voice(pg, sfu, monkeypatch):
    """The routes that take a seat out of a lobby, and the one that makes a room plain
    again, take it out of the call too."""
    from fastapi.testclient import TestClient
    from web import app as app_mod

    @contextmanager
    def scratch():
        yield pg
    monkeypatch.setattr(app_mod, "_db", scratch)
    with TestClient(app_mod.app) as client:
        for pid in (HOST, GUEST, THIRD):
            _in(pg, pid)
        assert client.post(f"/api/rooms/{CODE}/leave",
                           json={"player_id": GUEST}).status_code == 200
        assert _cf(pg, GUEST)[0] is None and _cf(pg, THIRD)[0] is not None
        assert client.post(f"/api/rooms/{CODE}/kick",
                           json={"player_id": HOST, "target_id": THIRD}).status_code == 200
        assert _cf(pg, THIRD)[0] is None and _cf(pg, HOST)[0] is not None
        assert client.post(f"/api/rooms/{CODE}/pro",
                           json={"player_id": HOST, "on": False}).status_code == 200
        assert _cf(pg, HOST)[0] is None


# --- the page ---------------------------------------------------------------------------

STATIC = os.path.join(os.path.dirname(__file__), "..", "web", "static")


def _read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def test_the_room_page_loads_voice():
    assert "/static/room_voice.js?v=" in _read("room.html")


def test_every_room_payload_reaches_voice_before_the_staleness_check():
    js = _read("room.js")
    body = js[js.index("function applyRoom(room){"):]
    body = body[:body.index("\n}\n")]
    assert "voiceOnRoom(room)" in body
    assert body.index("voiceOnRoom(room)") < body.index("return false")


def _node(expr: str):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    src = _read("room_voice.js")
    script = src + f"\nprocess.stdout.write(JSON.stringify({expr}));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


PEOPLE = """[
  {tag:'me', you:true, sending:true, muted:false, rev:1},
  {tag:'new', you:false, sending:true, muted:false, rev:1},
  {tag:'same', you:false, sending:true, muted:false, rev:2},
  {tag:'moved', you:false, sending:true, muted:false, rev:3},
  {tag:'quiet', you:false, sending:false, muted:false, rev:0},
  {tag:'hushed', you:false, sending:false, muted:true, rev:1}]"""
PULLED = "new Map([['same',{mid:'1',rev:2}],['moved',{mid:'2',rev:2}],['left',{mid:'3',rev:1}],['hushed',{mid:'4',rev:1}]])"


def test_the_page_pulls_new_and_moved_tracks_and_nobody_else():
    got = _node(f"voiceWanted({PEOPLE}, {PULLED}).map(p => p.tag)")
    assert got == ["new", "moved"]


def test_the_page_lets_go_of_people_who_stopped_sending():
    assert sorted(_node(f"voiceGone({PEOPLE}, {PULLED})")) == ["hushed", "left"]
