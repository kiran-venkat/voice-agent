"""Public demo (DEMO_MODE) API guards, visitor scoping and retention, on the test database.

Turnstile is answered by an httpx.MockTransport: no network, no keys. The app runs in-process
through httpx.ASGITransport.
"""
import json
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone

import httpx
import jwt
import pytest
from sqlalchemy import func, select, text

from config import settings
from database.knowledge_models import KnowledgeLookup
from database.models import Appointment, CallSession, DemoCallGrant
from database.session import AsyncSessionLocal, engine
from main import app
from services import demo
from services.knowledge_log import record_lookup
from tools.appointment import cancel_appointment_impl, lookup_appointment_impl

ADMIN = "admin-secret-for-tests"
CRON = "cron-secret-for-tests-0123"
VISITOR_A = {"x-forwarded-for": "203.0.113.10"}
VISITOR_B = {"x-forwarded-for": "198.51.100.20"}


@pytest.fixture
async def clean_demo(kb_tables: None) -> None:
    """Empty the tables demo mode reads and writes (test database only)."""
    async with engine.begin() as conn:
        await conn.execute(text(
            "TRUNCATE demo_call_grants, call_sessions, appointments, knowledge_lookups"
        ))


@pytest.fixture
def turnstile(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Mock Cloudflare: tokens starting 'good' pass. Records what was posted."""
    seen: dict = {"calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == demo.TURNSTILE_VERIFY_URL
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        seen["calls"].append(form)
        if seen.get("down"):
            return httpx.Response(502)
        ok = form.get("response", "").startswith("good")
        return httpx.Response(200, json={"success": ok, "error-codes": [] if ok else ["invalid-input-response"]})

    monkeypatch.setattr(demo, "_turnstile_transport", httpx.MockTransport(handler))
    return seen


@pytest.fixture
def demo_on(monkeypatch: pytest.MonkeyPatch, clean_demo: None, turnstile: dict) -> None:
    """Turn demo mode on with known secrets and caps."""
    for name, value in {
        "demo_mode": True, "demo_calls_enabled": True, "demo_calls_per_ip_per_day": 3,
        "demo_calls_per_day": 30, "demo_ip_salt": "salt", "demo_session_secret": "session-secret",
        "turnstile_secret_key": "ts-secret", "admin_secret": ADMIN, "cron_secret": CRON,
        "demo_retention_hours": 24,
    }.items():
        monkeypatch.setattr(settings, name, value)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """An httpx client wired straight to the FastAPI app."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def start_call(client: httpx.AsyncClient, headers: dict, ts: str = "good-token") -> httpx.Response:
    """POST a demo caller token request."""
    body = {"participant_name": "Ada", "role": "caller", "room_name": "client-picked", "turnstile_token": ts}
    return await client.post("/api/token", json=body, headers=headers)


def grants_of(token: str) -> dict:
    """The LiveKit video grants inside an access token (signature not checked here)."""
    return jwt.decode(token, options={"verify_signature": False})["video"]


async def count(model: type) -> int:
    """Rows in a table."""
    async with AsyncSessionLocal() as db:
        return await db.scalar(select(func.count()).select_from(model)) or 0


# ── /api/token guards ─────────────────────────────────────────────────────────

@pytest.mark.usefixtures("demo_on")
async def test_caller_token_passes_turnstile_and_gets_server_room(
    client: httpx.AsyncClient, turnstile: dict
) -> None:
    """A good Turnstile token: 200, a server-chosen room, a session token, a stored grant."""
    r = await start_call(client, VISITOR_A)
    assert r.status_code == 200, r.text
    body = r.json()
    room = body["room_name"]
    assert room.startswith("demo-") and room != "client-picked"
    assert demo.verify_session(body["demo_session"], "session-secret") == room
    assert body["max_call_seconds"] == 180
    video = grants_of(body["token"])
    assert video["room"] == room and video["canPublish"] is True
    assert video.get("canPublishData", False) is False  # take-over is admin-only
    assert turnstile["calls"][-1]["secret"] == "ts-secret"
    assert turnstile["calls"][-1]["remoteip"] == "203.0.113.10"
    async with AsyncSessionLocal() as db:
        grant = (await db.scalars(select(DemoCallGrant))).one()
        call = (await db.scalars(select(CallSession))).one()
    assert grant.room_name == room == call.room_name and call.status == "active"
    assert grant.ip_hash == demo.hash_ip("203.0.113.10", "salt")
    assert "203.0.113.10" not in grant.ip_hash


@pytest.mark.usefixtures("demo_on")
async def test_bad_or_missing_turnstile_is_403(client: httpx.AsyncClient, turnstile: dict) -> None:
    """Invalid token, missing token, or Cloudflare down: 403 and nothing stored."""
    assert (await start_call(client, VISITOR_A, ts="bad-token")).status_code == 403
    r = await client.post("/api/token", json={"participant_name": "Ada", "role": "caller"}, headers=VISITOR_A)
    assert r.status_code == 403
    turnstile["down"] = True
    r = await start_call(client, VISITOR_A)
    assert r.status_code == 403 and "bot check" in r.json()["detail"]
    assert await count(DemoCallGrant) == 0 and await count(CallSession) == 0


@pytest.mark.usefixtures("demo_on")
async def test_per_ip_cap(client: httpx.AsyncClient) -> None:
    """Three calls per IP per day; the fourth is 429; another IP still gets in."""
    for _ in range(3):
        assert (await start_call(client, VISITOR_A)).status_code == 200
    r = await start_call(client, VISITOR_A)
    assert r.status_code == 429 and "3 demo calls" in r.json()["detail"]
    assert (await start_call(client, VISITOR_B)).status_code == 200
    assert await count(DemoCallGrant) == 4


@pytest.mark.usefixtures("demo_on")
async def test_global_cap(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The site-wide daily cap applies across IPs."""
    monkeypatch.setattr(settings, "demo_calls_per_day", 2)
    assert (await start_call(client, {"x-forwarded-for": "192.0.2.1"})).status_code == 200
    assert (await start_call(client, {"x-forwarded-for": "192.0.2.2"})).status_code == 200
    r = await start_call(client, {"x-forwarded-for": "192.0.2.3"})
    assert r.status_code == 429 and "all used up" in r.json()["detail"]


@pytest.mark.usefixtures("demo_on")
async def test_caps_count_only_the_last_24_hours(client: httpx.AsyncClient) -> None:
    """Grants older than 24 hours don't count towards the cap."""
    old = datetime.now(timezone.utc) - timedelta(hours=25)
    async with AsyncSessionLocal() as db:
        for i in range(3):
            db.add(DemoCallGrant(ip_hash=demo.hash_ip("203.0.113.10", "salt"), room_name=f"old-{i}", created_at=old))
        await db.commit()
    assert (await start_call(client, VISITOR_A)).status_code == 200


@pytest.mark.usefixtures("demo_on")
async def test_kill_switch_is_503(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, turnstile: dict) -> None:
    """DEMO_CALLS_ENABLED=false: 503 before Turnstile is even asked."""
    monkeypatch.setattr(settings, "demo_calls_enabled", False)
    r = await start_call(client, VISITOR_A)
    assert r.status_code == 503 and "paused" in r.json()["detail"]
    assert turnstile["calls"] == []


# ── Visitor scoping ───────────────────────────────────────────────────────────

async def two_calls(client: httpx.AsyncClient) -> tuple[dict, dict]:
    """Visitor A and B each start a call; returns their token responses."""
    a = (await start_call(client, VISITOR_A)).json()
    b = (await start_call(client, VISITOR_B)).json()
    return a, b


async def book(room: str, phone: str = "5550001111") -> Appointment:
    """Insert a booking made in a room."""
    async with AsyncSessionLocal() as db:
        appt = Appointment(room_name=room, name="Test", reason="check-up", date=date.today() + timedelta(days=1),
                           time_slot="10:00 AM", phone=phone, status="confirmed")
        db.add(appt)
        await db.commit()
        await db.refresh(appt)
        return appt


@pytest.mark.usefixtures("demo_on")
async def test_visitor_reads_only_their_own_call(client: httpx.AsyncClient) -> None:
    """A's session shows A's call, bookings and lookups; B's are 403/404/hidden."""
    a, b = await two_calls(client)
    appt_a, appt_b = await book(a["room_name"]), await book(b["room_name"])
    await record_lookup(b["room_name"], {"lookup_id": str(uuid.uuid4()), "question": "q", "answerable": True})
    h = {"x-demo-session": a["demo_session"]}

    calls = (await client.get("/api/calls", headers=h)).json()
    assert [c["room_name"] for c in calls] == [a["room_name"]]
    appts = (await client.get("/api/appointments", headers=h)).json()
    assert [x["id"] for x in appts] == [str(appt_a.id)]
    assert (await client.get(f"/api/appointments/{appt_a.id}", headers=h)).status_code == 200
    assert (await client.get(f"/api/appointments/{appt_b.id}", headers=h)).status_code == 404
    assert (await client.get(f"/api/calls/{a['room_name']}/lookups", headers=h)).status_code == 200
    assert (await client.get(f"/api/calls/{b['room_name']}/lookups", headers=h)).status_code == 403
    assert (await client.post(f"/api/calls/{b['room_name']}/end", headers=h)).status_code == 403
    r = await client.post(f"/api/calls/{a['room_name']}/end?demo_session={a['demo_session']}")
    assert r.status_code == 200 and r.json() == {"status": "ended"}


@pytest.mark.usefixtures("demo_on")
async def test_read_endpoints_need_a_session(client: httpx.AsyncClient) -> None:
    """No session (or a forged one): 401 on every scoped endpoint; knowledge docs stay public."""
    a, _ = await two_calls(client)
    forged = demo.issue_session(a["room_name"], "not-the-secret", 600)
    for headers in ({}, {"x-demo-session": forged}):
        assert (await client.get("/api/calls", headers=headers)).status_code == 401
        assert (await client.get("/api/appointments", headers=headers)).status_code == 401
        assert (await client.get(f"/api/calls/{a['room_name']}/lookups", headers=headers)).status_code == 401
    assert (await client.get("/api/knowledge/docs")).status_code == 200


@pytest.mark.usefixtures("demo_on")
async def test_watcher_token_is_scoped_to_the_session_room(client: httpx.AsyncClient) -> None:
    """A watcher asking for B's room with A's session gets A's room, listen-only, no data."""
    a, b = await two_calls(client)
    r = await client.post(
        "/api/token",
        json={"participant_name": "Watcher", "role": "watcher", "room_name": b["room_name"]},
        headers={"x-demo-session": a["demo_session"]},
    )
    assert r.status_code == 200
    assert r.json()["room_name"] == a["room_name"] and r.json()["demo_session"] is None
    video = grants_of(r.json()["token"])
    assert video["room"] == a["room_name"]
    assert video.get("canPublish", False) is False and video.get("canPublishData", False) is False
    r = await client.post("/api/token", json={"participant_name": "W", "role": "watcher", "room_name": b["room_name"]})
    assert r.status_code == 401


@pytest.mark.usefixtures("demo_on")
async def test_admin_sees_everything_and_can_take_over(client: httpx.AsyncClient) -> None:
    """Bearer ADMIN_SECRET: every call, any room, and data publishing (take over)."""
    a, b = await two_calls(client)
    h = {"authorization": f"Bearer {ADMIN}"}
    rooms = {c["room_name"] for c in (await client.get("/api/calls", headers=h)).json()}
    assert rooms == {a["room_name"], b["room_name"]}
    r = await client.post(
        "/api/token", json={"participant_name": "Admin", "role": "watcher", "room_name": b["room_name"]}, headers=h
    )
    video = grants_of(r.json()["token"])
    assert video["room"] == b["room_name"] and video["canPublishData"] is True


@pytest.mark.usefixtures("demo_on")
async def test_twilio_endpoints_404_and_webhook_needs_signature(client: httpx.AsyncClient) -> None:
    """Transfer is off: TwiML endpoints are gone; unsigned LiveKit webhooks are refused."""
    assert (await client.post("/api/twilio/transfer-answer")).status_code == 404
    assert (await client.post("/api/twilio/transfer-keypress")).status_code == 404
    r = await client.post("/api/webhook", content=json.dumps({"event": "room_started", "room": {"name": "x"}}))
    assert r.status_code == 401


@pytest.mark.usefixtures("clean_demo")
async def test_demo_mode_off_is_unchanged(client: httpx.AsyncClient) -> None:
    """DEMO_MODE=false: client room names, no Turnstile, open reads, TwiML served."""
    assert settings.demo_mode is False
    r = await client.post("/api/token", json={"participant_name": "Ada", "role": "caller", "room_name": "main-room-1"})
    assert r.status_code == 200 and r.json()["room_name"] == "main-room-1"
    assert r.json()["demo_session"] is None
    assert grants_of(r.json()["token"])["canPublishData"] is True
    assert [c["room_name"] for c in (await client.get("/api/calls")).json()] == ["main-room-1"]
    assert (await client.post("/api/twilio/transfer-answer")).status_code == 200


# ── Agent tool scoping ────────────────────────────────────────────────────────

@pytest.mark.usefixtures("demo_on")
async def test_demo_rooms_and_tool_scoping(client: httpx.AsyncClient) -> None:
    """A caller's tools reach bookings from their own calls (same IP), not other visitors'."""
    a1 = (await start_call(client, VISITOR_A)).json()["room_name"]
    a2 = (await start_call(client, VISITOR_A)).json()["room_name"]
    b = (await start_call(client, VISITOR_B)).json()["room_name"]
    assert await demo.demo_rooms_for(a2) == sorted([a1, a2])
    assert await demo.demo_rooms_for("not-a-demo-room") == ["not-a-demo-room"]

    mine, theirs = await book(a1, phone="5550002222"), await book(b, phone="5550002222")
    found = await lookup_appointment_impl("5550002222", rooms=await demo.demo_rooms_for(a2))
    assert [x["confirmation_number"] for x in found] == [mine.confirmation_number]
    assert len(await lookup_appointment_impl("5550002222")) == 2  # unscoped (demo off) as before
    denied = await cancel_appointment_impl(theirs.confirmation_number, rooms=[a1, a2])
    assert denied["success"] is False


# ── Retention ─────────────────────────────────────────────────────────────────

async def seed_ages(hours_old: list[float]) -> None:
    """One call, booking, lookup and grant per age."""
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        for i, h in enumerate(hours_old):
            at = now - timedelta(hours=h)
            room = f"room-{i}"
            db.add(CallSession(room_name=room, status="ended", started_at=at))
            db.add(Appointment(room_name=room, name="T", reason="r", date=date.today(), time_slot=f"{9 + i}:00 AM",
                               phone="555", created_at=at))
            db.add(KnowledgeLookup(room_name=room, question="q", answerable=True, created_at=at))
            db.add(DemoCallGrant(ip_hash="h", room_name=room, created_at=at))
        await db.commit()


@pytest.mark.usefixtures("clean_demo")
async def test_purge_expired_deletes_only_old_rows() -> None:
    """Rows past the retention go; newer rows stay; grants live at least 24h (cap window)."""
    await seed_ages([30, 12, 1])
    async with AsyncSessionLocal() as db:
        deleted = await demo.purge_expired(db, retention_hours=6)
    assert deleted == {"calls": 2, "appointments": 2, "lookups": 2, "grants": 1}
    assert await count(CallSession) == 1 and await count(Appointment) == 1
    assert await count(KnowledgeLookup) == 1 and await count(DemoCallGrant) == 2


@pytest.mark.usefixtures("demo_on")
async def test_cron_cleanup_endpoint(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """CRON_SECRET required; runs the purge in demo mode; refuses to purge outside it."""
    await seed_ages([30, 1])
    assert (await client.get("/api/cron/cleanup")).status_code == 401
    assert (await client.get("/api/cron/cleanup", headers={"authorization": "Bearer nope"})).status_code == 401
    ok = {"authorization": f"Bearer {CRON}"}
    r = await client.get("/api/cron/cleanup", headers=ok)
    assert r.status_code == 200 and r.json()["deleted"]["calls"] == 1
    monkeypatch.setattr(settings, "demo_mode", False)
    r = await client.get("/api/cron/cleanup", headers=ok)
    assert r.json() == {"skipped": "DEMO_MODE is off"}


@pytest.mark.usefixtures("demo_on")
async def test_token_request_purges_expired_demo_data(client: httpx.AsyncClient) -> None:
    """Every demo call request also runs retention, so quiet days don't keep data around."""
    await seed_ages([30])
    assert (await start_call(client, VISITOR_A)).status_code == 200
    async with AsyncSessionLocal() as db:
        rooms = (await db.scalars(select(CallSession.room_name))).all()
    assert len(rooms) == 1 and rooms[0].startswith("demo-")

