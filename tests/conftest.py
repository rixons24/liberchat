"""
Needs an empty Postgres database and a Redis to use. Defaults match the CI
workflow. Never point these at real data: every test wipes both.
"""

import os

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://liberchat:liberchat@localhost:5432/liberchat_test")
assert "test" in TEST_DB.rsplit("/", 1)[-1], "The test database name must contain 'test'."
os.environ["SYNC_DATABASE_URL"] = TEST_DB
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/9")
for name in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER", "MEDIA_UPLOADS_ENABLED"):
    os.environ.pop(name, None)

import base64
import itertools
import json
import re

import pytest
import redis
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core import deps
from app.database import SessionLocal, engine
from app.main import app
from app.models.admin import AdminUser
from app.services import auth_service, sms


@pytest.fixture(scope="session", autouse=True)
def schema():
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture(autouse=True)
def clean(schema):
    with engine.begin() as c:
        tables = [t for (t,) in c.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'"))]
        c.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
    redis.from_url(os.environ["REDIS_URL"]).flushdb()
    deps._redis_client = None


@pytest.fixture
def texts(monkeypatch):
    """Every text message the app tries to send, as (number, body)."""
    sent = []

    async def fake_send(to, body):
        sent.append((to, body))

    monkeypatch.setattr(sms, "send", fake_send)
    return sent


@pytest.fixture
def client(texts):
    with TestClient(app) as c:
        # A new address per request, so the per-address limits stay out of the
        # way except in the tests that are about them.
        counter = itertools.count(1)
        original = c.request

        def request(method, url, **kw):
            n = next(counter)
            headers = {"cf-connecting-ip": f"10.{n >> 16 & 255}.{n >> 8 & 255}.{n & 255}", **(kw.pop("headers", None) or {})}
            return original(method, url, headers=headers, **kw)

        c.request = request
        yield c


def code_from(texts):
    return re.search(r"\d{6}", texts[-1][1]).group()


class Person:
    def __init__(self, client, texts, phone, handle):
        self.client, self.phone, self.handle = client, phone, handle
        r = client.post("/auth/signup/start", json={
            "phone_number": phone, "dob": "1990-01-01", "age_gate_accepted": True,
            "handle": handle, "password": "password-1"})
        assert r.status_code == 200, r.text
        r = client.post("/auth/signup/verify", json={"phone_number": phone, "otp_code": code_from(texts)})
        assert r.status_code == 200, r.text
        self.id, self.token = r.json()["user_id"], r.json()["access_token"]

    def _call(self, method, url, **kw):
        return self.client.request(method, url, headers={"Authorization": f"Bearer {self.token}"}, **kw)

    def get(self, url, **kw): return self._call("GET", url, **kw)
    def post(self, url, **kw): return self._call("POST", url, **kw)
    def delete(self, url, **kw): return self._call("DELETE", url, **kw)

    def publish(self, body="Coffee and film photography?"):
        r = self.post("/posts/", json={"body_text": body, "intent_tags": ["FRIENDS"], "location_label": "STONE TOWN"})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def answer(self, post_id):
        r = self.post("/dm/thread/start", json={"post_id": post_id})
        assert r.status_code == 200, r.text
        return r.json()["id"]


@pytest.fixture
def person(client, texts):
    n = itertools.count(1)
    return lambda handle: Person(client, texts, f"+25574500{next(n):04d}", handle)


@pytest.fixture
def admin(client):
    with SessionLocal() as db:
        db.add(AdminUser(username="boss", password_hash=auth_service.hash_password("a-long-password")))
        db.commit()

    class Admin(Person):
        def __init__(self):
            self.client = client
            self.token = client.post("/admin/login", json={"username": "boss", "password": "a-long-password"}).json()["access_token"]

    return Admin()


def sealed(text="x"):
    """Shaped like a real encrypted message. The server can't tell, or read it."""
    b = base64.b64encode(text.encode()).decode()
    return json.dumps({"header": {"ratchetPub": b, "prevChainLen": 0, "msgNum": 0}, "iv": b, "ciphertext": b})
