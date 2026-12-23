import os

import redis

from tests.conftest import code_from
from app.services import sms

SIGNUP = {"phone_number": "+255745000001", "dob": "1990-01-01", "age_gate_accepted": True, "handle": "asha", "password": "password-1"}


def forget_limits():
    redis.from_url(os.environ["REDIS_URL"]).flushdb()


def test_signup_then_login(client, person):
    asha = person("asha")
    assert asha.get("/auth/me").json()["handle"] == "asha"
    r = client.post("/auth/login", json={"phone_number": "0745 000 001", "password": "password-1"})
    assert r.status_code == 200, "a local number should match the international one"


def test_under_18_is_refused(client):
    assert client.post("/auth/signup/start", json={**SIGNUP, "dob": "2015-01-01"}).status_code == 422


def test_signup_does_not_reveal_existing_accounts(client, person, texts):
    person("asha")
    forget_limits()
    known = client.post("/auth/signup/start", json={**SIGNUP, "handle": "other"})
    new = client.post("/auth/signup/start", json={**SIGNUP, "phone_number": "+255745000099", "handle": "other"})
    assert (known.status_code, known.json()) == (new.status_code, new.json())
    assert "already have" in texts[-2][1]


def test_password_is_not_kept_in_redis_in_plain_text(client):
    client.post("/auth/signup/start", json=SIGNUP)
    r = redis.from_url(os.environ["REDIS_URL"])
    for key in r.keys("*"):
        assert b"745000001" not in key
        if r.type(key) == b"string":
            assert b"password-1" not in r.get(key)


def test_codes_cannot_be_guessed(client, texts):
    client.post("/auth/signup/start", json=SIGNUP)
    good = code_from(texts)
    bad = "000000" if good != "000000" else "111111"
    for _ in range(5):
        assert client.post("/auth/signup/verify", json={"phone_number": SIGNUP["phone_number"], "otp_code": bad}).status_code == 400
    r = client.post("/auth/signup/verify", json={"phone_number": SIGNUP["phone_number"], "otp_code": good})
    assert r.status_code == 400, "five wrong tries must cancel the code"


def test_codes_are_limited_per_number(client):
    assert client.post("/auth/signup/start", json=SIGNUP).status_code == 200
    assert client.post("/auth/signup/start", json=SIGNUP).status_code == 429


def test_limits_are_per_visitor_not_shared(client):
    def attempt(ip):
        return client.post("/auth/login", json={"phone_number": "+255745999999", "password": "x"}, headers={"cf-connecting-ip": ip}).status_code
    results = [attempt("41.0.0.1") for _ in range(11)]
    assert results[-1] == 429
    assert client.post("/auth/login", json={"phone_number": "+255745888888", "password": "x"}, headers={"cf-connecting-ip": "41.0.0.2"}).status_code == 401


def test_sms_failure_is_explained_and_readable_by_the_browser(client, monkeypatch):
    async def broken(to, body):
        raise sms.SmsError("We couldn't send the text message. Please try again later.")
    monkeypatch.setattr(sms, "send", broken)
    r = client.post("/auth/signup/start", json=SIGNUP, headers={"Origin": "https://liberchat-3e9j.onrender.com"})
    assert r.status_code == 503 and "couldn't send" in r.json()["detail"]
    assert r.headers["access-control-allow-origin"] == "https://liberchat-3e9j.onrender.com"


def test_a_crash_is_readable_by_the_browser(client, monkeypatch):
    async def crash(to, body):
        raise RuntimeError("boom")
    monkeypatch.setattr(sms, "send", crash)
    r = client.post("/auth/signup/start", json=SIGNUP, headers={"Origin": "https://liberchat-3e9j.onrender.com"})
    assert r.status_code == 500 and "boom" not in r.text
    assert "access-control-allow-origin" in r.headers


def test_other_websites_cannot_call_the_api(client):
    r = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_password_reset(client, person, texts):
    asha = person("asha")
    forget_limits()
    known = client.post("/auth/password/forgot", json={"phone_number": asha.phone})
    code = code_from(texts)
    count = len(texts)
    unknown = client.post("/auth/password/forgot", json={"phone_number": "+255745777777"})
    assert known.json() == unknown.json() and len(texts) == count
    # a reset code can't create an account
    assert client.post("/auth/signup/verify", json={"phone_number": asha.phone, "otp_code": code}).status_code == 400
    r = client.post("/auth/password/reset", json={"phone_number": asha.phone, "code": code, "new_password": "brand-new-1"})
    assert r.status_code == 200
    assert asha.get("/auth/me").status_code == 401, "old sessions must end"
    assert client.post("/auth/login", json={"phone_number": asha.phone, "password": "password-1"}).status_code == 401
    assert client.post("/auth/login", json={"phone_number": asha.phone, "password": "brand-new-1"}).status_code == 200
    assert client.post("/auth/password/reset", json={"phone_number": asha.phone, "code": code, "new_password": "again-again"}).status_code == 400


def test_temporary_endpoints_are_gone(client):
    assert client.get("/auth/debug/otp/+255745000001").status_code == 404
    assert client.get("/admin/bootstrap?username=a&password=b").status_code == 404
