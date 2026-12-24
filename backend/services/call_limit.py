"""Public-demo call length limit (DEMO_MAX_CALL_SECONDS).

The agent entrypoint starts `end_call_after()` as a task when the session starts. When the time
is up it runs the entrypoint's callback, which says `goodbye_text()` and ends the room.
"""
import asyncio
import logging
from collections.abc import Awaitable, Callable

from config import Settings

logger = logging.getLogger(__name__)

_NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def call_limit_seconds(s: Settings) -> int | None:
    """Seconds a call may last, or None when there is no limit (demo mode off, or 0)."""
    if s.demo_mode and s.demo_max_call_seconds > 0:
        return s.demo_max_call_seconds
    return None


def goodbye_text(seconds: int) -> str:
    """What the agent says when the limit is reached, e.g. '... limited to three minutes ...'."""
    if seconds % 60 == 0:
        n = seconds // 60
        amount = _NUMBER_WORDS[n] if n < len(_NUMBER_WORDS) else str(n)
        unit = "minute" if n == 1 else "minutes"
    else:
        amount, unit = str(seconds), "seconds"
    return f"This demo call is limited to {amount} {unit} — thanks for trying it!"


async def end_call_after(
    seconds: float,
    on_expire: Callable[[], Awaitable[None]],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> bool:
    """Wait `seconds`, then run `on_expire`. Returns True if it ran, False if cancelled first."""
    try:
        await sleep(seconds)
    except asyncio.CancelledError:
        return False
    logger.info("Demo call limit of %ss reached; ending the call", seconds)
    await on_expire()
    return True
