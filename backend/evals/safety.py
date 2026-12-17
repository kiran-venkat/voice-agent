"""
Safety setup for evals. Call `prepare()` BEFORE importing agent, tools or database.

- Points DATABASE_URL at a test database and refuses any database whose name
  does not contain "test".
- Blanks every Twilio / SIP setting and replaces the transfer functions with a
  fake, so no phone can ever be dialled.
- Freezes "today" so date reasoning is the same on every run.
"""
import os
from datetime import date, datetime, time
from urllib.parse import urlparse

TEST_DB_DEFAULT = "postgresql+asyncpg://voice_agent:voice_agent_dev@localhost:5432/voice_agent_test"
PHONE_SETTINGS = [
    "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER",
    "TWILIO_HUMAN_AGENT_NUMBER", "LIVEKIT_SIP_TRUNK_ID",
]
# config.Settings requires these, but text mode never uses them.
UNUSED_REQUIRED = ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "DEEPGRAM_API_KEY"]

transfer_calls: list[dict] = []  # every (fake) transfer the agent tried to start


def prepare(today: date) -> None:
    """Configure env, check the database name, patch transfer and the clock."""
    os.environ["DATABASE_URL"] = os.environ.get("EVAL_DATABASE_URL", TEST_DB_DEFAULT)
    os.environ["APP_ENV"] = "test"  # also turns off SQL echo
    for name in PHONE_SETTINGS:
        os.environ[name] = ""  # env vars win over .env in pydantic-settings
    for name in UNUSED_REQUIRED:
        os.environ.setdefault(name, "unused-in-text-mode")

    from config import settings  # first import of app code

    db_name = urlparse(settings.database_url).path.lstrip("/")
    if "test" not in db_name:
        raise SystemExit(f"Refusing to run: database '{db_name}' does not contain 'test'.")
    if any(getattr(settings, n.lower()) for n in PHONE_SETTINGS):
        raise SystemExit("Refusing to run: a Twilio/SIP setting is still set.")

    _patch_transfer()
    _freeze_today(today)


async def _fake_transfer(room_name: str, caller_name: str, transfer_reason: str) -> dict:
    """Record the transfer instead of dialling anyone."""
    transfer_calls.append({"caller_name": caller_name, "reason": transfer_reason})
    return {"status": "initiated", "fake": True}


def _refuse(*args: object, **kwargs: object) -> None:
    """Any real dialling path raises."""
    raise RuntimeError("Real telephony is disabled during evals.")


def _patch_transfer() -> None:
    """Replace every function that could dial a phone."""
    import agent
    from services import transfer

    agent.initiate_transfer = _fake_transfer
    transfer.initiate_transfer = _fake_transfer
    transfer.dial_human_into_room = _refuse
    transfer._twilio_rest_transfer = _refuse
    transfer._get_twilio_client = _refuse


def _freeze_today(today: date) -> None:
    """Make agent.py's datetime.now() and appointment.py's date.today() return `today`."""
    import agent
    from tools import appointment

    class FrozenDate(date):
        @classmethod
        def today(cls) -> date:
            return today

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:
            return datetime.combine(today, time(10, 0), tzinfo=tz)

    agent.datetime = FrozenDatetime
    appointment.date = FrozenDate


async def reset_db(seed_rows: list[dict]) -> None:
    """Drop and recreate all tables, then insert the case's starting rows."""
    import uuid

    from database.models import Appointment, Base
    from database.session import AsyncSessionLocal, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as session:
        for row in seed_rows:
            values = dict(row)
            values["id"] = uuid.UUID(values["id"])
            values["date"] = date.fromisoformat(str(values["date"]))
            session.add(Appointment(**values))
        await session.commit()


async def read_db() -> list[dict]:
    """Return every appointment row as plain values."""
    from sqlalchemy import select

    from database.models import Appointment
    from database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(Appointment))).scalars().all()
        return [
            {"confirmation_number": a.confirmation_number, "name": a.name, "reason": a.reason,
             "date": a.date.isoformat(), "time_slot": a.time_slot, "phone": a.phone,
             "status": a.status}
            for a in rows
        ]
