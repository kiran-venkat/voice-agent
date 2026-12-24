"""Public-demo guards (DEMO_MODE): bot check, daily caps, visitor session tokens, data retention.

Everything here is stateless or stored in Postgres, because the API runs as serverless
functions (no in-memory counters survive between invocations). See docs/deploy.md.
"""
import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.knowledge_models import KnowledgeLookup
from database.models import Appointment, CallSession, DemoCallGrant
from database.session import AsyncSessionLocal

logger = logging.getLogger(__name__)

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
# Tests swap in an httpx.MockTransport; None = real network.
_turnstile_transport: httpx.AsyncBaseTransport | None = None

CAP_WINDOW = timedelta(hours=24)
# Arbitrary constant key: serialises grant decisions so two requests can't both take the last slot.
_GRANT_LOCK_KEY = 732_190_001

GrantResult = Literal["ok", "ip_cap", "global_cap"]


# ── Visitor identity ─────────────────────────────────────────────────────────

def client_ip(headers: Mapping[str, str], fallback: str | None = None) -> str:
    """The visitor's IP: first x-forwarded-for hop, then x-real-ip (both set by Vercel)."""
    forwarded = headers.get("x-forwarded-for", "")
    first = forwarded.split(",")[0].strip()
    if first:
        return first
    real = headers.get("x-real-ip", "").strip()
    return real or fallback or "unknown"


def hash_ip(ip: str, salt: str) -> str:
    """Salted SHA-256 of an IP (hex). The raw IP is never stored."""
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()


def new_room_name() -> str:
    """A server-chosen, unguessable room name for one demo call."""
    return f"demo-{secrets.token_hex(8)}"


# ── Demo session token (HMAC) ────────────────────────────────────────────────

def _b64(raw: bytes) -> str:
    """URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(value: str) -> bytes:
    """Decode URL-safe base64 that may lack padding."""
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(payload: str, secret: str) -> str:
    """HMAC-SHA256 of the payload, base64url."""
    return _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())


def issue_session(room_name: str, secret: str, ttl_seconds: int, now: float | None = None) -> str:
    """A short-lived token that lets its holder read and watch one room's call."""
    if not secret:
        raise RuntimeError("DEMO_SESSION_SECRET is not set")
    exp = int(now if now is not None else time.time()) + ttl_seconds
    payload = _b64(json.dumps({"room": room_name, "exp": exp}, separators=(",", ":")).encode())
    return f"{payload}.{_sign(payload, secret)}"


def verify_session(token: str | None, secret: str, now: float | None = None) -> str | None:
    """The room a valid, unexpired session token grants, or None."""
    if not token or not secret or token.count(".") != 1:
        return None
    payload, signature = token.split(".")
    if not hmac.compare_digest(signature, _sign(payload, secret)):
        return None
    try:
        claims = json.loads(_unb64(payload))
        room, exp = str(claims["room"]), int(claims["exp"])
    except (ValueError, KeyError, TypeError):
        return None
    if exp <= (now if now is not None else time.time()):
        return None
    return room


def is_admin(authorization: str | None, admin_secret: str) -> bool:
    """True for `Authorization: Bearer <ADMIN_SECRET>` (never when no admin secret is set)."""
    if not admin_secret or not authorization:
        return False
    scheme, _, value = authorization.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(value.strip(), admin_secret)


# ── Cloudflare Turnstile ─────────────────────────────────────────────────────

async def verify_turnstile(token: str | None, secret: str, remote_ip: str | None = None) -> bool:
    """Ask Cloudflare whether a Turnstile token is valid. Any error counts as invalid."""
    if not token or not secret:
        return False
    data = {"secret": secret, "response": token}
    if remote_ip and remote_ip != "unknown":
        data["remoteip"] = remote_ip
    try:
        async with httpx.AsyncClient(timeout=5.0, transport=_turnstile_transport) as client:
            response = await client.post(TURNSTILE_VERIFY_URL, data=data)
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Turnstile verification failed: %s", type(exc).__name__)
        return False
    if result.get("success") is not True:
        logger.info("Turnstile rejected a token: %s", result.get("error-codes"))
        return False
    return True


# ── Daily caps ───────────────────────────────────────────────────────────────

async def grant_call(
    db: AsyncSession,
    ip_hash: str,
    room_name: str,
    per_ip: int,
    per_day: int,
    now: datetime | None = None,
) -> GrantResult:
    """Record a demo call if the visitor and the site are under their 24-hour caps.

    On "ok" the grant and the call's CallSession row are committed together. The advisory
    lock makes the count-then-insert atomic across concurrent serverless invocations.
    """
    now = now or datetime.now(timezone.utc)
    since = now - CAP_WINDOW
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _GRANT_LOCK_KEY})
    mine = await db.scalar(
        select(func.count()).select_from(DemoCallGrant).where(
            DemoCallGrant.ip_hash == ip_hash, DemoCallGrant.created_at >= since
        )
    )
    if (mine or 0) >= per_ip:
        await db.rollback()
        return "ip_cap"
    total = await db.scalar(
        select(func.count()).select_from(DemoCallGrant).where(DemoCallGrant.created_at >= since)
    )
    if (total or 0) >= per_day:
        await db.rollback()
        return "global_cap"
    db.add(DemoCallGrant(ip_hash=ip_hash, room_name=room_name, created_at=now))
    db.add(CallSession(room_name=room_name, status="active"))
    await db.commit()
    return "ok"


async def demo_rooms_for(room_name: str) -> list[str]:
    """Every demo room granted to the same visitor (same IP hash) as this room, this one included.

    The agent's lookup/reschedule/cancel tools use it so a demo caller can only reach bookings
    made from their own calls, not other visitors'.
    """
    async with AsyncSessionLocal() as db:
        owner = select(DemoCallGrant.ip_hash).where(DemoCallGrant.room_name == room_name)
        rows = await db.scalars(
            select(DemoCallGrant.room_name).where(DemoCallGrant.ip_hash.in_(owner.scalar_subquery()))
        )
        rooms = set(rows.all())
    rooms.add(room_name)
    return sorted(rooms)


# ── Retention ────────────────────────────────────────────────────────────────

async def purge_expired(
    db: AsyncSession, retention_hours: int, now: datetime | None = None
) -> dict[str, int]:
    """Delete demo calls, bookings and knowledge lookups older than the retention window.

    Grants are kept for at least the 24-hour cap window, or the caps would reset early.
    Only call this in DEMO_MODE: it deletes by age, not by origin.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=retention_hours)
    grant_cutoff = min(cutoff, now - CAP_WINDOW)
    deleted = {}
    for name, stmt in (
        ("calls", delete(CallSession).where(CallSession.started_at < cutoff)),
        ("appointments", delete(Appointment).where(Appointment.created_at < cutoff)),
        ("lookups", delete(KnowledgeLookup).where(KnowledgeLookup.created_at < cutoff)),
        ("grants", delete(DemoCallGrant).where(DemoCallGrant.created_at < grant_cutoff)),
    ):
        result = await db.execute(stmt)
        deleted[name] = result.rowcount or 0
    await db.commit()
    if any(deleted.values()):
        logger.info("Demo retention purge: %s", deleted)
    return deleted
