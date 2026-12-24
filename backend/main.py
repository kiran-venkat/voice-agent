"""
FastAPI application — token generation, webhooks, and REST API.

Endpoints:
  POST /api/token                      — LiveKit access token
  POST /api/webhook                    — LiveKit webhook receiver
  GET  /api/appointments               — list all appointments
  GET  /api/appointments/{id}          — single appointment
  GET  /api/calls/{room}/lookups       — knowledge lookups for one call (RAG slice 8)
  GET  /api/knowledge/docs             — knowledge documents, chunk + quarantine counts
  GET  /api/cron/cleanup               — demo data retention (Vercel Cron, CRON_SECRET)
  GET  /health                         — liveness probe
  POST /api/twilio/transfer-answer     — TwiML for human agent pickup
  POST /api/twilio/transfer-keypress   — TwiML for DTMF accept/decline

DEMO_MODE=true (public demo, docs/deploy.md): caller tokens need a Turnstile token and are
capped per IP and per day; each caller gets a signed demo session token, and the read/watch
endpoints only show that visitor's own call (admins: Authorization: Bearer <ADMIN_SECRET>).
Twilio endpoints answer 404. With DEMO_MODE off every endpoint behaves as before.
"""
import hmac
import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from livekit.api import (
    AccessToken,
    RoomAgentDispatch,
    RoomConfiguration,
    TokenVerifier,
    VideoGrants,
    WebhookReceiver,
)
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database.knowledge_models import KbChunk, KbDocument
from database.models import Appointment, CallSession
from database.session import AsyncSessionLocal, create_tables, get_db
from services import demo
from services.knowledge_log import list_lookups
from services.transfer import (
    build_conference_twiml,
    build_decline_twiml,
    build_transfer_answer_twiml,
)
from tools.appointment import get_appointments_impl

logger = logging.getLogger(__name__)


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create DB tables on startup (dev convenience). Production runs scripts/migrate.py once."""
    if settings.app_env != "production":
        await create_tables()
    logger.info("Voice Agent API ready on port %s", settings.port)
    yield
    logger.info("Voice Agent API shutting down")


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Voice Agent API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request / response schemas ─────────────────────────────────────────────────

class TokenRequest(BaseModel):
    """Body for POST /api/token. In demo mode the server picks the caller's room."""
    room_name: str = ""
    participant_name: str
    role: Literal["caller", "watcher"]
    turnstile_token: str | None = None   # required for demo-mode callers


class TokenResponse(BaseModel):
    """Response for POST /api/token."""
    token: str
    livekit_url: str
    room_name: str
    identity: str
    # Demo mode only: send back as X-Demo-Session to read/watch this call.
    demo_session: str | None = None
    max_call_seconds: int | None = None


# ── Demo-mode access control ───────────────────────────────────────────────────

DEMO_SESSION_HEADER = "x-demo-session"


@dataclass(frozen=True)
class Viewer:
    """Who is reading: an admin (every call) or a demo visitor (one room)."""
    admin: bool
    room: str | None = None

    def can_see(self, room_name: str | None) -> bool:
        """True when this viewer may read the given room's data."""
        return self.admin or (room_name is not None and room_name == self.room)


def demo_error(status: int, message: str) -> HTTPException:
    """An HTTPException whose `detail` is a visitor-friendly message."""
    return HTTPException(status_code=status, detail=message)


async def get_viewer(request: Request) -> Viewer:
    """Resolve the caller of a read/watch endpoint. Outside demo mode everyone sees everything."""
    if not settings.demo_mode:
        return Viewer(admin=True)
    if demo.is_admin(request.headers.get("authorization"), settings.admin_secret):
        return Viewer(admin=True)
    token = request.headers.get(DEMO_SESSION_HEADER) or request.query_params.get("demo_session")
    room = demo.verify_session(token, settings.demo_session_secret)
    if room is None:
        raise demo_error(401, "In the public demo you can only see your own call. Start a call first.")
    return Viewer(admin=False, room=room)


def require_room(viewer: Viewer, room_name: str) -> None:
    """403 unless the viewer may see this room."""
    if not viewer.can_see(room_name):
        raise demo_error(403, "That call belongs to someone else.")


def require_not_demo() -> None:
    """404 in demo mode (Twilio endpoints: transfer is off in the public demo)."""
    if settings.demo_mode:
        raise HTTPException(status_code=404, detail="Not Found")


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    """Liveness probe — always returns 200."""
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


async def _demo_caller_room(body: TokenRequest, request: Request) -> tuple[str, str]:
    """Demo-mode caller checks: kill switch, Turnstile, caps. Returns (room, session token)."""
    if not settings.demo_calls_enabled:
        raise demo_error(503, "The live demo is paused right now. Please try again later.")
    ip = demo.client_ip(request.headers, request.client.host if request.client else None)
    if not await demo.verify_turnstile(body.turnstile_token, settings.turnstile_secret_key, ip):
        raise demo_error(403, "The bot check failed. Please reload the page and try again.")
    room_name = demo.new_room_name()
    async with AsyncSessionLocal() as db:
        # Retention runs here as well as in the daily cron, so expired demo data goes on the
        # next call. Five tiny DELETEs on tables capped at a few dozen rows a day.
        await demo.purge_expired(db, settings.demo_retention_hours)
        result = await demo.grant_call(
            db,
            demo.hash_ip(ip, settings.demo_ip_salt),
            room_name,
            per_ip=settings.demo_calls_per_ip_per_day,
            per_day=settings.demo_calls_per_day,
        )
    if result == "ip_cap":
        raise demo_error(
            429,
            f"You've used your {settings.demo_calls_per_ip_per_day} demo calls for today. "
            "Please come back tomorrow, or watch the recorded walkthrough.",
        )
    if result == "global_cap":
        raise demo_error(
            429,
            "Today's demo calls are all used up. Please come back tomorrow, "
            "or watch the recorded walkthrough.",
        )
    session_token = demo.issue_session(
        room_name, settings.demo_session_secret, settings.demo_session_ttl_seconds
    )
    return room_name, session_token


@app.post("/api/token", response_model=TokenResponse)
async def generate_token(body: TokenRequest, request: Request) -> TokenResponse:
    """
    Generate a LiveKit access token for a caller or watcher.

    Callers receive full publish + subscribe grants (audio only).
    Watchers receive subscribe-only + data send grants (no audio publish).
    In demo mode callers pass the guards in _demo_caller_room and get a server-chosen
    room; watchers need that visitor's session token (or admin) and only admins may send
    data (take over).
    """
    identity = f"{body.role}-{uuid.uuid4().hex[:8]}"

    is_caller = body.role == "caller"
    room_name = body.room_name
    participant_name = body.participant_name
    demo_session: str | None = None
    can_publish = can_publish_data = True
    ttl: timedelta | None = None

    if settings.demo_mode:
        participant_name = participant_name.strip()[:40] or "Guest"
        if is_caller:
            room_name, demo_session = await _demo_caller_room(body, request)
            # The caller only talks; take-over messages come from admin watchers.
            can_publish_data = False
            ttl = timedelta(seconds=settings.demo_max_call_seconds + 300)
        else:
            viewer = await get_viewer(request)
            room_name = room_name if viewer.admin else (viewer.room or "")
            require_room(viewer, room_name)
            can_publish = False
            can_publish_data = viewer.admin
            ttl = timedelta(seconds=settings.demo_session_ttl_seconds)
    if not room_name:
        raise HTTPException(status_code=422, detail="room_name is required")

    grants = VideoGrants(
        room_join=True,
        room=room_name,
        # Both roles may publish the mic: the caller talks to the agent; the
        # watcher stays muted until they Take Over, then enables the mic to
        # speak to the caller directly (see monitor/page.tsx). Demo mode narrows
        # this: watchers never publish audio and only admins send data (take over).
        can_publish=can_publish,
        can_publish_data=can_publish_data,
        can_subscribe=True,
        can_publish_sources=["microphone"] if can_publish else [],
    )

    builder = (
        AccessToken(api_key=settings.livekit_api_key, api_secret=settings.livekit_api_secret)
        .with_identity(identity)
        .with_name(participant_name)
        .with_grants(grants)
    )
    if ttl is not None:
        builder = builder.with_ttl(ttl)

    # Explicitly dispatch the voice agent into the caller's room. The dispatch
    # only fires when the room is *created*, so we also set a short empty_timeout:
    # otherwise the room lingers (LiveKit Cloud default 300s) and a rejoin lands
    # in the existing room → no dispatch → caller stuck on "connecting".
    # empty_timeout=10s means the room closes ~10s after the last participant
    # leaves, so each fresh join recreates the room and re-triggers dispatch.
    # Only the caller token carries the dispatch (avoids a duplicate request
    # when a watcher also joins).
    if is_caller:
        builder = builder.with_room_config(
            RoomConfiguration(
                agents=[RoomAgentDispatch(agent_name="voice-agent")],
                empty_timeout=10,
            )
        )

    token = builder.to_jwt()

    # Record the call here as well as in the room_started webhook: LiveKit Cloud
    # can't reach a localhost webhook, and /monitor needs an active row to find
    # the call. The webhook skips rooms that already have a row.
    # (Demo mode already wrote the row together with the grant.)
    if is_caller and not settings.demo_mode:
        async with AsyncSessionLocal() as db:
            existing = await db.execute(
                select(CallSession).where(CallSession.room_name == room_name)
            )
            if not existing.scalars().first():
                db.add(CallSession(room_name=room_name, status="active"))
                await db.commit()

    logger.info("Token issued: room=%s identity=%s role=%s", room_name, identity, body.role)

    return TokenResponse(
        token=token,
        livekit_url=settings.livekit_url,
        room_name=room_name,
        identity=identity,
        demo_session=demo_session,
        max_call_seconds=settings.demo_max_call_seconds if settings.demo_mode else None,
    )


@app.post("/api/webhook")
async def livekit_webhook(request: Request) -> dict:
    """
    Receive and log LiveKit webhook events.

    LiveKit posts events for room lifecycle and participant changes.
    We upsert CallSession rows so the dashboard can query call history.
    """
    if settings.demo_mode:
        # Public URL: only accept events LiveKit signed with this project's API secret.
        raw = (await request.body()).decode()
        try:
            WebhookReceiver(
                TokenVerifier(settings.livekit_api_key, settings.livekit_api_secret)
            ).receive(raw, request.headers.get("authorization", ""))
        except Exception:
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        body = await request.json()
    except Exception:
        body = {}

    event = body.get("event", "unknown")
    room_info = body.get("room", {})
    participant = body.get("participant", {})
    room_name = room_info.get("name", "")

    logger.info(
        "LiveKit webhook: event=%s room=%s participant=%s",
        event,
        room_name,
        participant.get("identity", ""),
    )

    async with AsyncSessionLocal() as db:
        if event == "room_started" and room_name:
            existing = await db.execute(
                select(CallSession).where(CallSession.room_name == room_name)
            )
            if not existing.scalars().first():
                db.add(CallSession(room_name=room_name, status="active"))
                await db.commit()
                logger.info("CallSession created for room: %s", room_name)

        elif event == "room_finished" and room_name:
            result = await db.execute(
                select(CallSession).where(CallSession.room_name == room_name)
            )
            session = result.scalars().first()
            if session:
                session.status = "ended"
                session.ended_at = datetime.now(timezone.utc)
                await db.commit()
                logger.info("CallSession ended for room: %s", room_name)

        elif event == "participant_joined":
            logger.info(
                "Participant joined: %s in room %s",
                participant.get("identity"),
                room_name,
            )

        elif event == "participant_left":
            logger.info(
                "Participant left: %s from room %s",
                participant.get("identity"),
                room_name,
            )

    return {"status": "ok"}


@app.get("/api/appointments")
async def list_appointments(viewer: Viewer = Depends(get_viewer)) -> list[dict]:
    """Return all appointments ordered by creation date descending (demo: the visitor's call's)."""
    if viewer.admin:
        return await get_appointments_impl(limit=100)
    return await get_appointments_impl(limit=100, room_name=viewer.room)


@app.get("/api/appointments/{appointment_id}")
async def get_appointment(
    appointment_id: str,
    db: AsyncSession = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
) -> dict:
    """Return a single appointment by UUID, or 404 if not found (or not the visitor's)."""
    try:
        appt_uuid = uuid.UUID(appointment_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid appointment ID format")

    result = await db.execute(
        select(Appointment).where(Appointment.id == appt_uuid)
    )
    appt = result.scalars().first()

    if not appt or not viewer.can_see(appt.room_name):
        raise HTTPException(status_code=404, detail="Appointment not found")

    return {
        "id": str(appt.id),
        "confirmation_number": appt.confirmation_number,
        "name": appt.name,
        "reason": appt.reason,
        "date": appt.date.isoformat(),
        "time_slot": appt.time_slot,
        "phone": appt.phone,
        "status": appt.status,
        "room_name": appt.room_name,
        "created_at": appt.created_at.isoformat(),
    }


@app.get("/api/calls")
async def list_calls(
    db: AsyncSession = Depends(get_db), viewer: Viewer = Depends(get_viewer)
) -> list[dict]:
    """Return recent call sessions for the monitoring dashboard (demo: the visitor's own)."""
    query = select(CallSession).order_by(CallSession.started_at.desc()).limit(50)
    if not viewer.admin:
        query = query.where(CallSession.room_name == viewer.room)
    result = await db.execute(query)
    sessions = result.scalars().all()
    return [
        {
            "id": str(s.id),
            "room_name": s.room_name,
            "status": s.status,
            "summary": s.summary,
            "started_at": s.started_at.isoformat(),
            "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        }
        for s in sessions
    ]


@app.post("/api/calls/{room_name}/end")
async def end_call(
    room_name: str, db: AsyncSession = Depends(get_db), viewer: Viewer = Depends(get_viewer)
) -> dict:
    """Mark a call as ended as soon as the caller leaves (the summary follows later)."""
    require_room(viewer, room_name)
    result = await db.execute(
        select(CallSession).where(CallSession.room_name == room_name)
    )
    call = result.scalars().first()
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    if call.status != "ended":
        call.status = "ended"
        call.ended_at = datetime.now(timezone.utc)
        await db.commit()
    return {"status": call.status}


@app.get("/api/calls/{room_name}/lookups")
async def call_lookups(room_name: str, viewer: Viewer = Depends(get_viewer)) -> list[dict]:
    """Return the knowledge lookups made during one call, oldest first ([] if none)."""
    require_room(viewer, room_name)
    return await list_lookups(room_name)


@app.get("/api/knowledge/docs")
async def knowledge_docs(db: AsyncSession = Depends(get_db)) -> dict:
    """List knowledge documents with chunk and quarantine counts for the served strategy."""
    strategy = settings.retrieval_strategy
    quarantined = KbChunk.quarantined.is_(True)
    result = await db.execute(
        select(
            KbDocument,
            func.count(KbChunk.id).label("chunks"),
            func.count(KbChunk.id).filter(quarantined).label("quarantined"),
            func.array_agg(KbChunk.chunk_index).filter(quarantined).label("quarantined_indexes"),
        )
        .outerjoin(
            KbChunk, and_(KbChunk.document_id == KbDocument.id, KbChunk.strategy == strategy)
        )
        .group_by(KbDocument.id)
        .order_by(KbDocument.is_active.desc(), KbDocument.source_path)
    )
    return {
        "strategy": strategy,
        "documents": [
            {
                "path": doc.source_path,
                "title": doc.title,
                "topic": doc.topic,
                "version": doc.version,
                "effective_date": doc.effective_date.isoformat() if doc.effective_date else None,
                "active": doc.is_active,
                "chunk_count": chunks,
                "quarantined_count": n_quarantined,
                "quarantined_chunk_indexes": sorted(indexes or []),
            }
            for doc, chunks, n_quarantined, indexes in result.all()
        ],
    }


# ── Demo data retention (Vercel Cron) ─────────────────────────────────────────

@app.get("/api/cron/cleanup")
async def cron_cleanup(request: Request) -> JSONResponse:
    """Delete demo data past DEMO_RETENTION_HOURS. Vercel Cron calls it daily with CRON_SECRET."""
    expected = f"Bearer {settings.cron_secret}"
    given = request.headers.get("authorization", "")
    if not settings.cron_secret or not hmac.compare_digest(given, expected):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    if not settings.demo_mode:
        # Retention deletes by age; never run it on a non-demo database.
        return JSONResponse({"skipped": "DEMO_MODE is off"})
    async with AsyncSessionLocal() as db:
        deleted = await demo.purge_expired(db, settings.demo_retention_hours)
    return JSONResponse({"deleted": deleted})


# ── Twilio TwiML webhooks ─────────────────────────────────────────────────────

@app.post("/api/twilio/transfer-answer", dependencies=[Depends(require_not_demo)])
async def twilio_transfer_answer(request: Request) -> Response:
    """
    TwiML webhook called when the human agent picks up the transfer call.

    Speaks a summary of the call and prompts for DTMF accept (1) or decline (2).
    Query params: caller_name, reason, room_name.
    """
    params = dict(request.query_params)
    caller_name = params.get("caller_name", "a caller")
    reason = params.get("reason", "an enquiry")
    room_name = params.get("room_name", "")

    # conference_name is room_name — used to bridge caller into same conference
    twiml = build_transfer_answer_twiml(
        caller_name=caller_name,
        reason=reason,
        conference_name=room_name,
    )
    logger.info("TwiML transfer-answer: caller=%s reason=%s", caller_name, reason)
    return Response(content=twiml, media_type="application/xml")


@app.post("/api/twilio/transfer-keypress", dependencies=[Depends(require_not_demo)])
async def twilio_transfer_keypress(request: Request) -> Response:
    """
    TwiML webhook called after the human agent presses a DTMF key.

    Digit 1 → accept: put human into conference room.
    Digit 2 (or anything else) → decline: hang up and agent resumes.
    Query params: conference, caller.
    """
    params = dict(request.query_params)
    form = await request.form()

    digit = str(form.get("Digits", "2"))
    conference_name = params.get("conference", "default-room")
    caller_name = params.get("caller", "the caller")

    if digit == "1":
        logger.info("Transfer ACCEPTED by human agent for conference=%s", conference_name)
        twiml = build_conference_twiml(conference_name)
    else:
        logger.info("Transfer DECLINED by human agent (digit=%s)", digit)
        twiml = build_decline_twiml()

    return Response(content=twiml, media_type="application/xml")


# ── Dev runner ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=settings.port,
        reload=settings.is_development,
        log_level=settings.log_level.lower(),
    )
