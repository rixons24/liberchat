import pytest
from starlette.websockets import WebSocketDisconnect

from app.config import settings
from app.database import SessionLocal
from app.models.media import Media
from app.models.report import MessageReport
from app.models.user import User
from app.services import media_pipeline, scan_client, storage_client
from tests.conftest import sealed


def chat(client, thread_id, token):
    ws = client.websocket_connect(f"/dm/ws/{thread_id}")
    ws.__enter__()
    ws.send_json({"type": "auth", "token": token})
    return ws


def say(ws, **data):
    ws.send_json({"type": "message", "client_id": "c1", "ciphertext": None, "media_id": None, **data})
    return ws.receive_json()


@pytest.fixture
def pair(client, person):
    """asha posts, juma answers and has sent one message."""
    asha, juma = person("asha"), person("juma")
    post = asha.publish()
    thread = juma.answer(post)
    ws = chat(client, thread, juma.token)
    assert ws.receive_json() == {"type": "ready"}
    assert say(ws, ciphertext=sealed())["type"] == "ack"
    yield asha, juma, post, thread, ws
    ws.__exit__(None, None, None)


@pytest.fixture
def storage(monkeypatch):
    files = {}

    async def put(key, data): files[key] = data
    async def delete(key): files.pop(key, None)
    async def url(key, expires_in=60): return f"https://files.test/{key}"

    monkeypatch.setattr(storage_client, "put_object", put)
    monkeypatch.setattr(storage_client, "delete_object", delete)
    monkeypatch.setattr(storage_client, "get_signed_url", url)
    return files


@pytest.fixture
def scanner(monkeypatch, storage):
    """Pretends a real scanner is connected. Files starting with BAD are hits."""
    async def scan(data, media_type):
        return scan_client.ScanResult(hit=data.startswith(b"BAD"))
    monkeypatch.setattr(scan_client, "scan", scan)
    monkeypatch.setattr(scan_client, "is_ready", lambda: True)
    monkeypatch.setattr(settings, "media_uploads_enabled", True)
    return storage


def upload(who, data=b"photo", kind="image"):
    return who.post("/media/upload", files={"file": ("f", data)}, data={"media_type": kind})


# ---- feed ----

def test_feed_needs_login_and_hides_authors(client, person):
    asha, juma = person("asha"), person("juma")
    asha.publish()
    assert client.get("/posts/feed").status_code == 401
    seen = juma.get("/posts/feed").json()[0]
    assert asha.id not in str(seen) and seen["is_mine"] is False
    assert asha.get("/posts/feed").json()[0]["is_mine"] is True


@pytest.mark.parametrize("body", ["im 16 looking for fun", "17yo here", "nina miaka 15", "call me 0745 507 019", "see https://x.example"])
def test_posts_that_are_refused(person, body):
    assert person("asha").post("/posts/", json={"body_text": body}).status_code == 400


@pytest.mark.parametrize("body", ["I'm 25, new in town", "Free after 17:30?", "I am 5 min from the beach", "Nina miaka 28", "Running 10 km on Saturday"])
def test_posts_that_are_fine(person, body):
    assert person("asha").post("/posts/", json={"body_text": body}).status_code == 200


def test_box_numbers_pictures_and_length(person):
    asha = person("asha")
    first = asha.post("/posts/", json={"body_text": "Coffee?", "picture": "mug", "location_label": "  Stone   Town "}).json()
    second = asha.post("/posts/", json={"body_text": "Football?"}).json()
    assert first["picture"] == "mug" and first["location_label"] == "Stone Town"
    assert second["picture"] is None and second["box_number"] > first["box_number"] > 1000
    assert asha.post("/posts/", json={"body_text": "x", "picture": "gun"}).status_code == 422
    assert asha.post("/posts/", json={"body_text": "x" * 240}).status_code == 200
    assert asha.post("/posts/", json={"body_text": "x" * 241}).status_code == 422


def test_feed_filters_and_areas(person):
    asha, juma = person("asha"), person("juma")
    for body, tag, area in [("a", "CASUAL", "NUNGWI"), ("b", "SERIOUS", "Nungwi"), ("c", "CASUAL", "Fumba"), ("d", "OTHER", None)]:
        assert asha.post("/posts/", json={"body_text": body, "intent_tags": [tag], "location_label": area}).status_code == 200
    seen = lambda who, q: sorted(p["body_text"] for p in who.get(f"/posts/feed?{q}").json())
    assert seen(juma, "tag=CASUAL") == ["a", "c"]
    assert seen(juma, "area=nungwi") == ["a", "b"]
    assert seen(juma, "area=nungwi&tag=SERIOUS") == ["b"]
    assert seen(juma, "mine=true") == [] and seen(asha, "mine=true") == ["a", "b", "c", "d"]
    assert juma.get("/posts/feed?tag=NONSENSE").status_code == 422
    areas = juma.get("/posts/areas").json()
    assert [(a["name"].lower(), a["count"]) for a in areas] == [("nungwi", 2), ("fumba", 1)]


def test_areas_leave_out_people_you_blocked(person):
    asha, juma = person("asha"), person("juma")
    post = asha.publish()
    assert juma.post("/blocks", json={"post_id": post}).status_code == 200
    assert juma.get("/posts/areas").json() == []


def test_chat_shows_the_note_until_it_is_gone(person):
    asha, juma = person("asha"), person("juma")
    post = asha.publish("Chess tonight?")
    thread = juma.answer(post)
    note = juma.get(f"/dm/thread/{thread}").json()["note"]
    assert note["body_text"] == "Chess tonight?" and note["is_mine"] is False and asha.id not in str(note)
    assert asha.get(f"/dm/thread/{thread}").json()["note"]["is_mine"] is True
    assert asha.delete(f"/posts/{post}").status_code == 200
    gone = juma.get(f"/dm/thread/{thread}").json()["note"]
    assert gone["body_text"] is None and gone["box_number"] == note["box_number"]


# ---- chat ----

def test_messages_reach_the_other_person(client, pair):
    asha, juma, _, thread, ws = pair
    other = chat(client, thread, asha.token)
    other.receive_json()
    assert say(ws, ciphertext=sealed("hi"))["type"] == "ack"
    got = other.receive_json()
    assert got["type"] == "message" and got["sender_id"] == juma.id
    other.__exit__(None, None, None)
    assert len(asha.get(f"/dm/thread/{thread}/messages").json()) == 2


def test_plain_text_is_refused(pair):
    *_, ws = pair
    r = say(ws, ciphertext="hello, not encrypted")
    assert r["type"] == "error" and "encrypted" in r["detail"]


def test_strangers_cannot_open_a_chat(client, person, pair):
    _, _, _, thread, _ = pair
    eve = person("eve")
    assert eve.get(f"/dm/thread/{thread}").status_code == 404
    assert eve.get(f"/dm/thread/{thread}/keys").status_code == 404
    ws = chat(client, thread, eve.token)
    with pytest.raises(WebSocketDisconnect):
        ws.receive_json()
    ws.__exit__(None, None, None)


def test_empty_chats_stay_out_of_the_inbox(person):
    asha, juma = person("asha"), person("juma")
    juma.answer(asha.publish())
    assert asha.get("/dm/threads").json() == []


# ---- blocking ----

def test_block_hides_both_ways_and_can_be_undone(pair):
    asha, juma, post, thread, ws = pair
    juma.publish("Volleyball?")
    assert asha.post("/blocks", json={"thread_id": thread}).status_code == 200
    assert asha.post("/blocks", json={"thread_id": thread}).status_code in (200, 404)
    assert say(ws, ciphertext=sealed())["type"] == "error", "an open chat must stop too"
    for who in (asha, juma):
        assert all(p["is_mine"] for p in who.get("/posts/feed").json())
        assert who.get("/dm/threads").json() == []
        assert who.get(f"/dm/thread/{thread}").status_code == 404
    assert juma.post("/dm/thread/start", json={"post_id": post}).status_code == 404
    entry = asha.get("/blocks").json()[0]
    assert entry["handle"] == "juma" and juma.get("/blocks").json() == []
    assert juma.delete(f"/blocks/{entry['id']}").status_code == 404
    assert asha.delete(f"/blocks/{entry['id']}").status_code == 200
    assert say(ws, ciphertext=sealed())["type"] == "ack"


def test_blocking_from_a_post_does_not_reveal_the_author(person):
    asha, juma = person("asha"), person("juma")
    juma.post("/blocks", json={"post_id": asha.publish()})
    assert juma.get("/blocks").json()[0]["handle"] is None


# ---- reports ----

def test_report_keeps_evidence_and_freezes_the_chat(pair, admin):
    asha, juma, _, thread, ws = pair
    r = asha.post("/reports/file", json={
        "thread_id": thread, "reason": "threat_or_violence",
        "snapshot": [{"id": "1", "sender": "reported", "text": "a threat"}]})
    assert r.status_code == 200, r.text
    assert say(ws, ciphertext=sealed())["type"] == "error"
    assert juma.get("/auth/me").json()["status"] == "suspended_dm"
    case = admin.get(f"/mod/case/{r.json()['report_id']}").json()
    assert case["conversation"][0]["text"] == "a threat"
    assert case["reported_user"]["handle"] == "juma"
    with SessionLocal() as db:
        assert len(db.query(MessageReport).one().reported_message_ids) == 1


def test_only_someone_in_the_chat_can_report_it(person, pair):
    _, _, _, thread, _ = pair
    assert person("eve").post("/reports/file", json={"thread_id": thread, "reason": "underage"}).status_code == 404


def test_dismissing_a_false_report_lifts_the_suspension(pair, admin):
    asha, juma, _, thread, _ = pair
    rid = asha.post("/reports/file", json={"thread_id": thread, "reason": "underage"}).json()["report_id"]
    assert juma.post("/posts/", json={"body_text": "hello"}).status_code == 403
    assert admin.post(f"/mod/case/{rid}/action", json={"action": "dismiss", "note": "  "}).status_code == 422
    assert admin.post(f"/mod/case/{rid}/action", json={"action": "dismiss", "note": "no basis"}).status_code == 200
    assert juma.get("/auth/me").json()["status"] == "active"
    assert admin.post(f"/mod/case/{rid}/action", json={"action": "dismiss", "note": "again"}).status_code == 409


def test_ban_signs_out_and_blocks_the_number(client, person, admin):
    asha, juma = person("asha"), person("juma")
    rid = asha.post("/reports/file", json={"post_id": juma.publish(), "reason": "spam"}).json()["report_id"]
    assert admin.get(f"/mod/case/{rid}").json()["post"]["body_text"]
    admin.post(f"/mod/case/{rid}/action", json={"action": "remove_and_ban", "note": "spam"})
    assert juma.get("/auth/me").status_code == 401
    assert asha.get("/posts/feed").json() == []
    for number in (juma.phone, juma.phone.replace("+255", "0")):
        r = client.post("/auth/signup/start", json={"phone_number": number, "dob": "1990-01-01", "age_gate_accepted": True, "handle": "back", "password": "password-1"})
        assert r.status_code == 400


def test_urgent_cases_are_listed_until_filed(pair, admin):
    asha, juma, _, thread, _ = pair
    rid = asha.post("/reports/file", json={"thread_id": thread, "reason": "underage"}).json()["report_id"]
    admin.post(f"/mod/case/{rid}/action", json={"action": "remove_ban_and_report_ncmec", "note": "urgent"})
    record = admin.get("/mod/evidence").json()[0]
    assert record["status"] == "pending" and record["handle"] == "juma"
    assert admin.delete(f"/mod/users/{juma.id}").status_code == 409, "evidence must not be deletable"
    admin.post(f"/mod/evidence/{record['id']}/filed", json={"reference": "CT-123"})
    assert admin.get("/mod/evidence").json()[0]["filed_reference"] == "CT-123"


# ---- media ----

def test_media_is_off_until_a_scanner_is_connected(client, person, monkeypatch):
    asha = person("asha")
    assert upload(asha).status_code == 503
    monkeypatch.setattr(settings, "media_uploads_enabled", True)
    monkeypatch.setattr(settings, "safer_api_key", "a-key-alone-is-not-enough")
    assert upload(asha).status_code == 503
    assert client.get("/client-config").json()["media_types"] == ["audio"]


def test_only_the_recipient_can_open_media_and_only_once(person, pair, scanner):
    asha, juma, _, thread, ws = pair
    mid = upload(juma).json()["media_id"]
    assert say(ws, media_id=mid)["type"] == "ack"
    assert say(ws, media_id=mid)["type"] == "error", "one upload, one message"
    for outsider in (juma, person("eve")):
        assert outsider.post(f"/media/{mid}/view").status_code == 404
        assert outsider.post(f"/media/{mid}/end-session").status_code == 404
    assert asha.post(f"/media/{mid}/view").json()["view_count"] == 1
    assert asha.post(f"/media/{mid}/view").json()["view_count"] == 2
    assert len(scanner) == 1
    assert asha.post(f"/media/{mid}/end-session").json()["status"] == "consumed"
    assert scanner == {}
    assert ws.receive_json() == {"type": "media_viewed", "media_id": mid, "view_count": 2}
    assert asha.post(f"/media/{mid}/view").status_code == 403


def test_someone_elses_upload_cannot_be_sent(pair, scanner):
    asha, _, _, _, ws = pair
    assert say(ws, media_id=upload(asha).json()["media_id"])["type"] == "error"


def test_report_stops_deletion_until_the_case_closes(pair, scanner, admin):
    asha, juma, _, thread, ws = pair
    mid = upload(juma).json()["media_id"]
    say(ws, media_id=mid)
    asha.post(f"/media/{mid}/view")
    rid = asha.post("/reports/file", json={"thread_id": thread, "reason": "harassment"}).json()["report_id"]
    asha.post(f"/media/{mid}/end-session")
    assert len(scanner) == 1, "evidence must survive closing the viewer"
    assert admin.get(f"/mod/case/{rid}").json()["held_media_count"] == 1
    admin.post(f"/mod/case/{rid}/action", json={"action": "remove_content", "note": "done"})
    assert scanner == {}


def test_flagged_upload_is_kept_apart_and_suspends(person, scanner, admin):
    asha = person("asha")
    assert upload(asha, b"BAD").status_code == 403
    assert list(scanner)[0].startswith("evidence/")
    assert asha.get("/auth/me").json()["status"] == "suspended_dm"
    assert admin.get("/mod/evidence").json()[0]["handle"] == "asha"


def test_failed_scan_refuses_the_file(person, scanner, monkeypatch):
    async def down(data, media_type): raise RuntimeError("scanner down")
    monkeypatch.setattr(scan_client, "scan", down)
    assert upload(person("asha")).status_code == 503
    assert scanner == {}


@pytest.mark.anyio
async def test_cleanup_respects_held_files(pair, scanner):
    from datetime import datetime, timedelta
    asha, juma, _, thread, ws = pair
    ids = [upload(juma).json()["media_id"] for _ in range(2)]
    for i in ids:
        say(ws, media_id=i)
        asha.post(f"/media/{i}/view")
    with SessionLocal() as db:
        for m in db.query(Media):
            m.session_last_heartbeat_at = datetime.utcnow() - timedelta(hours=1)
        db.get(Media, ids[0]).held_for_report = True
        db.commit()
        await media_pipeline.sweep_abandoned_sessions(db)
    assert len(scanner) == 1


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- admin ----

def test_delete_user_removes_everything(pair, admin):
    asha, juma, _, thread, _ = pair
    juma.publish("Volleyball?")
    import base64
    key = base64.b64encode(b"\x04" + b"k" * 64).decode()
    assert juma.post("/dm/identity-key", json={"public_key_b64": key}).status_code == 200
    r = admin.delete(f"/mod/users/{juma.id}")
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.query(User).count() == 1
    assert asha.get("/dm/threads").json() == []


def test_user_tokens_never_work_for_admins_or_the_reverse(person, admin):
    asha = person("asha")
    for path in ("/mod/queue", "/mod/audit", "/mod/users", "/mod/evidence", "/admin/list"):
        assert asha.get(path).status_code == 401
    assert admin.get("/posts/feed").status_code == 401


def test_admins_can_be_disabled_and_change_password(client, admin):
    admin.post("/admin/create", json={"username": "second", "password": "another-long-one"})
    login = lambda pw="another-long-one": client.post("/admin/login", json={"username": "second", "password": pw})
    token = login().json()["access_token"]
    second = next(a for a in admin.get("/admin/list").json() if a["username"] == "second")
    me = next(a for a in admin.get("/admin/list").json() if a["is_me"])
    assert admin.post(f"/admin/{me['id']}/active", json={"is_active": False}).status_code == 400
    assert admin.post(f"/admin/{second['id']}/active", json={"is_active": False}).status_code == 200
    assert client.get("/mod/queue", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert login().status_code == 403
    r = admin.post("/admin/password", json={"current_password": "a-long-password", "new_password": "the-next-password"})
    assert r.status_code == 200
    assert admin.get("/mod/queue").status_code == 401
